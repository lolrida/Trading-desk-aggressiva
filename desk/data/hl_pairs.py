"""Storico orario di funding e prezzo per ogni sottostante quotato su più dex di Hyperliquid.

    python -m desk.data.hl_pairs
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import polars as pl

from .hyperliquid import candles, funding, info, markets
from .net import Net

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data/hl"
# nomi diversi per lo stesso sottostante
ALIAS = {"PAXG": "GOLD", "SPX500": "SP500", "US500": "SP500", "USA500": "SP500", "NDX": "XYZ100", "NAS100": "XYZ100", "USA100": "XYZ100", "USTECH": "XYZ100",
         "WTI": "CL", "OIL": "CL", "USOIL": "CL", "BRENT": "BRENTOIL", "SILVER": "SILVER", "EURUSD": "EUR", "USDJPY": "JPY"}


def base(coin: str) -> str:
    n = coin.split(":")[-1]
    return ALIAS.get(n, n)


async def main(days: int = 90) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    async with Net(6) as net:
        dex = [d["name"] for d in await info(net, type="perpDexs") if d]
        mk = await markets(net, ("", *dex))
        by: dict[str, list[str]] = {}
        for c, m in mk.items():
            if float(m["dayNtlVlm"]) > 50_000:
                by.setdefault(base(c), []).append(c)
        multi = {k: v for k, v in by.items() if len(v) > 1}
        coins = sorted({c for v in multi.values() for c in v})
        print(f"dex {len(dex)}: {dex}; sottostanti su più dex {len(multi)}, strumenti {len(coins)}", flush=True)
        t0 = int((time.time() - days * 86400) * 1000)
        cache = OUT / "cache"
        cache.mkdir(exist_ok=True)

        async def one(c: str) -> str | None:
            f = cache / f"{c.replace(':', '_')}_{days}"
            if f.with_suffix(".k.parquet").exists() and time.time() - f.with_suffix(".k.parquet").stat().st_mtime < 86400:
                return None
            try:
                fr, cd = await funding(net, c, t0), await candles(net, c, "1h", days * 24)
            except Exception as e:
                return f"{c}: {getattr(e, 'message', e)!r}"[:120]
            pl.DataFrame([{"coin": c, "ts": t // 3_600_000 * 3_600_000, "rate": r, "prem": q} for t, r, q in fr], infer_schema_length=None).write_parquet(f.with_suffix(".f.parquet"))
            pl.DataFrame([{"coin": c, "ts": x["t"], **{k: float(x[k]) for k in "ohlcv"}} for x in cd], infer_schema_length=None).write_parquet(f.with_suffix(".k.parquet"))
            return None
        bad = [e for e in await asyncio.gather(*(one(c) for c in coins)) if e]
    pl.concat([pl.read_parquet(x) for x in cache.glob(f"*_{days}.f.parquet")], how="diagonal_relaxed").write_parquet(OUT / "pairs_funding.parquet")
    pl.concat([pl.read_parquet(x) for x in cache.glob(f"*_{days}.k.parquet")], how="diagonal_relaxed").write_parquet(OUT / "pairs_1h.parquet")

    def imp(m):
        i, mid = m.get("impactPxs"), float(m.get("midPx") or 0)
        return (float(i[1]) - float(i[0])) / mid if i and mid else 0.01
    (OUT / "pairs_meta.json").write_text(json.dumps({"groups": multi, "ts": time.time(), "mk": {
        c: {"taker": mk[c]["taker"], "maker": mk[c]["maker"], "impact": imp(mk[c]), "vol": float(mk[c]["dayNtlVlm"]), "oi": float(mk[c]["openInterest"]) * float(mk[c]["markPx"]),
            "maxLev": mk[c].get("maxLeverage"), "only_iso": bool(mk[c].get("onlyIsolated"))} for c in coins}}))
    print(f"FATTO: {len(coins) - len(bad)}/{len(coins)} strumenti, errori {bad}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
