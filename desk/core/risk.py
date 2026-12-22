"""Risk engine pre-trade e continuo. Tutto Python puro, limiti da desk/core/limits.py.

Ogni ordine passa da `check()`, che lo approva, lo riduce fino a rientrare nei limiti o lo nega.
`tick()` gira di continuo e fa scattare il kill-switch su perdita giornaliera, drawdown, feed muto,
loop di ordini, divergenza contabile. Ridurre il rischio è sempre permesso, anche dopo il kill.
"""
from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone

from .journal import Journal
from .killswitch import KillSwitch
from .ledger import Ledger
from .limits import CLASS_LIMITS, CLUSTERS, DESK_LIMITS, ClassLimits, DeskLimits
from .types import Instrument, Intent, Verdict

EPS = 1e-12


@dataclass(slots=True)
class Working:
    strategy: str
    instrument: str
    side: int
    qty: float
    px: float
    stop: float
    reduce: bool


class RiskEngine:
    def __init__(self, ledger: Ledger, kill: KillSwitch, journal: Journal, *,
                 desk: DeskLimits = DESK_LIMITS, classes: dict[str, ClassLimits] | None = None):
        self.lg, self.kill, self.j, self.D = ledger, kill, journal, desk
        self.C = dict(classes or CLASS_LIMITS)
        self._guard_limits()
        self.working: dict[str, Working] = {}
        self.order_ts: deque[float] = deque()
        self.rejects = 0
        self.day = ""
        self.day_equity = self.peak = ledger.equity()
        self.base = time.time()                                  # da quando si misura il massimo
        self.day_strat: dict[str, float] = {}
        self.disabled: dict[str, str] = {}        # strategia -> motivo, si azzera a fine giornata UTC
        self.hedge: dict[str, float] = {}         # strategia -> guadagno della sua altra gamba, che sta in un altro nodo
        self.last_feed = 0.0
        self.awake = 0.0                                          # ora del primo controllo: serve se i prezzi non arrivano mai
        self.denials: dict[str, int] = {}
        self._eq = self.day_equity
        self._eq_ts = -1.0

    def _guard_limits(self) -> None:
        """I limiti passati dal chiamante possono solo essere più stretti di quelli hard-coded."""
        for k in self.D.__dataclass_fields__:
            v, h = getattr(self.D, k), getattr(DESK_LIMITS, k)
            if (v < h) if k == "min_order_usd" else (v > h):
                raise ValueError(f"DeskLimits.{k}={v} più largo del limite hard-coded {h}")
        for c, lim in self.C.items():
            hard = CLASS_LIMITS[c]
            for k in lim.__dataclass_fields__:
                v, h = getattr(lim, k), getattr(hard, k)
                if (v < h) if k == "default_stop" else (v > h):
                    raise ValueError(f"{c}.{k}={v} più largo del limite hard-coded {h}")

    # ---------------------------------------------------------------- misure
    def equity(self, now: float | None = None) -> float:
        now = time.time() if now is None else now
        if now - self._eq_ts > 0.05 or now < self._eq_ts:
            self._eq, self._eq_ts = self.lg.equity(), now
        return self._eq

    def covered(self, now: float | None = None) -> float:
        """Equity su cui si misurano le perdite: la nostra più le gambe di copertura tenute altrove. Le size usano solo la nostra."""
        return self.equity(now) + sum(self.hedge.values())

    def invalidate(self) -> None:
        self._eq_ts = -1.0

    def _stop_of(self, ins: Instrument, stop: float) -> float:
        # lo stop dichiarato non può azzerare il rischio: minimo un quinto del default di classe
        d = self.C[ins.cls].default_stop
        return max(stop, d / 5) if stop > 0 else d

    def _worst(self) -> dict[str, tuple[float, float, float]]:
        """strumento -> (netto, compravendite in coda lato buy, lato sell) in quantità."""
        w = {i: [q, 0.0, 0.0] for i, q in self.lg.net.items() if q}
        for o in self.working.values():
            r = w.setdefault(o.instrument, [self.lg.net.get(o.instrument, 0.0), 0.0, 0.0])
            r[1 if o.side > 0 else 2] += o.qty
        return {k: tuple(v) for k, v in w.items()}

    def exposure(self) -> dict:
        """Fotografia dell'esposizione nel caso peggiore (tutti gli ordini in coda eseguiti dal lato sbagliato)."""
        gross = 0.0
        by_class: dict[str, float] = {}
        cluster: dict[str, float] = {}
        for i, (net, buys, sells) in self._worst().items():
            ins = self.lg.instruments[i]
            px = self.lg.marks[i].mid
            n = max(abs(net + buys), abs(net - sells)) * px
            gross += n
            by_class[ins.cls] = by_class.get(ins.cls, 0.0) + n
            c = ins.cluster or CLUSTERS[ins.cls]
            sgn = -1.0 if c.startswith("-") else 1.0
            c = c.lstrip("-")
            cluster[c] = cluster.get(c, 0.0) + sgn * net * px
        heat = 0.0
        strat: dict[str, float] = {}
        for (s, i), p in self.lg.pos.items():
            if p.qty:
                n = abs(p.qty) * self.lg.marks[i].mid
                heat += n * self._stop_of(self.lg.instruments[i], p.stop)
                strat[s] = strat.get(s, 0.0) + n
        for o in self.working.values():
            if not o.reduce:
                n = o.qty * o.px
                # quote bilaterali della stessa strategia: ne può restare aperta una sola
                heat += n * o.stop * 0.5
                strat[o.strategy] = strat.get(o.strategy, 0.0) + n * 0.5
        return {"gross": gross, "by_class": by_class, "cluster": cluster, "heat": heat, "strategy": strat}

    # ---------------------------------------------------------------- pre-trade
    def _deny(self, it: Intent, code: str, detail: str, quiet: bool = False) -> Verdict:
        self.denials[code] = self.denials.get(code, 0) + 1
        if not quiet or self.denials[code] % 200 == 1:
            self.j.log("risk_deny", detail, code=code, strategy=it.strategy, instrument=it.instrument, side=it.side,
                       qty=it.qty, px=it.px, intent=it.reason)
        return Verdict(False, 0.0, code, detail)

    def check(self, it: Intent, now: float | None = None) -> Verdict:
        now = time.time() if now is None else now
        ins = self.lg.instruments.get(it.instrument)
        if ins is None:
            return self._deny(it, "UNKNOWN_INSTRUMENT", "strumento non registrato")
        if not it.reason.strip():
            return self._deny(it, "NO_REASON", "ordine senza motivo")
        if it.side not in (1, -1) or not (math.isfinite(it.qty) and math.isfinite(it.px) and math.isfinite(it.stop)) \
                or it.qty <= 0 or it.px <= 0 or it.stop < 0:
            return self._deny(it, "BAD_ORDER", f"parametri non validi side={it.side} qty={it.qty} px={it.px}")

        # limiti di frequenza: valgono anche per chi riduce, ma solo il runaway fa scattare il kill
        while self.order_ts and now - self.order_ts[0] > 60:
            self.order_ts.popleft()
        n60 = len(self.order_ts)
        if n60 >= self.D.runaway_orders_per_min:
            self.trip("RUNAWAY_ORDERS", f"{n60} ordini in 60 secondi")

        p = self.lg.pos.get((it.strategy, it.instrument))
        own = p.qty if p else 0.0
        if it.reduce_only:
            pend = sum(o.qty for o in self.working.values()
                       if o.reduce and o.strategy == it.strategy and o.instrument == it.instrument and o.side == it.side)
            room = abs(own) - pend
            if own * it.side >= 0 or room <= EPS:
                return self._deny(it, "NOTHING_TO_REDUCE", f"posizione {own}, già in chiusura {pend}", quiet=True)
            self.order_ts.append(now)
            q = min(it.qty, room)
            return Verdict(True, q, "OK" if q >= it.qty - EPS else "RESIZED", "riduzione del rischio")

        if self.kill.tripped:
            return self._deny(it, "KILLED", f"kill-switch attivo: {self.kill.info['code']}", quiet=True)
        if it.strategy in self.disabled:
            return self._deny(it, "STRATEGY_DISABLED", self.disabled[it.strategy], quiet=True)
        L = self.C[ins.cls]
        m = self.lg.marks[it.instrument]
        if m.mid <= 0 or now - m.ts > L.stale_sec:
            return self._deny(it, "STALE_QUOTE", f"quota vecchia di {now - m.ts:.1f}s (max {L.stale_sec}s)", quiet=True)
        if abs(it.px / m.mid - 1) > L.collar and ins.cls != "prediction" or \
                ins.cls == "prediction" and abs(it.px - m.mid) > L.collar:
            return self._deny(it, "PRICE_COLLAR", f"prezzo {it.px} troppo lontano dal mid {m.mid}")
        if n60 >= self.D.max_orders_per_min:
            return self._deny(it, "RATE_MIN", f"{n60} ordini in 60 secondi", quiet=True)
        if len(self.order_ts) >= self.D.max_orders_per_sec and now - self.order_ts[-self.D.max_orders_per_sec] < 1:
            return self._deny(it, "RATE_SEC", "troppi ordini al secondo", quiet=True)

        E = self.equity(now)
        if E <= 0:
            return self._deny(it, "NO_EQUITY", f"equity {E:.2f}")
        D, x = self.D, self.exposure()
        scale = 0.5 if (self.day_equity - self.covered(now)) >= D.soft_daily_loss * self.day_equity else 1.0
        stop = self._stop_of(ins, it.stop)
        net, buys, sells = self._worst().get(it.instrument, (self.lg.net.get(it.instrument, 0.0), 0.0, 0.0))
        same = net + buys if it.side > 0 else net - sells           # esposizione nel verso dell'ordine
        free = max(0.0, -it.side * same)                            # parte che chiude esposizione esistente
        used = max(0.0, it.side * same) * m.mid
        cl = ins.cluster or CLUSTERS[ins.cls]
        csgn = -1.0 if cl.startswith("-") else 1.0
        cnet = x["cluster"].get(cl.lstrip("-"), 0.0) * csgn * it.side
        rooms = {
            "MAX_ORDER": L.max_order * E * scale,
            "MAX_POSITION": L.max_position * E * scale - used,
            "CLASS_LEVERAGE": L.max_leverage * E - x["by_class"].get(ins.cls, 0.0),
            "GROSS_LEVERAGE": D.max_gross_leverage * E - x["gross"],
            "STRATEGY_GROSS": D.max_strategy_gross * E - x["strategy"].get(it.strategy, 0.0),
            "PORTFOLIO_HEAT": (D.max_heat * E - x["heat"]) / stop,
            "TRADE_RISK": D.max_trade_risk * E * scale / stop - max(0.0, own * it.side) * m.mid,
            "CLUSTER_NET": D.max_cluster_net * E - cnet,
        }
        lim = min(rooms, key=rooms.get)
        allowed = max(0.0, rooms[lim]) / it.px
        q = min(it.qty, free + allowed)
        if q * it.px < D.min_order_usd and q < it.qty - EPS:
            return self._deny(it, lim, f"spazio residuo ${max(0.0, rooms[lim]):,.0f} insufficiente", quiet=True)
        self.order_ts.append(now)
        if q < it.qty - EPS:
            return Verdict(True, q, "RESIZED", lim)
        return Verdict(True, it.qty, "OK")

    # ---------------------------------------------------------------- ciclo di vita ordini
    def reserve(self, oid: str, it: Intent, qty: float) -> None:
        ins = self.lg.instruments[it.instrument]
        self.working[oid] = Working(it.strategy, it.instrument, it.side, qty, it.px, self._stop_of(ins, it.stop), it.reduce_only)

    def release(self, oid: str) -> None:
        self.working.pop(oid, None)

    def filled(self, oid: str, qty: float) -> None:
        self.rejects = 0
        self.invalidate()
        w = self.working.get(oid)
        if w is not None:
            w.qty -= qty
            if w.qty <= EPS:
                del self.working[oid]

    def on_reject(self, oid: str, why: str) -> None:
        self.release(oid)
        self.rejects += 1
        if self.rejects >= self.D.max_consecutive_rejects:
            self.trip("REJECT_STORM", f"{self.rejects} rifiuti consecutivi, ultimo: {why}")

    # ---------------------------------------------------------------- controllo continuo
    def trip(self, code: str, detail: str) -> bool:
        first = self.kill.trip(code, detail)
        if first:
            self.j.log("KILL", detail, code=code, equity=self.lg.equity())
        return first

    def on_feed(self, ts: float) -> None:
        self.last_feed = ts

    def tick(self, now: float | None = None) -> dict:
        """Ritorna {"kill": bool, "stop_strategies": [...]}: il chiamante deve chiudere le posizioni indicate."""
        now = time.time() if now is None else now
        self.kill.poll_manual()
        self.invalidate()
        E = self.covered(now)
        day = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")
        if day != self.day:
            self.day, self.day_equity = day, E
            self.day_strat = {s: self.lg.strategy_pnl(s) + self.hedge.get(s, 0.0) for s in self.lg.strategies()}
            if self.disabled:
                self.j.log("day_roll", "nuova giornata UTC: strategie riabilitate", strategies=list(self.disabled))
            self.disabled = {}
        self.peak = max(self.peak, E)
        D = self.D
        loss = self.day_equity - E
        if loss >= D.max_daily_loss * self.day_equity:
            self.trip("DAILY_LOSS", f"perdita di giornata {loss:,.0f} USD, {loss / self.day_equity:.2%} (max {D.max_daily_loss:.0%})")
        if self.peak - E >= D.max_drawdown * self.peak:
            self.trip("MAX_DRAWDOWN", f"drawdown {(self.peak - E) / self.peak:.2%} dal massimo (max {D.max_drawdown:.0%})")
        has_pos = any(p.qty for p in self.lg.pos.values())
        self.awake = self.awake or now
        quiet = now - (self.last_feed or self.awake)
        if has_pos and quiet > D.max_feed_silence_sec * (1 if self.last_feed else 3):      # appena partiti si concede il tempo di collegarsi
            self.trip("FEED_SILENT", f"nessun dato da {quiet:.0f}s con posizioni aperte")
        x = self.exposure()
        if x["gross"] > 1.25 * D.max_gross_leverage * max(E, 1.0):
            self.trip("OVER_LEVERAGED", f"leva lorda {x['gross'] / max(E, 1.0):.1f}x")
        stops = []
        for s in self.lg.strategies():
            if s in self.disabled:
                continue
            d = self.lg.strategy_pnl(s) + self.hedge.get(s, 0.0) - self.day_strat.get(s, 0.0)
            if d <= -D.max_strategy_daily_loss * self.day_equity:
                self.disabled[s] = f"perdita di giornata {d:,.0f} USD oltre il limite di strategia"
                self.j.log("strategy_stop", self.disabled[s], strategy=s)
                stops.append(s)
        return {"kill": self.kill.tripped, "stop_strategies": stops, "equity": self.equity(now), "exposure": x}

    def reconcile(self, external_equity: float) -> bool:
        """Confronta il ledger col conto dell'esecuzione (che in sandbox non conosce il funding)."""
        mine = self.lg.equity() + self.lg.funding_paid()
        gap = abs(mine - external_equity) / max(self.lg.capital, 1.0)
        if gap > self.D.max_ledger_mismatch:
            self.trip("LEDGER_MISMATCH", f"ledger {mine:,.2f} contro conto {external_equity:,.2f} ({gap:.2%})")
            return False
        return True

    # ---------------------------------------------------------------- persistenza
    def dump(self) -> dict:
        return {"day": self.day, "day_equity": self.day_equity, "peak": self.peak, "base": self.base, "day_strat": self.day_strat,
                "disabled": self.disabled, "hedge": self.hedge}

    def load(self, d: dict) -> None:
        self.day, self.day_equity, self.peak = d["day"], d["day_equity"], d["peak"]
        self.day_strat, self.disabled, self.hedge = dict(d["day_strat"]), dict(d["disabled"]), dict(d.get("hedge", {}))
        self.base = d.get("base", 0.0)
        t = self.kill.drawdown_rearm()
        if t > self.base:
            self.j.log("rearm", "riarmato a mano dopo un blocco per drawdown: il calo si misura dal capitale di adesso", old_peak=round(self.peak, 2))
            self.peak, self.base = 0.0, t                        # il primo controllo lo porta al valore di adesso
