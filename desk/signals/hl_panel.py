"""Panel orario Hyperliquid nello stesso formato del laboratorio: OHLC, volume in dollari, funding, rango di liquidità.

Le candele restano in cache e si scaricano solo quelle nuove: l'API pesa le richieste e ha un tetto al minuto.
Servono 160 giorni di prezzi: 60 per la finestra più lunga, 90 per la media di confronto della dispersione, più la
tenuta. Con meno storia i pesi dal vivo sarebbero diversi da quelli giudicati nella ricerca.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

from ..data.hyperliquid import candles, closed, every, funding, markets
from ..data.net import Net

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "data/hl/panel"
H = 3_600_000
NOT_CRYPTO = {"PAXG", "SPX", "STABLE", "USTC"}      # oro tokenizzato e stablecoin fuori dal paniere


HOURS, FUND_HOURS = 24 * 160, 24 * 72


async def load(n_cand: int = 45, hours: int = HOURS, with_funding: bool = False) -> dict:
    CACHE.mkdir(parents=True, exist_ok=True)
    now = time.time() * 1000
    async with Net(4) as net:
        mk = await markets(net, ("",))
        cand = sorted((c for c in mk if c not in NOT_CRYPTO), key=lambda c: -float(mk[c]["dayNtlVlm"]))[:n_cand]
        if "BTC" not in cand:
            cand.append("BTC")

        async def bars(c):
            f = CACHE / f"{c}.json"
            old = json.loads(f.read_text()) if f.exists() else []
            miss = int((now - old[-1][0]) // H) + 1 if old else hours
            if miss > 1:
                new = [[x["t"], float(x["o"]), float(x["h"]), float(x["l"]), float(x["c"]), float(x["v"])] for x in await candles(net, c, "1h", min(hours, miss + 1))]
                seen = {x[0] for x in new}
                old = ([x for x in old if x[0] not in seen] + new)[-hours:]
                f.write_text(json.dumps(old))
            return old

        async def fund(c):
            f = CACHE / f"{c}.funding.json"
            old = json.loads(f.read_text()) if f.exists() else []
            start = max(int(now - FUND_HOURS * H), old[-1][0] + 1 if old else 0)
            if now - start > H:
                new = [[t, r] for t, r, _ in await funding(net, c, start)]
                old = [x for x in old + new if x[0] > now - FUND_HOURS * H]
                f.write_text(json.dumps(old))
            return old
        B = await every(bars, cand)
        F = await every(fund, cand) if with_funding else [[]] * len(cand)
    ok = [(c, b, f) for c, b, f in zip(cand, B, F) if b]
    closed([b[-1][0] for _, b, _ in ok], "1h", now)
    t1 = max(b[-1][0] for _, b, _ in ok)
    ts = np.arange(t1 - (hours - 1) * H, t1 + H, H)
    T, N = hours, len(ok)
    m = {k: np.full((T, N), np.nan) for k in ("o", "h", "l", "c")}
    qv, fr = np.zeros((T, N)), np.zeros((T, N))
    for j, (_, b, f) in enumerate(ok):
        a = np.array(b)
        i = ((a[:, 0] - ts[0]) // H).astype(int)
        k = (i >= 0) & (i < T)
        for q, col in (("o", 1), ("h", 2), ("l", 3), ("c", 4)):
            m[q][i[k], j] = a[k, col]
        qv[i[k], j] = a[k, 5] * a[k, 4]
        if f:
            g = np.array(f)
            i = np.round((g[:, 0] - ts[0]) / H).astype(int)
            k = (i >= 0) & (i < T)
            fr[i[k], j] = g[k, 1]
    c = m["c"]
    for i in range(1, T):
        c[i] = np.where(np.isfinite(c[i]), c[i], c[i - 1])
    for q in ("o", "h", "l"):
        m[q] = np.where(np.isfinite(m[q]), m[q], c)
    # stesse regole di universo della ricerca: 45 giorni di vita, scambi nelle ultime 24 ore, volume medio a 30 giorni
    cv = np.vstack([np.zeros((1, N)), np.cumsum(qv, 0)])
    i = np.arange(T)
    adv = (cv[i + 1] - cv[np.maximum(i - 719, 0)]) / np.minimum(i + 1, 720)[:, None] * 24
    age = np.cumsum(np.isfinite(c), 0)
    live = (cv[i + 1] - cv[np.maximum(i - 23, 0)]) > 0
    good = (age >= 24 * 45) & live
    rk = np.argsort(np.argsort(np.where(good, -adv, np.inf), axis=1), axis=1)
    rk = np.where(good, rk, 9999).astype(np.int16)
    return {"ts": ts, "sym": np.array([c for c, _, _ in ok]), "rk": rk, "qv": qv, "fund": fr, **m}
