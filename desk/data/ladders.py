"""Scale di prezzo crypto su Polymarket ("BTC sopra K il giorno D"), eventi COMPLETI e mai filtrati per volume.

Filtrare per volume finale sarebbe look-ahead: il volume esplode proprio quando l'esito improbabile si avvera.
Scarica anche l'indice di volatilità implicita Deribit (DVOL) e le barre recenti del sottostante.

    python -m desk.data.ladders --days 150
"""
from __future__ import annotations

import argparse
import asyncio
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import polars as pl

from .binance_vision import BASE, parse_klines
from .net import Net
from .poly import event, history, parse_market

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data/poly"
NAMES = {"btc": "bitcoin", "eth": "ethereum", "sol": "solana", "xrp": "xrp"}


def strike(slug: str, q: str) -> float | None:
    m = re.search(r"\$?([\d,]+(?:\.\d+)?)\s*(k)?", q.split("above")[-1] if "above" in q else q)
    return float(m.group(1).replace(",", "")) * (1000 if m.group(2) else 1) if m else None


async def dvol(net: Net, cur: str, days: int) -> pl.DataFrame:
    end, out = int(time.time() * 1000), []
    lo = end - days * 86_400_000
    while end > lo:
        r = (await net.json(f"https://www.deribit.com/api/v2/public/get_volatility_index_data?currency={cur.upper()}&start_timestamp={max(lo, end - 900 * 3_600_000)}&end_timestamp={end}&resolution=3600"))["result"]["data"]
        if not r:
            break
        out += [(x[0], x[4]) for x in r]
        end = r[0][0] - 1
    return pl.DataFrame(out, orient="row", schema=["ts", "dvol"]).unique("ts").sort("ts").with_columns(pl.lit(cur).alias("asset"))


async def recent_bars(net: Net, sym: str, tf: str = "5m", days: int = 25) -> pl.DataFrame:
    async def one(d):
        b = await net.raw(f"{BASE}/daily/klines/{sym}/{tf}/{sym}-{tf}-{d}.zip", ok404=True)
        return parse_klines(b) if b else None
    t = datetime.now(timezone.utc).date()
    p = [x for x in await asyncio.gather(*(one(t - timedelta(days=k)) for k in range(1, days))) if x is not None]
    return pl.concat(p).sort("ts").with_columns(pl.lit(sym).alias("symbol"))


async def main(days: int, assets: list[str]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    async with Net(24) as net:
        today = datetime.now(timezone.utc).date()
        todo = [(a, today - timedelta(days=k)) for a in assets for k in range(1, days)]

        async def ev(a, d):
            s = f"{NAMES[a]}-above-on-{d.strftime('%B').lower()}-{d.day}"
            return a, d, await event(net, f"{s}-{d.year}") or await event(net, s)
        ms, miss = [], 0
        for r in await asyncio.gather(*(ev(*x) for x in todo), return_exceptions=True):
            if isinstance(r, Exception) or not r[2]:
                miss += 1
                continue
            a, d, e = r
            for m in e["markets"]:
                p, k = parse_market(m), strike(m["slug"], m.get("question", ""))
                if p and p.resolved is not None and k:
                    ms.append((a, k, p))
        print(f"eventi {len(todo) - miss} (mancanti {miss}), mercati {len(ms)}, {time.time() - t0:.0f}s", flush=True)
        hs = await asyncio.gather(*(history(net, p.up, int(p.end - 7 * 86400), int(p.end - 60), 3600) for _, _, p in ms), return_exceptions=True)
        bad = sum(isinstance(h, Exception) for h in hs)
        pl.DataFrame([{"slug": p.slug, "asset": a, "k": k, "end": p.end, "up": p.resolved, "rate": p.rate} for a, k, p in ms]).write_parquet(OUT / "ladder_markets.parquet")
        pl.DataFrame([{"slug": p.slug, "t": int(t), "p": float(x)} for (_, _, p), h in zip(ms, hs) if not isinstance(h, Exception) for t, x in h]).write_parquet(OUT / "ladder_hist.parquet")
        dv = await asyncio.gather(*(dvol(net, c, days + 10) for c in ("btc", "eth")))
        pl.concat(dv).write_parquet(OUT / "dvol.parquet")
        rb = await asyncio.gather(*(recent_bars(net, f"{a.upper()}USDT") for a in assets))
        pl.concat(rb).write_parquet(OUT / "recent_5m.parquet")
    print(f"storici {len(hs) - bad}, errori {bad}, dvol {[len(x) for x in dv]}, barre recenti {[len(x) for x in rb]}, {time.time() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=150)
    ap.add_argument("--assets", nargs="*", default=["btc", "eth", "sol", "xrp"])
    a = ap.parse_args()
    asyncio.run(main(a.days, a.assets))
