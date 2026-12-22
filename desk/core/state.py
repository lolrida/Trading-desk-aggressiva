"""State engine: microstruttura per strumento con aggiornamenti O(1) e snapshot compatti.

Gli agenti e le strategie leggono snapshot tipizzati e versionati, mai i flussi grezzi. Un modello
esterno (LLM o "System One" come Jev) può quindi giudicare uno stato piccolo e stabile, mentre a
decidere se accettarne il parere resta il codice.
"""
from __future__ import annotations

import math
from array import array
from typing import NamedTuple

LN2 = math.log(2)
RING = 7200  # due ore di mid campionato al secondo


class Snap(NamedTuple):
    v: int            # versione: cresce a ogni aggiornamento
    ts: float
    bid: float
    ask: float
    mid: float
    micro: float      # microprice pesato sulle quantità
    spread_bps: float
    imb: float        # sbilanciamento top of book, -1..1
    ofi_5s: float     # order flow imbalance normalizzato, -1..1
    ofi_60s: float
    tfi_30s: float    # trade flow imbalance, -1..1
    vol_1m: float     # deviazione standard per radice di secondo, in bps (memoria 1 min)
    vol_10m: float
    r_5s: float       # rendimento del mid in bps
    r_60s: float
    r_600s: float
    basis_bps: float  # mid contro indice/oracolo
    funding_h: float  # tasso orario
    trades_30s: float # nozionale scambiato, EWMA per secondo


class MicroState:
    __slots__ = ("v", "ts", "bid", "ask", "bs", "asz", "mid", "o5", "o60", "a5", "a60", "tb", "ts30", "v1", "v10",
                 "sp", "ring", "sec", "index", "mark", "funding", "nq", "nt", "t_ofi", "t_tr", "first")

    def __init__(self):
        self.v = self.nq = self.nt = 0
        self.ts = self.bid = self.ask = self.bs = self.asz = self.mid = 0.0
        self.o5 = self.o60 = self.a5 = self.a60 = self.tb = self.ts30 = self.v1 = self.v10 = self.sp = 0.0
        self.ring = array("d", bytes(8 * RING))
        self.sec = 0
        self.first = 0
        self.index = self.mark = self.funding = 0.0
        self.t_ofi = self.t_tr = 0.0

    def quote(self, bid: float, ask: float, bs: float, asz: float, ts: float) -> None:
        if bid <= 0 or ask <= 0 or ask < bid or ts < self.ts - 1e-9:
            return   # quote incrociate o fuori ordine non entrano nello stato
        if self.nq:
            # order flow imbalance di Cont, Kukanov e Stoikov
            e = (bs if bid >= self.bid else 0.0) - (self.bs if bid <= self.bid else 0.0) \
                - (asz if ask <= self.ask else 0.0) + (self.asz if ask >= self.ask else 0.0)
            dt = ts - self.t_ofi
            k5, k60 = math.exp(-LN2 * dt / 5), math.exp(-LN2 * dt / 60)
            self.o5, self.a5 = self.o5 * k5 + e, self.a5 * k5 + abs(e)
            self.o60, self.a60 = self.o60 * k60 + e, self.a60 * k60 + abs(e)
        self.t_ofi = ts
        self.bid, self.ask, self.bs, self.asz = bid, ask, bs, asz
        self.mid = mid = 0.5 * (bid + ask)
        spread = (ask - bid) / mid * 1e4
        self.sp = spread if not self.nq else self.sp + 0.05 * (spread - self.sp)
        s = int(ts)
        if s != self.sec:
            self._roll(s, mid)
        self.ts = ts
        self.nq += 1
        self.v += 1

    def _roll(self, s: int, mid: float) -> None:
        ring = self.ring
        if not self.sec:
            self.first = s
        else:
            prev = ring[self.sec % RING]
            for q in range(max(self.sec + 1, s - RING + 1), s):   # secondi senza quote: riporta l'ultimo mid
                ring[q % RING] = prev
            r = (mid / prev - 1) * 1e4 if prev > 0 else 0.0
            dt = s - self.sec
            k1, k10 = math.exp(-LN2 * dt / 60), math.exp(-LN2 * dt / 600)
            self.v1 = self.v1 * k1 + (1 - k1) * r * r / dt
            self.v10 = self.v10 * k10 + (1 - k10) * r * r / dt
        ring[s % RING] = mid
        self.sec = s

    def trade(self, px: float, qty: float, side: int, ts: float) -> None:
        k = math.exp(-LN2 * max(0.0, ts - self.t_tr) / 30) if self.t_tr else 0.0
        n = px * qty
        self.tb = self.tb * k + n * side
        self.ts30 = self.ts30 * k + n
        self.t_tr = max(self.t_tr, ts)
        self.nt += 1
        self.v += 1

    def ret(self, h: int) -> float:
        """Rendimento in bps sugli ultimi h secondi, usando solo mid già osservati."""
        if not self.sec or h >= RING or self.sec - h < self.first:
            return 0.0
        p = self.ring[(self.sec - h) % RING]
        return (self.mid / p - 1) * 1e4 if p > 0 else 0.0

    def warm(self, secs: int) -> bool:
        return bool(self.sec) and self.sec - self.first >= secs

    def snap(self, now: float | None = None) -> Snap:
        q = self.bs + self.asz
        mid = self.mid
        k = math.exp(-LN2 * max(0.0, (now or self.ts) - self.t_tr) / 30) if self.t_tr else 0.0
        ref = self.index or self.mark
        return Snap(self.v, self.ts, self.bid, self.ask, mid,
                    (self.bid * self.asz + self.ask * self.bs) / q if q > 0 else mid,
                    (self.ask - self.bid) / mid * 1e4 if mid else 0.0,
                    (self.bs - self.asz) / q if q > 0 else 0.0,
                    self.o5 / self.a5 if self.a5 > 0 else 0.0, self.o60 / self.a60 if self.a60 > 0 else 0.0,
                    self.tb / self.ts30 if self.ts30 > 0 else 0.0,
                    math.sqrt(self.v1), math.sqrt(self.v10), self.ret(5), self.ret(60), self.ret(600),
                    (mid / ref - 1) * 1e4 if ref and mid else 0.0, self.funding, self.ts30 * k * LN2 / 30)


class StateEngine:
    def __init__(self):
        self.s: dict[str, MicroState] = {}

    def __getitem__(self, iid: str) -> MicroState:
        m = self.s.get(iid)
        if m is None:
            m = self.s[iid] = MicroState()
        return m

    def snapshot(self, now: float | None = None) -> dict[str, Snap]:
        return {i: m.snap(now) for i, m in self.s.items() if m.nq}
