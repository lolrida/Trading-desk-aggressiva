"""Il desk: riceve dati, fa girare le alpha, passa ogni ordine dal risk engine, tiene i conti.

Non conosce Nautilus né alcun exchange: parla con un `Broker`. Per questo la stessa logica gira
identica in paper dal vivo, in backtest sul nastro registrato e nei test unitari.
"""
from __future__ import annotations

import math
import time
from collections import defaultdict
from typing import Protocol

from .allocator import Allocator
from .brake import Brake
from .journal import Journal
from .killswitch import KillSwitch
from .ledger import Ledger
from .risk import RiskEngine
from .state import MicroState, StateEngine
from .types import Fill, Instrument, Intent


class Broker(Protocol):
    def now(self) -> float: ...
    def quantize(self, iid: str, side: int, qty: float, px: float, kind: str) -> tuple[float, float]: ...
    def submit(self, oid: str, iid: str, side: int, qty: float, px: float, kind: str, reduce_only: bool) -> None: ...
    def cancel(self, oid: str) -> bool | None: ...      # False: l'ordine non esiste più, e non arriverà altro


class Alpha:
    """Strategia ospitata dal desk. Dichiara cosa ascolta e decide solo con dati già arrivati."""
    name = "alpha"
    instruments: tuple[str, ...] = ()
    observe = "episode"            # episode: un'osservazione per round trip. hourly/daily: P&L periodico. custom: la registra l'alpha
    gross = 1.0                    # nozionale lordo massimo / equity, prima del moltiplicatore dell'allocatore
    max_dd = 0.02                  # drawdown della strategia / equity che la manda in panchina
    max_mult = 2.0                 # tetto al moltiplicatore dell'allocatore
    params = ""                    # versione dei parametri: se cambia, le prove dal vivo ripartono da zero
    evidence = ""                  # riassunto dell'evidenza storica, mostrato in dashboard

    d: Desk

    def on_start(self) -> None: ...
    def on_quote(self, iid: str, m: MicroState, now: float) -> None: ...
    def on_trade(self, iid: str, px: float, qty: float, side: int, now: float) -> None: ...
    def on_second(self, now: float) -> None: ...
    def on_fill(self, f: Fill, episode: dict | None) -> None: ...
    def on_order_done(self, oid: str) -> None: ...

    def hedge_pnl(self, now: float) -> float | None:
        """Guadagno della copertura tenuta in un altro nodo: conta nei limiti di perdita, non nei conti. None: nessuna, o nulla di nuovo."""

    # scorciatoie
    def pos(self, iid: str) -> float:
        p = self.d.lg.pos.get((self.name, iid))
        return p.qty if p else 0.0

    def budget(self) -> float:
        """Nozionale lordo a disposizione adesso, in dollari: cresce solo se l'edge è confermato, cala se il desk intero oscilla troppo."""
        return self.d.risk.equity(self.d.now()) * self.gross * self.d.alloc.multiplier(self.name) * self.d.braking()


class Order:
    __slots__ = ("oid", "alpha", "iid", "side", "qty", "px", "kind", "reduce", "ts", "ttl", "reason", "stop", "filled", "cancelling")

    def __init__(self, oid, alpha, iid, side, qty, px, kind, reduce, ts, ttl, reason, stop):
        self.oid, self.alpha, self.iid, self.side, self.qty, self.px, self.kind = oid, alpha, iid, side, qty, px, kind
        self.reduce, self.ts, self.ttl, self.reason, self.stop, self.filled, self.cancelling = reduce, ts, ttl, reason, stop, 0.0, 0.0


# scostamento massimo accettato da un ordine a mercato: è un limite IOC, non un assegno in bianco
SLIP_CAP = {"crypto": 10e-4, "fx": 5e-4, "index": 5e-4, "equity": 15e-4, "commodity": 10e-4, "prediction": 0.01}


class Desk:
    def __init__(self, capital: float, broker: Broker, journal: Journal, kill: KillSwitch, *, risk: RiskEngine | None = None, prefix: str = "D", brake: Brake | None = None):
        self.b, self.j, self.kill = broker, journal, kill
        self.lg = risk.lg if risk else Ledger(capital)
        self.risk = risk or RiskEngine(self.lg, kill, journal)
        self.alloc = Allocator(journal)
        self.brake = brake or Brake(self.risk.D.target_daily_vol)
        self._brake = 1.0                                     # ultimo valore scritto nel registro
        self.state = StateEngine()
        self.alphas: dict[str, Alpha] = {}
        self._by_iid: dict[str, list[Alpha]] = defaultdict(list)
        self._stops: dict[str, set[str]] = defaultdict(set)   # strumento -> alpha con stop attivo
        self.orders: dict[str, Order] = {}
        self._seq, self._prefix = 0, prefix
        self.t_start = 0.0
        self._sec = self._hour = 0
        self._killed_logged = False
        self._mism = 0
        self._tries: dict[tuple[str, str], tuple[int, float]] = {}   # chiusure non eseguite: (tentativi, prossimo tentativo)
        self._crumbs: set[tuple[str, str]] = set()                  # resti troppo piccoli già scritti nel registro
        self.funding: dict[str, tuple[float, float]] = {}     # strumento -> (tasso orario, prezzo oracolo)
        self._off = 0                                         # ultima ora di funding addebitata prima di fermarsi, dallo stato salvato
        self.owed: list[list] = []                            # funding di ore a desk spento: [strategia, strumento, quantità, prezzo, prima ora, ultima ora]
        self._hour_mark: dict[str, tuple[float, float]] = {}
        self.equity_curve: list[tuple[float, float]] = []
        self.counts = {"orders": 0, "fills": 0, "rejects": 0, "quotes": 0, "trades": 0}
        self.lat = 0.0                                        # ritardo medio delle quote, in secondi
        self.fills_ring: list[dict] = []

    # ------------------------------------------------------------------ configurazione
    def now(self) -> float:
        return self.b.now()

    def braking(self) -> float:
        """Quanto resta delle taglie: 1 se il desk oscilla entro la soglia, meno se la supera."""
        return self.brake.scale(self.sizes())

    def sizes(self) -> dict[str, float]:
        return {n: a.gross * self.alloc.multiplier(n) for n, a in self.alphas.items()}

    def add_instrument(self, ins: Instrument) -> None:
        self.lg.add_instrument(ins)

    def add_alpha(self, a: Alpha, stage: str = "INCUBATION") -> None:
        if a.name in self.alphas:
            raise ValueError(f"alpha duplicata: {a.name}")
        a.d = self
        self.alphas[a.name] = a
        self.alloc.register(a.name, stage, a.max_dd, a.max_mult, a.params)
        for i in a.instruments:
            self.listen(a, i)

    def listen(self, a: Alpha, iid: str) -> None:
        if a not in self._by_iid[iid]:
            self._by_iid[iid].append(a)

    def forget(self, iid: str) -> None:
        """Dimentica uno strumento scaduto (mercati di predizione a rotazione)."""
        self._by_iid.pop(iid, None)
        self._stops.pop(iid, None)
        self.state.s.pop(iid, None)
        if not any(i == iid for _, i in self.lg.pos):
            self.lg.instruments.pop(iid, None)
            self.lg.marks.pop(iid, None)
            self.lg.net.pop(iid, None)

    def start(self) -> None:
        self.t_start = self.now()
        for a in self.alphas.values():
            self.j.log("alpha_start", a.evidence or "nessuna evidenza storica dichiarata", strategy=a.name,
                       stage=self.alloc.ev[a.name].stage, gross=a.gross, instruments=len(a.instruments))
            a.on_start()

    # ------------------------------------------------------------------ dati
    def on_quote(self, iid: str, bid: float, ask: float, bs: float, asz: float, ts_event: float) -> None:
        now = self.now()
        m = self.state[iid]
        m.quote(bid, ask, bs, asz, now)
        self.lg.on_mark(iid, bid, ask, now)
        self.risk.on_feed(now)
        self.counts["quotes"] += 1
        self.lat += 0.01 * (min(10.0, max(0.0, now - ts_event)) - self.lat)
        if self._stops.get(iid):
            self._check_stops(iid, now)
        for a in self._by_iid.get(iid, ()):
            a.on_quote(iid, m, now)

    def on_trade(self, iid: str, px: float, qty: float, side: int) -> None:
        now = self.now()
        self.state[iid].trade(px, qty, side, now)
        self.counts["trades"] += 1
        for a in self._by_iid.get(iid, ()):
            a.on_trade(iid, px, qty, side, now)

    def on_ref(self, iid: str, *, index: float = 0.0, mark: float = 0.0, funding: float | None = None) -> None:
        m = self.state[iid]
        if index:
            m.index = index
        if mark:
            m.mark = mark
        if funding is not None:
            m.funding = funding
        self.funding[iid] = (m.funding, m.index or m.mark or m.mid)

    # ------------------------------------------------------------------ ordini
    def send(self, a: Alpha, iid: str, side: int, qty: float, reason: str, *, px: float | None = None, kind: str = "taker",
             stop: float = 0.0, reduce_only: bool = False, ttl: float = 0.0, slip: float | None = None, **ctx) -> str | None:
        """Manda un ordine se il risk engine lo permette. `reason` finisce nel journal insieme al contesto."""
        now = self.now()
        ins, mk = self.lg.instruments.get(iid), self.lg.marks.get(iid)
        if ins is None or mk is None:
            return None
        if px is None:
            ref = mk.ask if side > 0 else mk.bid
            if not ref > 0:
                return None
            cap = SLIP_CAP[ins.cls] if slip is None else slip
            px = ref + side * cap if ins.cls == "prediction" else ref * (1 + side * cap)
            if ins.cls == "prediction":
                px = min(0.999, max(0.001, px))
        if reduce_only and self._dust(a, iid, side, qty, px, kind):
            return None
        it = Intent(a.name, iid, side, qty, px, reason, kind, stop, reduce_only)
        v = self.risk.check(it, now)
        if not v.ok:
            return None
        q, p = self.b.quantize(iid, side, v.qty, px, kind)
        # sui contratti binari il minimo è in quantità e lo impone il broker
        floor = 1.0 if ins.cls == "prediction" else self.risk.D.min_order_usd
        if q <= 0 or (not reduce_only and q * p < floor):
            return None
        self._seq += 1
        oid = f"{self._prefix}{self._seq}"
        it.px = p
        self.orders[oid] = Order(oid, a, iid, side, q, p, kind, reduce_only, now, ttl, reason, stop)
        self.risk.reserve(oid, it, q)
        self.counts["orders"] += 1
        self.j.log("order", reason, strategy=a.name, instrument=iid, side=side, qty=q, px=p, order=kind, oid=oid,
                   reduce=reduce_only or None, risk=None if v.code == "OK" else f"{v.code}:{v.detail}", **ctx)
        self.b.submit(oid, iid, side, q, p, kind, reduce_only)
        return oid

    def _dust(self, a: Alpha, iid: str, side: int, qty: float, px: float, kind: str) -> bool:
        """Un resto che l'exchange non accetta di chiudere da solo. L'ordine non parte: si tiene, e sparisce col prossimo scambio.

        Il 25/12 un resto da 1,52 dollari ha superato lo stop: 25 chiusure rifiutate di fila, e il kill-switch ha chiuso tutto il desk."""
        f = getattr(self.b, "dust", None)
        if f is None or not f(iid, side, *self.b.quantize(iid, side, qty, px, kind)):
            return False
        if (a.name, iid) not in self._crumbs:
            self._crumbs.add((a.name, iid))
            self.j.log("dust", f"chiusura troppo piccola per l'exchange (${qty * px:.2f}): la tengo, si chiude col prossimo scambio", strategy=a.name, instrument=iid)
        return True

    def cancel(self, oid: str, reason: str = "") -> None:
        o = self.orders.get(oid)
        now = self.now()
        if o is None or now - o.cancelling < 5:
            return
        o.cancelling = now
        if reason:
            self.j.log("cancel", reason, strategy=o.alpha.name, instrument=o.iid, oid=oid)
        if self.b.cancel(oid) is False:
            self.j.log("ghost", "l'exchange non ha più quest'ordine: lo tolgo", strategy=o.alpha.name, instrument=o.iid, oid=oid, qty=o.qty, filled=o.filled)
            self._done(oid)

    def working(self, a: Alpha, iid: str | None = None) -> list[Order]:
        return [o for o in self.orders.values() if o.alpha is a and (iid is None or o.iid == iid)]

    def target(self, a: Alpha, iid: str, qty: float, reason: str, *, stop: float = 0.0, **ctx) -> None:
        """Porta la posizione dell'alpha a `qty`. La parte che riduce passa sempre, quella che apre rispetta i limiti."""
        if any(o.kind == "taker" for o in self.working(a, iid)):
            return                                    # un ordine è già in volo: si riprova al giro dopo
        cur = a.pos(iid)
        d = qty - cur
        if abs(d) < 1e-12:
            return
        s = 1 if d > 0 else -1
        close = min(abs(d), abs(cur)) if cur * s < 0 else 0.0
        if close > 0:
            self.send(a, iid, s, close, reason, reduce_only=True, **ctx)
        if abs(d) - close > 1e-12:
            self.send(a, iid, s, abs(d) - close, reason, stop=stop, **ctx)

    def flatten(self, reason: str, *, alpha: str | None = None, iid: str | None = None) -> int:
        """Cancella gli ordini e chiude al mercato. Si richiama finché non resta niente aperto.

        Un errore su un ordine o su una posizione non ferma le altre chiusure: si solleva alla fine, così resta nel registro."""
        n, now, bad = 0, self.now(), None
        wait = getattr(self.b, "close_wait", math.inf)       # una chiusura in volo si lascia finire. Per sempre solo dove può aspettare l'apertura della borsa
        for oid, o in list(self.orders.items()):
            if (alpha is None or o.alpha.name == alpha) and (iid is None or o.iid == iid) and not (o.reduce and o.kind == "taker" and now - o.ts < wait):
                try:
                    self.cancel(oid)
                except Exception as e:
                    bad = bad or e
        for (s, i), p in list(self.lg.pos.items()):
            if p.qty and (alpha is None or s == alpha) and (iid is None or i == iid):
                n += 1
                a = self.alphas.get(s)
                if a is None:                         # alpha rimossa dalla configurazione: la chiusura spetta al desk
                    a = Alpha()
                    a.name, a.d = s, self
                try:
                    self._close(a, i, p.qty, reason, now)
                except Exception as e:
                    bad = bad or e
        if bad:
            raise bad
        return n

    def _close(self, a: Alpha, iid: str, qty: float, reason: str, now: float) -> None:
        """Chiude al mercato. I primi tentativi sono immediati; se il mercato non li esegue si rallenta fino a uno ogni 5 secondi.

        Martellare non aiuta a chiudere, e su un exchange vero farebbe scattare il blocco per troppi ordini."""
        if any(o.reduce and o.kind == "taker" and o.iid == iid and o.alpha.name == a.name for o in self.orders.values()):
            return                                   # una chiusura è già in volo
        k, at = self._tries.get((a.name, iid), (0, 0.0))
        if now < at or self.send(a, iid, -1 if qty > 0 else 1, abs(qty), reason, reduce_only=True) is None:
            return                                   # senza un prezzo non parte niente: si riprova subito, non costa
        p = self.lg.pos.get((a.name, iid))
        if p is not None and p.qty:                  # un eseguito azzera il conto (on_fill)
            k = 0 if now - at > 60 else k
            self._tries[a.name, iid] = k + 1, now + (0.0 if k < 5 else min(5.0, 0.5 * 2 ** (min(k, 9) - 5)))

    # ------------------------------------------------------------------ eventi di esecuzione
    def on_fill(self, oid: str, qty: float, px: float, fee: float, maker: bool, ts: float | None = None) -> None:
        o = self.orders.get(oid)
        if o is None:
            self.risk.trip("UNKNOWN_FILL", f"eseguito un ordine che il desk non conosce: {oid}")
            return
        now = self.now() if ts is None else ts
        f = Fill(o.alpha.name, o.iid, o.side, qty, px, fee, now, maker, oid)
        ep = self.lg.on_fill(f)
        self.risk.filled(oid, qty)
        o.filled += qty
        self._tries.pop((o.alpha.name, o.iid), None)
        self._crumbs.discard((o.alpha.name, o.iid))
        self.counts["fills"] += 1
        p = self.lg.pos.get((f.strategy, f.instrument))
        if p is not None and p.qty and o.stop > 0 and not o.reduce:
            p.stop = o.stop
            self._stops[o.iid].add(f.strategy)
        elif p is None or not p.qty:
            self._stops[o.iid].discard(f.strategy)
        rec = {"strategy": f.strategy, "instrument": f.instrument, "side": f.side, "qty": qty, "px": px, "fee": round(fee, 6), "maker": maker, "oid": oid}
        self.j.log("fill", o.reason, **rec)
        self.fills_ring.append({"ts": now, **rec, "reason": o.reason})
        del self.fills_ring[:-200]
        if ep:
            self._episode(o.alpha, ep)
        o.alpha.on_fill(f, ep)
        if o.filled >= o.qty * (1 - 1e-9):           # tolleranza relativa: su 517.365 pezzi un float sbaglia già di 6e-11
            self._done(oid)

    def _episode(self, a: Alpha, ep: dict) -> None:
        self.j.log("episode", f"round trip chiuso: {ep['net']:+.2f} USD, {ep['bps']:+.2f} bps", strategy=a.name, instrument=ep["instrument"],
                   net=round(ep["net"], 4), bps=round(ep["bps"], 3), fees=round(ep["fees"], 4), funding=round(ep["funding"], 4),
                   secs=round(ep["closed"] - ep["opened"], 1))
        if a.observe == "episode":
            self.alloc.observe(a.name, ep["bps"], ep["net"], self.risk.equity(self.now()))

    def _done(self, oid: str) -> None:
        o = self.orders.pop(oid, None)
        self.risk.release(oid)
        if o:
            o.alpha.on_order_done(oid)

    def on_cancel(self, oid: str) -> None:
        self._done(oid)

    def on_reject(self, oid: str, why: str) -> None:
        o = self.orders.get(oid)
        self.counts["rejects"] += 1
        # un post-only che incrocerebbe non è un guasto: è l'exchange che fa il suo lavoro
        if o is not None and o.kind == "maker" and "post" in why.lower():
            self._done(oid)
            return
        self.j.log("reject", why or "rifiuto senza motivo", oid=oid, strategy=o.alpha.name if o else "?", instrument=o.iid if o else "?")
        self.risk.on_reject(oid, why)
        self._done(oid)

    def settle(self, iid: str, value: float, reason: str) -> None:
        """Risoluzione di un contratto binario: valore finale 0 o 1, nessuna fee."""
        for oid, o in list(self.orders.items()):
            if o.iid == iid:
                self.cancel(oid)
        self.lg.on_mark(iid, value, value, self.now())
        for ep in self.lg.settle(iid, value, self.now()):
            a = self.alphas.get(ep["strategy"])
            self.j.log("settle", reason, strategy=ep["strategy"], instrument=iid, value=value, net=round(ep["net"], 4))
            if a:
                self._episode(a, ep)
        self.risk.invalidate()

    def convert(self, strat: str, legs: list[tuple[str, int, float, float]], reason: str) -> None:
        """Operazione fuori mercato e senza fee (fusione di coppie, conversioni): contabilizza le gambe insieme."""
        now = self.now()
        for iid, side, qty, px in legs:
            ep = self.lg.on_fill(Fill(strat, iid, side, qty, px, 0.0, now, True, "convert"))
            self.j.log("convert", reason, strategy=strat, instrument=iid, side=side, qty=qty, px=round(px, 6))
            a = self.alphas.get(strat)
            if ep and a:
                self._episode(a, ep)
        self.risk.invalidate()

    def income(self, strat: str, usd: float, reason: str) -> None:
        self.lg.on_income(strat, usd)
        self.j.log("income", reason, strategy=strat, usd=round(usd, 4))
        self.risk.invalidate()

    # ------------------------------------------------------------------ controllo continuo
    def _check_stops(self, iid: str, now: float) -> None:
        for s in list(self._stops[iid]):
            p = self.lg.pos.get((s, iid))
            if p is None or not p.qty:
                self._stops[iid].discard(s)
                continue
            px = self.lg.exit_px(iid, p.qty)
            loss = (p.avg - px) / p.avg * (1 if p.qty > 0 else -1)
            a = self.alphas.get(s)
            if a and p.stop > 0 and loss >= p.stop:
                self._close(a, iid, p.qty, f"stop: perdita {loss:.2%} oltre {p.stop:.2%}", now)

    def tick(self, now: float | None = None) -> dict:
        """Da chiamare più volte al secondo. È qui che il kill-switch chiude tutto."""
        now = self.now() if now is None else now
        for a in self.alphas.values():
            h = a.hedge_pnl(now)
            if h is not None:
                self.risk.hedge[a.name] = h
        r = self.risk.tick(now)
        if r["kill"]:
            if not self._killed_logged:
                self._killed_logged = True
                self.j.log("flatten", "kill-switch: cancello gli ordini e chiudo tutte le posizioni", **{k: v for k, v in self.kill.info.items() if k in ("code", "detail")})
            self.flatten("kill-switch attivo: chiusura immediata")
        for s in r["stop_strategies"]:
            self.flatten("limite di perdita giornaliera della strategia", alpha=s)
        for s in self.risk.disabled:
            if any(k[0] == s and p.qty for k, p in self.lg.pos.items()):
                self.flatten("limite di perdita giornaliera della strategia", alpha=s)
        for oid, o in list(self.orders.items()):
            if o.ttl and now - o.ts > o.ttl:
                self.cancel(oid)
        sec = int(now)
        if sec != self._sec:
            self._sec = sec
            hour = sec // 3600
            if self._hour and hour == self._hour + 1:
                self._on_hour(now)
            elif 0 < (last := self._hour or self._off) < hour:      # desk spento, o macchina sospesa: qualche ora non è mai scoccata
                self._owe(last + 1, hour)
            self._hour = hour
            if not self.equity_curve or now - self.equity_curve[-1][0] >= 10:
                self.equity_curve.append((now, r["equity"]))
                del self.equity_curve[:-20000]
            if not r["kill"]:
                self._watch_brake()
                for a in self.alphas.values():
                    a.on_second(now)
        return r

    def _watch_brake(self) -> None:
        k = self.braking()
        if abs(k - self._brake) >= 0.05 or k == 1.0 != self._brake:
            v = self.brake.vol(self.sizes())
            self.j.log("brake", f"il desk oscilla troppo: tutte le taglie al {k:.0%}" if k < 1 else "oscillazione di nuovo normale: taglie intere",
                       old=round(self._brake, 3), new=round(k, 3), vol=round(v, 5), limit=self.brake.target)
            self._brake = k

    def _on_hour(self, now: float) -> None:
        """Funding di Hyperliquid: si paga allo scoccare dell'ora sul prezzo oracolo."""
        for iid, (rate, ref) in self.funding.items():
            if rate and ref and self.lg.net.get(iid) is not None:
                paid = self.lg.on_funding(iid, rate, ref)
                if paid:
                    self.j.log("funding", f"funding orario {rate * 1e4:+.3f} bps", instrument=iid, paid=round(paid, 6))
        midnight = int(now) // 3600 % 24 == 0
        if midnight:                             # il rendimento di ieri di ogni strategia, per il freno: anche a zero, se è rimasta ferma
            B = {a.name: a.budget() for a in self.alphas.values() if a.observe == "daily" and a.name in self._hour_mark}      # le taglie di ieri: prima che qualcosa qui sotto le cambi
            for n, x in B.items():
                if x > 0:
                    self.brake.add(n, int(now) // 86400 - 1, (self.lg.strategy_pnl(n) - self._hour_mark[n][0]) / x)
        for a in self.alphas.values():
            if a.observe == "daily" and midnight:
                pnl = self.lg.strategy_pnl(a.name)
                p0, _ = self._hour_mark.get(a.name, (0.0, 0.0))
                g = self.risk.exposure()["strategy"].get(a.name, 0.0)
                if g > 0:
                    self.alloc.observe(a.name, 1e4 * (pnl - p0) / g, pnl - p0, self.risk.equity(now))
                self._hour_mark[a.name] = (pnl, 0.0)
            if a.observe == "hourly":
                pnl, to = self.lg.strategy_pnl(a.name), self.lg.stats.get(a.name, {}).get("turnover", 0.0)
                p0, t0 = self._hour_mark.get(a.name, (0.0, 0.0))
                if to > t0:
                    self.alloc.observe(a.name, 1e4 * (pnl - p0) / (to - t0), pnl - p0, self.risk.equity(now))
                self._hour_mark[a.name] = (pnl, to)
        self.risk.invalidate()

    def _owe(self, a: int, b: int) -> None:
        """Segna il funding delle ore da `a` a `b`, passate senza che il desk girasse: l'exchange lo fa pagare lo stesso."""
        rows = [[s, i, p.qty, (self.lg.exit_px(i, p.qty) if i in self.lg.marks else 0.0) or p.avg, a, b]
                for (s, i), p in self.lg.pos.items() if p.qty and "-PERP" in i]
        if rows:
            self.owed += rows
            self.j.log("funding", f"{b - a + 1} ore passate a desk fermo: il funding di {len(rows)} posizioni si addebita appena arrivano i tassi veri")

    def pay_owed(self, row: list, rates: dict[int, float]) -> None:
        """Addebita una riga del conto in sospeso. `rates` va dall'ora al tasso pagato in quell'ora."""
        if row not in self.owed:
            return
        self.owed.remove(row)
        s, i, qty, px, a, b = row
        cost = qty * px * sum(rates.values())
        self.lg.charge(s, i, cost)
        self.j.log("funding", f"funding di {len(rates)} ore su {b - a + 1} passate a desk fermo", strategy=s, instrument=i, paid=round(cost, 6))
        self.risk.invalidate()

    def reconcile(self, external_equity: float) -> None:
        """Un disallineamento momentaneo tra fill e conto è normale: scatta solo se persiste."""
        mine = self.lg.equity() + self.lg.funding_paid()
        bad = abs(mine - external_equity) / max(self.lg.capital, 1.0) > self.risk.D.max_ledger_mismatch
        self._mism = self._mism + 1 if bad else 0
        if self._mism >= 3:
            self.risk.reconcile(external_equity)

    # ------------------------------------------------------------------ stato
    def status(self) -> dict:
        now, x = self.now(), self.risk.exposure()
        E, cov = self.risk.equity(now), self.risk.covered(now)
        strat = []
        for n, a in self.alphas.items():
            e, s = self.alloc.ev[n], self.lg.stats.get(n, {})
            pnl = self.lg.strategy_pnl(n)
            strat.append({"name": n, "stage": e.stage, "mult": self.alloc.multiplier(n), "n": e.n, "mean_bps": round(e.mean, 3), "t": round(e.t, 2),
                          "pnl": round(pnl, 2), "unreal": round(self.lg.unrealized(n), 2), "fees": round(s.get("fees", 0.0), 2),
                          "funding": round(s.get("funding", 0.0), 2), "rewards": round(s.get("rewards", 0.0), 2), "turnover": round(s.get("turnover", 0.0), 0), "fills": s.get("fills", 0),
                          "maker": s.get("maker", 0), "gross": round(x["strategy"].get(n, 0.0), 0), "disabled": self.risk.disabled.get(n),
                          "net_bps": round(1e4 * pnl / s["turnover"], 3) if s.get("turnover") else None, "evidence": a.evidence})
        pos = [{"strategy": s, "instrument": i, "qty": p.qty, "avg": p.avg, "mark": self.lg.exit_px(i, p.qty),
                "unreal": round(p.qty * (self.lg.exit_px(i, p.qty) - p.avg), 2), "notional": round(p.qty * self.lg.marks[i].mid, 2), "opened": p.opened}
               for (s, i), p in self.lg.pos.items() if p.qty]
        return {"ts": now, "wall": time.time(), "started": self.t_start, "equity": round(E, 2), "capital": self.lg.capital,
                "day_pnl": round(cov - self.risk.day_equity, 2), "covered": round(cov, 2), "peak": round(self.risk.peak, 2), "kill": self.kill.info if self.kill.tripped else None,
                "exposure": {k: ({a: round(b, 2) for a, b in v.items()} if isinstance(v, dict) else round(v, 2)) for k, v in x.items()},
                "strategies": strat, "positions": pos, "orders": len(self.orders), "counts": dict(self.counts), "brake": round(self.braking(), 3), "latency_ms": round(self.lat * 1e3),
                "feed": round(max(0.0, now - (self.risk.last_feed or self.t_start or now)), 1),      # secondi dall'ultimo prezzo
                "denials": dict(self.risk.denials), "fills": self.fills_ring[-60:], "curve": self.equity_curve[-3000:][::max(1, len(self.equity_curve[-3000:]) // 600)]}

    def dump(self) -> dict:
        return {"v": 1, "ts": self.now(), "ledger": self.lg.dump(), "risk": self.risk.dump(), "alloc": self.alloc.dump(), "seq": self._seq,
                "curve": self.equity_curve[-20000:], "hour_mark": self._hour_mark, "hour": self._hour, "owed": self.owed, "brake": self.brake.dump()}

    def load(self, d: dict) -> None:
        self.lg.load(d["ledger"])
        self.risk.load(d["risk"])
        for s, e in d["alloc"].items():
            a = self.alphas.get(s)
            if a is None:
                continue
            if e.get("params", "") != a.params:
                self.j.log("allocator", "parametri cambiati: le prove raccolte valevano per la versione di prima, si riparte da zero", strategy=s,
                           old=e.get("params", ""), new=a.params, n=e["n"], mean_bps=round(e["mean"], 3))
                continue
            self.alloc.load({**self.alloc.dump(), s: {**e, "max_dd": a.max_dd, "max_mult": a.max_mult}})      # i tetti sono quelli scritti nel codice
        self._seq = d["seq"]
        self.equity_curve = [tuple(x) for x in d["curve"]]
        self._hour_mark = {k: tuple(v) for k, v in d["hour_mark"].items()}
        self._off = d.get("hour") or int(d["ts"]) // 3600
        self.owed = [list(x) for x in d.get("owed", [])]
        self.brake.load(d.get("brake", {}))

    def close_orphans(self, taker_fee) -> int:
        """Dopo un crash il conto simulato riparte vuoto: le posizioni salvate si chiudono al prezzo corrente, fee inclusa."""
        n = 0
        now = self.now()
        for (s, i), p in list(self.lg.pos.items()):
            m = self.lg.marks.get(i)
            if p.qty and m and now - m.ts < 30:
                px, side = self.lg.exit_px(i, p.qty), -1 if p.qty > 0 else 1
                fee = taker_fee(i, abs(p.qty), px)
                ep = self.lg.on_fill(Fill(s, i, side, abs(p.qty), px, fee, now))
                self.j.log("orphan", "riavvio: posizione orfana chiusa al mercato con fee taker", strategy=s, instrument=i, px=px, fee=round(fee, 4))
                if ep and s in self.alphas:
                    self._episode(self.alphas[s], ep)
                n += 1
        self.risk.invalidate()
        return n


def finite(x: float) -> bool:
    return x is not None and math.isfinite(x)
