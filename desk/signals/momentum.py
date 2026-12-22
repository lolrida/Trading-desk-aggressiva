"""Portafoglio momentum crypto calcolato su dati Hyperliquid, con la stessa regola del holdout 2020-2021.

    python -m desk.signals.momentum          # scrive var/signals/momentum.json

Gira una volta al giorno dopo le 00:00 UTC (e all'avvio). Scrive pesi, non ordini: chi esegue è l'alpha nel nodo.
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import numpy as np

from ..data.hyperliquid import candles, closed, every, markets
from ..data.net import Net
from ..research.holdout import RULE, rank01

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "var/signals/momentum.json"
CACHE = ROOT / "data/hl/mom_cache"
H = 3_600_000
NOT_CRYPTO = {"PAXG", "SPX", "STABLE", "USTC"}      # oro tokenizzato e stablecoin fuori dal paniere


async def load(n_cand: int = 45, hours: int = 24 * 72) -> tuple[list[str], np.ndarray, np.ndarray, np.ndarray]:
    """(coin, ts, close, volume in dollari): matrici orarie allineate, solo barre chiuse."""
    CACHE.mkdir(parents=True, exist_ok=True)
    now = time.time() * 1000
    async with Net(4) as net:
        mk = await markets(net, ("",))
        cand = sorted((c for c in mk if c not in NOT_CRYPTO), key=lambda c: -float(mk[c]["dayNtlVlm"]))[:n_cand]

        async def one(c):
            f = CACHE / f"{c}.json"
            old = json.loads(f.read_text()) if f.exists() else []
            miss = hours if not old else int((now - old[-1][0]) // H) + 1
            if miss > 1:
                new = [[x["t"], float(x["c"]), float(x["v"])] for x in await candles(net, c, "1h", min(hours, miss + 1))]
                seen = {x[0] for x in new}
                old = ([x for x in old if x[0] not in seen] + new)[-hours:]
                f.write_text(json.dumps(old))
            return old
        res = await every(one, cand)
    ok = [(c, r) for c, r in zip(cand, res) if r]
    closed([r[-1][0] for _, r in ok], "1h", now)
    t1 = max(r[-1][0] for _, r in ok)
    ts = np.arange(t1 - (hours - 1) * H, t1 + H, H)
    C, V = np.full((hours, len(ok)), np.nan), np.zeros((hours, len(ok)))
    for j, (_, r) in enumerate(ok):
        a = np.array(r)
        i = ((a[:, 0] - ts[0]) // H).astype(int)
        k = (i >= 0) & (i < hours)
        C[i[k], j], V[i[k], j] = a[k, 1], a[k, 2] * a[k, 1]
    for i in range(1, hours):
        C[i] = np.where(np.isfinite(C[i]), C[i], C[i - 1])
    return [c for c, _ in ok], ts, C, V


def weights(ts: np.ndarray, C: np.ndarray, V: np.ndarray, *, top: int = RULE["top"], hold: int = RULE["hold"], q: float = RULE["q"]) -> tuple[np.ndarray, dict]:
    """Media delle ultime `hold` decisioni giornaliere. Ogni decisione usa solo barre chiuse prima delle 00:00 UTC."""
    ends = [i for i in range(len(ts)) if (ts[i] // H + 1) % 24 == 0][-hold:]
    lr = np.diff(np.log(C), axis=0, prepend=np.nan)
    W, last = np.zeros(C.shape[1]), {}
    for e in ends:
        adv = V[max(0, e - 719):e + 1].sum(0) / 30
        age = np.isfinite(C[:e + 1]).sum(0)
        ok = (age >= 24 * 45) & (V[e - 23:e + 1] > 0).any(0)
        rk = np.argsort(np.argsort(-np.where(ok, adv, -1)))
        mask = ok & (rk < top)

        def vol(L, e=e):
            return np.nanstd(lr[e - L + 1:e + 1], axis=0)
        s = np.mean([rank01(((C[e] / C[e - L] - 1) / vol(max(L, 168)))[None], mask[None])[0] for L in RULE["L"]], axis=0)
        s = np.where(mask, s, np.nan)
        n = int(np.isfinite(s).sum())
        k = max(2, round(n * q))
        o = np.argsort(np.where(np.isfinite(s), s, np.inf))[:n]
        iv = 1 / np.maximum(vol(336), 1e-4)
        w = np.zeros_like(W)
        lo, hi = o[:k], o[-k:]
        w[hi] = 0.5 * iv[hi] / iv[hi].sum()
        w[lo] = -0.5 * iv[lo] / iv[lo].sum()
        W += w / len(ends)
        last = {"score": s, "mask": mask, "adv": adv}
    return W, last


async def main() -> dict:
    coins, ts, C, V = await load()
    W, x = weights(ts, C, V)
    out = {"ts": time.time(), "asof": int(ts[-1] + H), "decision": int([t for t in ts if (t // H + 1) % 24 == 0][-1] + H),
           "weights": {f"{c}-USD-PERP.HYPERLIQUID": round(float(w), 5) for c, w in zip(coins, W) if abs(w) > 1e-4},
           "universe": [c for c, m in zip(coins, x["mask"]) if m],
           "score": {c: round(float(s), 3) for c, s in zip(coins, x["score"]) if np.isfinite(s)}}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(out))
    tmp.replace(OUT)
    return out


if __name__ == "__main__":
    r = asyncio.run(main())
    w = sorted(r["weights"].items(), key=lambda x: -x[1])
    print(f"universo {len(r['universe'])}: {' '.join(r['universe'])}")
    print("LONG ", " ".join(f"{k.split('-')[0]} {v:+.3f}" for k, v in w if v > 0))
    print("SHORT", " ".join(f"{k.split('-')[0]} {v:+.3f}" for k, v in w if v < 0))
    print(f"lordo {sum(abs(v) for _, v in w):.2f}, netto {sum(v for _, v in w):+.3f}")
