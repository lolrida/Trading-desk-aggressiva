"""Fair value dei mercati up/down di Polymarket: probabilità che la TWAP finale superi quella iniziale.

Regola di risoluzione: TWAP Chainlink a 60 s alla fine >= TWAP a 60 s all'inizio.
  prima degli ultimi 60 s:  media attesa = prezzo attuale, varianza = sigma^2 * (tau - 40)
  negli ultimi 60 s:        una parte della TWAP è già nota, il resto ha varianza sigma^2 * tau^3 / 3 / 60^2
"""
from __future__ import annotations

import math
from collections import deque

SQ2 = math.sqrt(2.0)


def ncdf(x: float) -> float:
    return 0.5 * math.erfc(-x / SQ2)


def p_up(spot: float, strike: float, sigma_s: float, tau: float, twap_sum: float = 0.0, twap_sec: float = 0.0) -> float:
    """sigma_s: volatilità per radice di secondo (frazione). twap_sum: integrale del prezzo negli ultimi `twap_sec` secondi già trascorsi."""
    if tau <= 0:
        return float(twap_sum / max(twap_sec, 1e-9) >= strike)
    if tau >= 60:
        m, v = spot, sigma_s * sigma_s * (tau - 40.0)
    else:
        m = (twap_sum + spot * tau) / (twap_sec + tau) if twap_sec > 0 else spot
        v = sigma_s * sigma_s * tau ** 3 / 3 / 3600.0
    return ncdf((m / strike - 1.0) / math.sqrt(max(v, 1e-18)))


class Twap:
    """TWAP mobile a 60 secondi su campioni irregolari."""

    def __init__(self, win: float = 60.0) -> None:
        self.w, self.q, self.sum = win, deque(), 0.0

    def push(self, t: float, px: float) -> None:
        if self.q and t <= self.q[-1][0]:
            return
        self.q.append((t, px))
        while len(self.q) > 1 and self.q[1][0] <= t - self.w:
            self.q.popleft()

    def integral(self, a: float, b: float) -> tuple[float, float]:
        """(integrale del prezzo, secondi coperti) nell'intervallo [a, b], con prezzo costante a tratti."""
        s = c = 0.0
        q = self.q
        for i, (t, p) in enumerate(q):
            e = q[i + 1][0] if i + 1 < len(q) else b
            lo, hi = max(a, t), min(b, e)
            if hi > lo:
                s += p * (hi - lo)
                c += hi - lo
        return s, c

    def value(self, now: float) -> float:
        s, c = self.integral(now - self.w, now)
        return s / c if c > 0 else float("nan")


class Vol:
    """Volatilità per radice di secondo da rendimenti a 5 s, EWMA con memoria di 10 minuti e una soglia minima."""

    def __init__(self, half: float = 600.0, floor: float = 0.25 / math.sqrt(365.25 * 86400)) -> None:
        self.h, self.floor, self.v, self.t, self.p, self.n = half, floor, 0.0, 0.0, 0.0, 0

    def push(self, t: float, px: float) -> None:
        if not self.t:
            self.t, self.p = t, px
            return
        dt = t - self.t
        if dt < 5:
            return
        r = math.log(px / self.p)
        k = 0.5 ** (dt / self.h)
        x = r * r / dt
        self.v = x if not self.n else self.v * k + x * (1 - k)
        self.n += 1
        self.t, self.p = t, px

    @property
    def sigma(self) -> float:
        return max(self.floor, math.sqrt(self.v))
