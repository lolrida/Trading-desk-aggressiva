"""Famiglie di segnali sul panel orario crypto. Ogni funzione legge solo righe <= t.

Un punteggio alto significa "comprare". Il segno non è dato per scontato: dove la letteratura è
divisa (momentum o reversal) la griglia contiene entrambi, e ogni variante conta come tentativo
nello Sharpe deflazionato.
"""
from __future__ import annotations

import itertools
from collections.abc import Callable

import numpy as np

from .panel import Panel

TRADFI = {s + "USDT" for s in """XAU XAG XAUT PAXG SNDK SOXL SKHYNIX SPCX CL MU KORU BZ SKHY NVDA SOXS SNXX CRCL MSTR INTC
QQQ DRAM EWY TSLA SAMSUNG MRVL GOOGL AMD NBIS SPY MUU TQQQ COIN HOOD AMZN META AAPL MSFT PLTR USDC BUSD TUSD FDUSD BTCDOM
DEFI FOOTBALL BLUEBIRD""".split()}


def rets(p: Panel, t: np.ndarray, L: int, skip: int = 0) -> np.ndarray:
    a, b = p.c[t - skip], p.c[np.maximum(t - L, 0)]
    return np.where((t - L)[:, None] >= 0, a / b - 1, np.nan)


def hvol(p: Panel, t: np.ndarray, L: int) -> np.ndarray:
    """Volatilità oraria realizzata su L ore."""
    lr = np.diff(np.log(p.c), axis=0, prepend=np.nan)
    lr = np.nan_to_num(lr)
    c1, c2 = np.cumsum(lr, 0), np.cumsum(lr * lr, 0)
    a = np.maximum(t - L, 0)
    m, s = (c1[t] - c1[a]) / L, (c2[t] - c2[a]) / L
    return np.sqrt(np.maximum(s - m * m, 1e-12))


def rollmean(x: np.ndarray, t: np.ndarray, L: int) -> np.ndarray:
    c = np.cumsum(np.nan_to_num(x), 0)
    return (c[t] - c[np.maximum(t - L, 0)]) / L


def s_mom(p, t, L, skip=0, sgn=1): return sgn * rets(p, t, L, skip) / hvol(p, t, max(L, 168))
def s_carry(p, t, L): return -rollmean(p.fund, t, L)
def s_flow(p, t, L, sgn=1): return sgn * (rollmean(p.tb, t, L) - rollmean(p.tb, t, 24 * 30))
def s_lowvol(p, t, L): return -hvol(p, t, L)


def s_volshock(p, t, L, sgn=-1):
    """Movimento forte con volume anomalo: rimbalzo (sgn=-1) o continuazione (sgn=+1)."""
    v = np.log1p(rollmean(p.qv, t, L)) - np.log1p(rollmean(p.qv, t, 24 * 30))
    return sgn * rets(p, t, L) / hvol(p, t, 168) * np.maximum(v, 0)


def s_resid(p, t, L, sgn=-1):
    """Rendimento residuo rispetto a BTC: reversal statistico depurato dal mercato."""
    b = p.sym.index("BTCUSDT")
    r = rets(p, t, L)
    vol = hvol(p, t, 24 * 14)
    beta = np.clip(vol / vol[:, [b]] * 0.7, 0.3, 2.5)     # correlazione media ipotizzata 0.7
    return sgn * (r - beta * r[:, [b]]) / vol


def s_season(p, t, days):
    """Periodicità intraday: media dello stesso orario nei giorni passati (applicata all'ora successiva)."""
    out = np.zeros((len(t), p.c.shape[1]))
    o = p.o
    for d in range(1, days + 1):
        e = t + 1 - 24 * d                                # ora e -> e+1 dei giorni precedenti: tutta nel passato
        ok = e >= 0
        r = np.zeros_like(out)
        r[ok] = np.nan_to_num(o[e[ok] + 1] / o[e[ok]] - 1)
        out += r
    return out / days


def s_trend(p, t, L):
    """Trend direzionale: rendimento normalizzato, saturo a due deviazioni."""
    return np.clip(rets(p, t, L) / (hvol(p, t, max(L, 336)) * np.sqrt(L)), -2, 2) / 2


def s_breakout(p, t, L):
    from numpy.lib.stride_tricks import sliding_window_view as sw
    hi = np.full((len(t), p.c.shape[1]), np.nan)
    lo = hi.copy()
    ok = t >= L
    w = sw(p.c, L, axis=0)                                # w[i] copre c[i : i+L]
    i = t[ok] - L + 1
    for s in range(0, len(i), 256):
        hi[np.flatnonzero(ok)[s:s + 256]] = w[i[s:s + 256]].max(-1)
        lo[np.flatnonzero(ok)[s:s + 256]] = w[i[s:s + 256]].min(-1)
    return 2 * (p.c[t] - lo) / np.where(hi > lo, hi - lo, np.nan) - 1


def grid(**k) -> list[dict]:
    return [dict(zip(k, v)) for v in itertools.product(*k.values())]


# famiglia -> (funzione, modo di costruzione, passo in ore, giorni/barre di tenuta, griglia)
FAMILIES: dict[str, tuple[Callable, str, list[dict]]] = {
    "xs_momentum": (s_mom, "xs", grid(step=[24], hold=[1, 3, 7], top=[20, 40], L=[72, 168, 336, 720, 1440], skip=[0, 24], sgn=[1])),
    "xs_reversal": (s_mom, "xs", grid(step=[4, 8, 24], hold=[1, 2], top=[20, 40], L=[4, 12, 24, 72], sgn=[-1])),
    "xs_residual": (s_resid, "xs", grid(step=[4, 8, 24], hold=[1, 3], top=[20, 40], L=[8, 24, 72, 168], sgn=[-1, 1])),
    "xs_carry": (s_carry, "xs", grid(step=[8, 24], hold=[1, 3, 7], top=[20, 40], L=[24, 72, 168, 336])),
    "xs_takerflow": (s_flow, "xs", grid(step=[8, 24], hold=[1, 3], top=[20, 40], L=[8, 24, 72, 168], sgn=[-1, 1])),
    "xs_volshock": (s_volshock, "xs", grid(step=[4, 24], hold=[1, 3], top=[20, 40], L=[4, 24, 72], sgn=[-1, 1])),
    "xs_lowvol": (s_lowvol, "xs", grid(step=[24], hold=[1, 7], top=[20, 40], L=[168, 720])),
    "xs_season": (s_season, "xs", grid(step=[1], hold=[1], top=[10, 20], days=[14, 40])),
    "ts_trend": (s_trend, "ts", grid(step=[8, 24], hold=[1, 3], top=[5, 10, 20], L=[72, 168, 336, 720, 1440])),
    "ts_breakout": (s_breakout, "ts", grid(step=[24], hold=[1, 3], top=[5, 10, 20], L=[168, 336, 720, 1440])),
}


def build_weights(score: np.ndarray, mask: np.ndarray, vol: np.ndarray, mode: str, hold: int, q: float = 0.2) -> np.ndarray:
    """Pesi a esposizione lorda 1. xs: long/short quintili neutrali. ts: direzionale per asset."""
    s = np.where(mask & np.isfinite(score), score, np.nan)
    iv = np.where(mask, 1 / np.maximum(vol, 1e-4), 0.0)
    if mode == "xs":
        n = np.isfinite(s).sum(1)
        k = np.maximum(2, np.round(n * q)).astype(int)
        rk = np.argsort(np.argsort(np.where(np.isfinite(s), s, np.inf), axis=1), axis=1)
        lo = np.isfinite(s) & (rk < k[:, None])
        hi = np.isfinite(s) & (rk >= (n - k)[:, None])
        ok = (n >= 8)[:, None]
        a, b = np.where(hi & ok, iv, 0.0), np.where(lo & ok, iv, 0.0)
        W = 0.5 * a / np.maximum(a.sum(1, keepdims=True), 1e-12) - 0.5 * b / np.maximum(b.sum(1, keepdims=True), 1e-12)
    else:
        w = np.nan_to_num(s) * iv
        W = w / np.maximum((mask * iv).sum(1, keepdims=True), 1e-12)
    if hold > 1:                                              # tranche sovrapposte: niente fortuna sul giorno di ribilancio
        c = np.vstack([np.zeros((1, W.shape[1])), np.cumsum(W, 0)])
        i = np.arange(1, len(W) + 1)
        j = np.maximum(i - hold, 0)
        W = (c[i] - c[j]) / hold
    return W
