"""Rimbalzo dopo i crolli, dal vivo: ogni 5 minuti gli stessi conti di desk.research.crash sulle candele di Hyperliquid.

    python -m desk.signals.crash          # scrive var/signals/rimbalzo.json
"""
from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import polars as pl

from ..data.hyperliquid import candles
from ..data.net import Net
from ..research.crash import TOP, VAR
from ..research.sweep5m import Coin

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "var/signals/rimbalzo.json"
CACHE = ROOT / "data/hl/crash_cache.json"
BAR, KEEP = 300_000, 2880                      # dieci giorni: l'RSI dimentica l'inizio dopo circa due


def universe(now_ms: int, folder: Path = ROOT / "data/hl/mom_cache", memo: Path = ROOT / "data/hl/crash_universe.json") -> list[str]:
    """Le 13 monete più scambiate nei 30 giorni prima dell'inizio del mese, fisse per tutto il mese: la stessa scelta del backtest."""
    m0 = int(datetime.fromtimestamp(now_ms / 1000, UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)
    if memo.exists() and (x := json.loads(memo.read_text()))["month"] == m0:
        return x["coins"]
    v = {}
    for f in folder.glob("*.json"):                                      # candele orarie già scaricate dal momentum: [ts, close, volume]
        b = [x for x in json.loads(f.read_text()) if m0 - 30 * 86_400_000 <= x[0] < m0]
        if len(b) >= 28 * 24:
            v[f.stem] = sum(x[1] * x[2] for x in b)
    r = sorted(v, key=lambda c: -v[c])[:TOP]
    if len(r) < TOP:
        raise SystemExit(f"volumi del mese scorso solo per {len(r)} monete: aspetto il calcolo del momentum")
    memo.write_text(json.dumps({"month": m0, "coins": r}))
    return r


def weight(b: list[list]) -> tuple[float, float]:
    """(peso fra 0 e 1, RSI a 56 candele) alla chiusura dell'ultima candela. b: [ts, open, high, low, close, volume]."""
    a = np.array(b, float)
    x = Coin(pl.DataFrame({"ts": a[:, 0].astype(np.int64), **dict(zip(("open", "high", "low", "close", "quote_volume"), a[:, 1:].T))}), None)
    w = float(np.mean([max(0.0, x.pos(g)[-1]) for g in VAR]))
    lr = np.diff(np.log(a[:, 4]), prepend=np.log(a[0, 4]))
    u = d = 0.0
    for r in lr:
        u, d = u + (max(r, 0) - u) / 56, d + (max(-r, 0) - d) / 56
    return w, 100 * u / max(u + d, 1e-12)


async def bars(now_ms: int, coins: list[str]) -> dict[str, list]:
    old = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    async with Net(4) as net:
        async def one(c):
            o = old.get(c, [])
            miss = KEEP if not o else int((now_ms - o[-1][0]) // BAR)
            if miss <= 1 and o:
                return c, o
            n = [[x["t"], *(float(x[k]) for k in "ohlc"), float(x["v"]) * float(x["c"])] for x in await candles(net, c, "5m", min(KEEP, miss + 2))]
            t0 = n[0][0] if n else 1 << 62
            return c, ([x for x in o if x[0] < t0] + n)[-KEEP:]
        r = await asyncio.gather(*(one(c) for c in coins), return_exceptions=True)
    return {x[0]: x[1] for x in r if not isinstance(x, BaseException)}


def main() -> None:
    t0 = time.time()
    last = int(t0 * 1000) // BAR * BAR - BAR                             # inizio dell'ultima candela chiusa
    U = universe(int(t0 * 1000))
    for _ in range(4):                                                   # l'exchange pubblica la candela un attimo dopo la chiusura
        B = asyncio.run(bars(int(time.time() * 1000), U))
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(B))
        late = [c for c, b in B.items() if b[-1][0] < last]
        if len(B) - len(late) >= 0.8 * len(U):
            break
        time.sleep(3)
    good = {c: b for c, b in B.items() if b[-1][0] >= last - BAR and len(b) > 1000 and (b[-1][0] - b[0][0]) / BAR < len(b) * 1.02}
    if len(good) < 0.6 * len(U):
        raise SystemExit(f"candele fresche solo per {len(good)} monete su {len(U)}: tengo i pesi di prima")
    R = {c: weight(b) for c, b in good.items()}
    old = json.loads(OUT.read_text())["weights"] if OUT.exists() else {}
    w = {f"{c}-USD-PERP.HYPERLIQUID": round(R[c][0] / len(U), 5) for c in R if R[c][0] > 0}
    w |= {k: v for k, v in old.items() if k.split("-USD-PERP")[0] not in R}      # moneta senza dati freschi: resta com'era
    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps({"ts": time.time(), "decision": last + BAR, "weights": w, "watch": [f"{c}-USD-PERP.HYPERLIQUID" for c in U], "rsi": {c: round(v[1], 1) for c, v in R.items()}}))
    tmp.replace(OUT)
    lo = sorted(R.items(), key=lambda x: x[1][1])[:3]
    print(f"rimbalzo: {len(w)} posizioni {w or ''}; RSI più bassi {', '.join(f'{c} {v[1]:.0f}' for c, v in lo)} (si compra sotto 25) in {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
