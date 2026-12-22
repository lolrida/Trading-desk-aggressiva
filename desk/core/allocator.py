"""Scala le size solo quando l'edge netto è confermato dai fatti, e le taglia quando svanisce.

Il problema di controllare le statistiche a ogni trade è che prima o poi un t-test "passa" per caso.
Per questo si usano sequenze di confidenza asintotiche (Waudby-Smith et al.), valide a ogni istante:
la probabilità di confermare un edge inesistente resta sotto alfa anche guardando di continuo.

Stadi:  BENCHED 0x -> INCUBATION 0.25x -> PROBATION 0.5x -> CONFIRMED 1x -> SCALED fino a 2x
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass

from .journal import Journal

MULT = {"BENCHED": 0.0, "INCUBATION": 0.25, "PROBATION": 0.5, "CONFIRMED": 1.0, "SCALED": 2.0}
MIN_OBS = 20             # sotto questa soglia non si giudica
MIN_OBS_SCALED = 200
MAX_STRATEGY_DD = 0.02   # drawdown della strategia / equity del desk: panchina (default, per chi fa molti trade)


@dataclass(slots=True)
class Evidence:
    n: int = 0
    mean: float = 0.0        # bps netti per osservazione
    m2: float = 0.0
    pnl: float = 0.0
    peak: float = 0.0
    stage: str = "INCUBATION"
    pinned: bool = False     # panchina decisa a mano o per drawdown: non rientra da sola
    max_dd: float = MAX_STRATEGY_DD
    max_mult: float = 2.0    # tetto al moltiplicatore, dove la leva in più peggiora il profilo
    params: str = ""         # versione dei parametri a cui si riferiscono queste prove

    @property
    def std(self) -> float:
        return math.sqrt(self.m2 / (self.n - 1)) if self.n > 1 else 0.0

    @property
    def t(self) -> float:
        return self.mean / (self.std / math.sqrt(self.n)) if self.n > 1 and self.std > 0 else 0.0


def cs_radius(n: int, std: float, alpha: float, n_opt: int = 100) -> float:
    """Raggio della sequenza di confidenza unilaterale a livello 1-alpha, più stretta attorno a n_opt."""
    if n < 2 or std <= 0:
        return math.inf
    a = 2 * alpha
    rho2 = (-2 * math.log(a) + math.log(-2 * math.log(a) + 1)) / n_opt
    v = n * rho2 + 1
    return std * math.sqrt(2 * v / (n * n * rho2) * math.log(math.sqrt(v) / a))


class Allocator:
    def __init__(self, journal: Journal):
        self.j = journal
        self.ev: dict[str, Evidence] = {}

    def register(self, strat: str, stage: str = "INCUBATION", max_dd: float = MAX_STRATEGY_DD, max_mult: float = 2.0, params: str = "") -> None:
        self.ev.setdefault(strat, Evidence(stage=stage, max_dd=max_dd, max_mult=max_mult, params=params))

    def multiplier(self, strat: str) -> float:
        e = self.ev.get(strat)
        return min(MULT[e.stage], e.max_mult) if e else 0.0

    def observe(self, strat: str, net_bps: float, pnl: float, equity: float) -> str:
        """Una osservazione = un round trip chiuso, o un'ora di P&L per chi quota di continuo."""
        e = self.ev.setdefault(strat, Evidence())
        if not math.isfinite(net_bps):
            return e.stage
        e.n += 1
        d = net_bps - e.mean
        e.mean += d / e.n
        e.m2 += d * (net_bps - e.mean)
        e.pnl += pnl
        e.peak = max(e.peak, e.pnl)
        new, why = self._stage(e, equity)
        if new != e.stage:
            self.j.log("allocator", why, strategy=strat, old=e.stage, new=new, mult=MULT[new], n=e.n,
                       mean_bps=round(e.mean, 3), t=round(e.t, 2))
            e.stage = new
        return e.stage

    def _stage(self, e: Evidence, equity: float) -> tuple[str, str]:
        if e.pinned:
            return "BENCHED", "in panchina fino a riarmo manuale"
        if e.peak - e.pnl > e.max_dd * equity:
            e.pinned = True
            return "BENCHED", f"drawdown di strategia {e.peak - e.pnl:,.0f} USD oltre {e.max_dd:.0%} dell'equity"
        if e.n < MIN_OBS:
            return e.stage, "osservazioni insufficienti"
        lo95, lo80 = e.mean - cs_radius(e.n, e.std, 0.05), e.mean - cs_radius(e.n, e.std, 0.20)
        hi80 = e.mean + cs_radius(e.n, e.std, 0.20)
        s = f"n={e.n}, media {e.mean:.2f} bps, estremo inferiore al 95% {lo95:.2f}"
        if hi80 < 0:
            return "BENCHED", f"edge netto negativo: {s}"
        if lo95 > 0:
            return ("SCALED", f"edge confermato con campione ampio: {s}") if e.n >= MIN_OBS_SCALED \
                else ("CONFIRMED", f"edge netto confermato: {s}")
        if lo80 > 0:
            return "PROBATION", f"edge probabile, non ancora confermato: {s}"
        # chi è entrato in PROBATION grazie a un holdout storico non retrocede solo perché il paper è ancora corto
        if e.stage == "PROBATION" and e.n < MIN_OBS_SCALED and e.mean > -e.std / math.sqrt(e.n):
            return "PROBATION", f"evidenza storica, paper ancora corto: {s}"
        return "INCUBATION", f"edge non dimostrato: {s}"

    def confirmed(self) -> list[str]:
        return [s for s, e in self.ev.items() if e.stage in ("CONFIRMED", "SCALED")]

    def dump(self) -> dict:
        return {s: asdict(e) for s, e in self.ev.items()}

    def load(self, d: dict) -> None:
        self.ev = {s: Evidence(**e) for s, e in d.items()}
