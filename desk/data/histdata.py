"""Barre a 1 minuto da histdata.com: FX, indici, metalli, petrolio (solo bid, orario EST fisso UTC-5).

    python -m desk.data.histdata --pairs EURUSD USDJPY GBPUSD SPXUSD NSXUSD WTIUSD XAUUSD --start 2018
"""
from __future__ import annotations

import argparse
import asyncio
import io
import re
import zipfile
from datetime import date
from pathlib import Path

import polars as pl

from .net import Net

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data/histdata"
PAGE = "https://www.histdata.com/download-free-forex-historical-data/?/ascii/1-minute-bar-quotes"


async def grab(net: Net, pair: str, y: int, m: int | None) -> pl.DataFrame | None:
    f = OUT / "cache" / f"{pair}_{y}{'' if m is None else f'{m:02d}'}.parquet"
    if f.exists():
        return pl.read_parquet(f)
    url = f"{PAGE}/{pair.lower()}/{y}" + (f"/{m}" if m else "")
    html = (await net.raw(url, ok404=True) or b"").decode(errors="replace")
    tk = re.search(r'id="tk"\s+value="([^"]+)"', html)
    if not tk:
        return None
    form = {"tk": tk.group(1), "date": str(y), "datemonth": f"{y}{m:02d}" if m else str(y), "platform": "ASCII",
            "timeframe": "M1", "fxpair": pair}
    b = await net.raw("https://www.histdata.com/get.php", method="POST", data=form, headers={"Referer": url})
    if not b or b[:2] != b"PK":
        return None
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        raw = z.read(next(n for n in z.namelist() if n.lower().endswith(".csv")))
    df = pl.read_csv(io.BytesIO(raw), separator=";", has_header=False,
                     new_columns=["t", "open", "high", "low", "close", "v"]).select(
        # EST senza ora legale -> UTC
        (pl.col("t").str.to_datetime("%Y%m%d %H%M%S").dt.epoch("ms") + 5 * 3_600_000).alias("ts"),
        *(pl.col(c).cast(pl.Float64) for c in ("open", "high", "low", "close")))
    f.parent.mkdir(parents=True, exist_ok=True)
    df.write_parquet(f)
    return df


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", nargs="+", required=True)
    ap.add_argument("--start", type=int, default=2018)
    a = ap.parse_args()
    t = date.today()
    OUT.mkdir(parents=True, exist_ok=True)
    async with Net(5, timeout=60) as net:
        for p in a.pairs:
            jobs = [(y, None) for y in range(a.start, t.year)] + [(t.year, m) for m in range(1, t.month + 1)]
            res = await asyncio.gather(*(grab(net, p, y, m) for y, m in jobs), return_exceptions=True)
            ok = [r for r in res if isinstance(r, pl.DataFrame)]
            miss = [j for j, r in zip(jobs, res) if not isinstance(r, pl.DataFrame)]
            if not ok:
                print(p, "nessun dato:", next((repr(r) for r in res if isinstance(r, Exception)), "pagina senza token"))
                continue
            df = pl.concat(ok).unique("ts").sort("ts")
            df.write_parquet(OUT / f"{p}_1m.parquet")
            print(f"{p}: {len(df):,} minuti, mancanti {miss}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
