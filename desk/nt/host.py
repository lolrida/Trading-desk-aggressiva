"""Adattatore tra il desk e Nautilus: dati in ingresso, ordini in uscita. Nessuna decisione qui dentro."""
from __future__ import annotations

import math
import time
from collections import defaultdict

from nautilus_trader.config import StrategyConfig
from nautilus_trader.execution import FeeModel
from nautilus_trader.model import (AggressorSide, BookType, ClientOrderId, Currency, InstrumentId, LiquiditySide, Money, OrderSide,
                                   Price, Quantity, TimeInForce, Venue)
from nautilus_trader.trading import Strategy

from ..core.desk import Desk
from ..core.limits import DESK_LIMITS

USDC = Currency.from_str("USDC")
HL = "HYPERLIQUID"
PM = "POLYMARKET"


def exact(x) -> float:
    """Il valore scritto, non quello di `as_double`: per il motore 517365 pezzi sono 517364.99999999994."""
    return float(x.as_decimal())


class HyperliquidFees(FeeModel):
    """Fee effettive per strumento: i dex HIP-3 in growth mode pagano un decimo di quello principale."""

    def __init__(self, table: dict[str, tuple[float, float]]):
        self.table = table

    def get_commission(self, order, fill_quantity, fill_px, instrument) -> Money:
        taker, maker = self.table[instrument.id.value]
        r = maker if order.liquidity_side == LiquiditySide.MAKER else taker
        return Money(fill_quantity.as_double() * fill_px.as_double() * r, USDC)


class HostConfig(StrategyConfig):
    def __init__(self, *, desk: Desk, broker: NautilusBroker, hooks=(), depth: bool = True, live: bool = True, **_kwargs):
        super().__init__()
        self.desk, self.broker, self.hooks, self.depth, self.live = desk, broker, hooks, depth, live


class NautilusBroker:
    """Implementa `desk.core.desk.Broker` sopra una Strategy Nautilus."""
    close_wait = 30.0                        # secondi: le chiusure sono IOC, quindi una senza risposta da mezzo minuto non esiste più

    def __init__(self) -> None:
        self.s: Host | None = None
        self.ids: dict[str, InstrumentId] = {}
        self.dead: set[str] = set()          # ordini già terminati per il motore, in attesa di conferma al desk

    def now(self) -> float:
        return self.s.clock.timestamp_ns() / 1e9 if self.s else time.time()

    def quantize(self, iid: str, side: int, qty: float, px: float, kind: str) -> tuple[float, float]:
        ins = self.s.instrument(iid)
        if ins is None:
            return 0.0, px
        step, tick = float(ins.size_increment), float(ins.price_increment)
        if iid.endswith(HL):                  # regola dell'exchange: massimo 5 cifre significative, interi sempre ammessi
            tick = max(tick, 10.0 ** min(0, math.floor(math.log10(px)) - 4))
        q = math.floor(qty / step + 1e-9) * step
        up = (side > 0) == (kind == "taker")  # il taker arrotonda verso il mercato, il maker lontano
        n = px / tick
        p = (math.ceil(n - 1e-9) if up else math.floor(n + 1e-9)) * tick
        return round(q, ins.size_precision), round(p, ins.price_precision)

    def dust(self, iid: str, side: int, qty: float, px: float) -> bool:
        """Hyperliquid rifiuta gli ordini sotto i 10 dollari, tranne quello che chiude esattamente la posizione del conto."""
        return iid.endswith(HL) and qty * px < DESK_LIMITS.min_order_usd and not self._exact(iid, side, qty)

    def _exact(self, iid: str, side: int, qty: float) -> bool:
        net = sum(float(p.signed_qty) for p in self.s.cache.positions_open() if p.instrument_id.value == iid)
        return qty > 0 and abs(net + side * qty) < 1e-9

    def submit(self, oid: str, iid: str, side: int, qty: float, px: float, kind: str, reduce_only: bool) -> None:
        # reduce_only non si passa al motore: più alpha condividono il conto e il netto può differire. Lo garantisce il desk.
        # Unica eccezione la chiusura esatta di un resto sotto il minimo, che senza quel segno verrebbe rifiutata.
        last = reduce_only and iid.endswith(HL) and qty * px < DESK_LIMITS.min_order_usd and self._exact(iid, side, qty)
        s, ins = self.s, self.s.instrument(iid)
        o = s.order_factory.limit(ins.id, OrderSide.BUY if side > 0 else OrderSide.SELL, Quantity(qty, ins.size_precision),
                                  Price(px, ins.price_precision), TimeInForce.IOC if kind == "taker" else TimeInForce.GTC,
                                  post_only=kind == "maker", reduce_only=last, client_order_id=ClientOrderId.from_str(oid))
        s.live_orders[oid] = o
        s.submit_order(o)

    def cancel(self, oid: str) -> bool | None:
        """False se il motore non ha più l'ordine, o lo ha finito da un pezzo: annullarlo darebbe solo un errore, a ogni giro."""
        o = self.s.live_orders.get(oid)
        c = self.s.cache.order(o.client_order_id) if o is not None else None
        if c is None or c.is_closed and self.now() - c.ts_last / 1e9 > 2:
            self.s.live_orders.pop(oid, None)
            return False
        if not c.is_closed:                   # se è appena finito la notizia sta arrivando
            self.s.cancel_order(o.client_order_id)
        return None


class Host(Strategy):
    def __init__(self, config: HostConfig):
        super().__init__()
        self.desk, self.hooks, self.depth, self.live = config.desk, config.hooks, config.depth, config.live
        self.live_orders: dict[str, object] = {}
        self._ins: dict[str, object] = {}
        self._subs: set[str] = set()
        self._base: dict[str, float] = {}
        self._offset: float | None = None
        self._carry: dict[str, tuple[float, float]] = {}      # posizioni ereditate da prima del riavvio: (quantità, prezzo al primo confronto)
        self._carry_done = 0.0
        self._last_rec = 0.0
        self.errors = 0
        config.broker.s = self

    # ------------------------------------------------------------------ strumenti
    def instrument(self, iid: str):
        x = self._ins.get(iid)
        if x is None:
            x = self.cache.instrument(InstrumentId.from_str(iid))
            if x is not None:
                self._ins[iid] = x
        return x

    def subscribe_all(self, iid: str) -> bool:
        if iid in self._subs:
            return True
        ins = self.instrument(iid)
        if ins is None:
            return False
        self._subs.add(iid)
        i = ins.id
        self.subscribe_quotes(i)
        self.subscribe_trades(i)
        if self.depth:
            self.subscribe_book_deltas(i, BookType.L2_MBP)
        if iid.endswith(HL):
            self.subscribe_funding_rates(i)
            self.subscribe_index_prices(i)
            self.subscribe_mark_prices(i)
        return True

    def unsubscribe_all(self, iid: str) -> None:
        if iid in self._subs:
            self._subs.discard(iid)
            i = InstrumentId.from_str(iid)
            self.unsubscribe_quotes(i)
            self.unsubscribe_trades(i)
            if self.depth:
                self.unsubscribe_book_deltas(i)
            self._ins.pop(iid, None)

    # ------------------------------------------------------------------ ciclo di vita
    def on_start(self) -> None:
        missing = [i for i in list(self.desk.lg.instruments) if not self.subscribe_all(i)]
        if missing:
            self.desk.j.log("missing_instruments", "strumenti non trovati sull'exchange: ignorati", instruments=missing)
        for h in self.hooks:
            h.on_start(self)
        self.desk.start()
        self.clock.set_timer_ns("tick", 200_000_000, callback=self._tick)

    def on_stop(self) -> None:
        for h in self.hooks:
            h.on_stop(self)

    def _tick(self, _event) -> None:
        now = self.clock.timestamp_ns() / 1e9
        try:
            self.desk.tick(now)
            for h in self.hooks:
                h.on_tick(self, now)
            if self.live and now - self._last_rec > 5:
                self._last_rec = now
                self._reconcile()
        except Exception as e:
            self._fault("tick", e)

    def _fault(self, where: str, e: Exception) -> None:
        import traceback
        self.errors += 1
        self.desk.j.log("error", f"{where}: {e!r}", trace=traceback.format_exc()[-1500:])
        if self.errors >= 5:
            self.desk.risk.trip("SOFTWARE_FAULT", f"{self.errors} errori interni, ultimo in {where}: {e!r}")

    # ------------------------------------------------------------------ dati
    def on_quote(self, q) -> None:
        try:
            self.desk.on_quote(q.instrument_id.value, q.bid_price.as_double(), q.ask_price.as_double(), q.bid_size.as_double(),
                               q.ask_size.as_double(), q.ts_event / 1e9)
        except Exception as e:
            self._fault("quote", e)

    def on_trade(self, t) -> None:
        a = t.aggressor_side
        try:
            self.desk.on_trade(t.instrument_id.value, t.price.as_double(), t.size.as_double(),
                               1 if a == AggressorSide.BUY else -1 if a == AggressorSide.SELL else 0)
        except Exception as e:
            self._fault("trade", e)

    def on_funding_rate(self, f) -> None:
        self.desk.on_ref(f.instrument_id.value, funding=float(f.rate))

    def on_index_price(self, p) -> None:
        self.desk.on_ref(p.instrument_id.value, index=p.value.as_double())

    def on_mark_price(self, p) -> None:
        self.desk.on_ref(p.instrument_id.value, mark=p.value.as_double())

    def on_instrument(self, ins) -> None:
        for h in self.hooks:
            h.on_instrument(self, ins)

    def settle(self, iid: str, value: float) -> None:
        """Contratto risolto: il desk incassa, e la parte ereditata da prima del riavvio si congela a questo valore."""
        c = self._carry.pop(iid, None)
        if c:
            self._carry_done += c[0] * (value - c[1])
        if any(i == iid for _, i in self.desk.lg.pos):
            self.desk.settle(iid, value, f"contratto risolto a {value:g}")

    def on_instrument_close(self, c) -> None:
        self.settle(c.instrument_id.value, c.close_price.as_double())
        for h in self.hooks:
            h.on_close(self, c.instrument_id.value, c.close_price.as_double())

    # ------------------------------------------------------------------ ordini
    def on_order_filled(self, e) -> None:
        oid = e.client_order_id.value
        fee = e.commission.as_double() if e.commission is not None else 0.0
        if oid.startswith("EXPIRATION-"):     # regolamento a scadenza generato dal motore: vale 0 o 1, nessuna fee
            self.settle(e.instrument_id.value, e.last_px.as_double())
            return
        if oid not in self.live_orders:
            for h in self.hooks:
                if h.on_foreign_fill(self, e):
                    return
        self.desk.on_fill(oid, exact(e.last_qty), exact(e.last_px), fee, e.liquidity_side == LiquiditySide.MAKER)

    def _end(self, e) -> str:
        oid = e.client_order_id.value
        self.live_orders.pop(oid, None)
        return oid

    def on_order_canceled(self, e) -> None: self.desk.on_cancel(self._end(e))
    def on_order_expired(self, e) -> None: self.desk.on_cancel(self._end(e))
    def on_order_rejected(self, e) -> None: self.desk.on_reject(self._end(e), str(e.reason))
    def on_order_denied(self, e) -> None: self.desk.on_reject(self._end(e), str(e.reason))

    # ------------------------------------------------------------------ riconciliazione
    def external_equity(self) -> float | None:
        """Valore dei conti simulati, con le posizioni prezzate come nel ledger interno."""
        tot = 0.0
        for v, cur in ((HL, "USDC"), (PM, "pUSD")):
            acc = self.portfolio.account(Venue.from_str(v))
            if acc is None:
                continue
            b = acc.balance_total(Currency.from_str(cur))
            if b is None:
                return None
            tot += b.as_double()
        lg = self.desk.lg
        for p in self.cache.positions_open():
            i, q = p.instrument_id.value, float(p.signed_qty)
            if i in lg.marks:
                px = lg.exit_px(i, q)
                # conto a margine: conta solo il profitto aperto. Conto cash: i contratti sono già stati pagati per intero
                tot += q * (px - float(p.avg_px_open)) if i.endswith(HL) else q * px
        for i, (q, p0) in self._carry.items():
            tot += q * (lg.exit_px(i, q) - p0)
        return tot + self._carry_done

    def _reconcile(self) -> None:
        if self._offset is None:
            held = {i: q for i, q in self.desk.lg.net.items() if q}
            now = self.desk.now()
            if any(now - self.desk.lg.marks[i].ts > 30 for i in held):
                return                        # dopo un riavvio si aspetta di avere un prezzo fresco per ogni posizione
            mine = {p.instrument_id.value: float(p.signed_qty) for p in self.cache.positions_open()}
            for i, q in held.items():
                d = q - mine.get(i, 0.0)
                if abs(d) > 1e-12:
                    self._carry[i] = (d, self.desk.lg.exit_px(i, d))
        x = self.external_equity()
        if x is None:
            return
        # i due libri differiscono solo per la parte compensata tra alpha: si confrontano le variazioni
        mine = self.desk.lg.equity() + self.desk.lg.funding_paid()
        if self._offset is None:
            self._offset = mine - x
        self.desk.reconcile(x + self._offset)


class Hook:
    """Estensioni del nodo: mercati a rotazione, salvataggio stato, alert."""
    def on_start(self, h: Host) -> None: ...
    def on_stop(self, h: Host) -> None: ...
    def on_tick(self, h: Host, now: float) -> None: ...
    def on_instrument(self, h: Host, ins) -> None: ...
    def on_close(self, h: Host, iid: str, value: float) -> None: ...
    def on_foreign_fill(self, h: Host, e) -> bool: return False


def group(xs, key):
    out = defaultdict(list)
    for x in xs:
        out[key(x)].append(x)
    return out
