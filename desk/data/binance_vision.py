"""Storico pubblico Binance USDT-M (data.binance.vision), delistati inclusi.

    python -m desk.data.binance_vision daily               # 1d per TUTTI i simboli, anche morti
    python -m desk.data.binance_vision hourly --top 50     # 1h per chi è mai stato nella top N per volume
    python -m desk.data.binance_vision bars --tf 5m --symbols BTCUSDT ETHUSDT --start 2023-01
Le API live di Binance possono essere bloccate per area geografica; questo archivio no.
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
OUT = ROOT / "data/binance"
S3 = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
BASE = "https://data.binance.vision/data/futures/um"
COLS = ["ts", "open", "high", "low", "close", "volume", "close_ts", "quote_volume", "trades", "taker_base",
        "taker_quote", "ignore"]


def months(start: str, end: str | None = None) -> list[str]:
    y, m = map(int, start.split("-"))
    t = date.today()
    ey, em = map(int, end.split("-")) if end else ((t.year, t.month - 1) if t.month > 1 else (t.year - 1, 12))
    out = []
    while (y, m) <= (ey, em):
        out.append(f"{y}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


async def list_symbols(net: Net) -> list[str]:
    syms, marker = [], ""
    while True:
        x = (await net.raw(f"{S3}?delimiter=/&prefix=data/futures/um/monthly/klines/&marker={marker}")).decode()
        syms += re.findall(r"<Prefix>data/futures/um/monthly/klines/([^/<]+)/</Prefix>", x)
        nxt = re.search(r"<NextMarker>([^<]+)</NextMarker>", x)
        if "<IsTruncated>true" not in x or not nxt:
            break
        marker = nxt.group(1)
    return sorted({s for s in syms if s.endswith("USDT") and "_" not in s})


async def list_months(net: Net, sym: str, tf: str) -> list[str]:
    x = (await net.raw(f"{S3}?prefix=data/futures/um/monthly/klines/{sym}/{tf}/")).decode()
    return sorted(set(re.findall(rf"{re.escape(sym)}-{tf}-(\d{{4}}-\d{{2}})\.zip</Key>", x)))


def parse_klines(b: bytes) -> pl.DataFrame:
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        raw = z.read(z.namelist()[0])
    head = raw[:9] == b"open_time"
    df = pl.read_csv(io.BytesIO(raw), has_header=head, new_columns=COLS,
                     schema_overrides={c: pl.Float64 for c in COLS[1:6] + COLS[7:8] + COLS[9:11]})
    ts = pl.col("ts").cast(pl.Int64)
    # dal 2025 alcuni archivi hanno timestamp in microsecondi
    return df.select(pl.when(ts > 10**14).then(ts // 1000).otherwise(ts).alias("ts"),
                     "open", "high", "low", "close", "volume", "quote_volume",
                     pl.col("trades").cast(pl.Int64), "taker_quote")


async def fetch_bars(net: Net, sym: str, tf: str, want: list[str]) -> pl.DataFrame | None:
    have = [m for m in await list_months(net, sym, tf) if m in set(want)]

    async def one(m: str):
        b = await net.raw(f"{BASE}/monthly/klines/{sym}/{tf}/{sym}-{tf}-{m}.zip", ok404=True)
        return parse_klines(b) if b else None
    parts = [p for p in await asyncio.gather(*(one(m) for m in have)) if p is not None and len(p)]
    if not parts:
        return None
    return pl.concat(parts).unique("ts").sort("ts").with_columns(pl.lit(sym).alias("symbol"))


async def fetch_funding(net: Net, sym: str, want: list[str]) -> pl.DataFrame | None:
    x = (await net.raw(f"{S3}?prefix=data/futures/um/monthly/fundingRate/{sym}/")).decode()
    have = [m for m in sorted(set(re.findall(rf"{re.escape(sym)}-fundingRate-(\d{{4}}-\d{{2}})\.zip</Key>", x)))
            if m in set(want)]

    async def one(m: str):
        b = await net.raw(f"{BASE}/monthly/fundingRate/{sym}/{sym}-fundingRate-{m}.zip", ok404=True)
        if not b:
            return None
        with zipfile.ZipFile(io.BytesIO(b)) as z:
            d = pl.read_csv(io.BytesIO(z.read(z.namelist()[0])))
        t = pl.col("calc_time").cast(pl.Int64)
        return d.select(pl.when(t > 10**14).then(t // 1000).otherwise(t).alias("ts"),
                        pl.col("last_funding_rate").cast(pl.Float64).alias("funding"))
    parts = [p for p in await asyncio.gather(*(one(m) for m in have)) if p is not None and len(p)]
    return pl.concat(parts).unique("ts").sort("ts").with_columns(pl.lit(sym).alias("symbol")) if parts else None


async def run_many(fn, syms: list[str], conc: int, cache: Path | None = None) -> tuple[list[pl.DataFrame], list[str]]:
    """Scarica per simbolo con cache su disco: se si interrompe, riparte da dove era."""
    bad: list[str] = []
    if cache:
        cache.mkdir(parents=True, exist_ok=True)
    gate = asyncio.Semaphore(max(4, conc // 2))  # simboli in parallelo, per non tenere tutto in memoria

    async def safe(net, s):
        f = cache / f"{s}.parquet" if cache else None
        if f and f.exists():
            return pl.read_parquet(f)
        try:
            async with gate:
                r = await fn(net, s)
            if f and r is not None:
                r.write_parquet(f)
            return r
        except Exception as e:  # un simbolo rotto non deve fermare lo scarico; viene riportato
            bad.append(f"{s}: {e!r}"[:160])
            return None
    async with Net(conc) as net:
        res = await asyncio.gather(*(safe(net, s) for s in syms))
    return [r for r in res if r is not None], bad


def ever_top(daily: pl.DataFrame, top: int, win: int = 30) -> list[str]:
    """Simboli mai entrati nella top N per volume medio a `win` giorni (solo dati passati)."""
    d = daily.sort("symbol", "ts").with_columns(
        pl.col("quote_volume").rolling_mean(win, min_samples=win).over("symbol").alias("adv"))
    d = d.with_columns(pl.col("adv").rank("ordinal", descending=True).over("ts").alias("rk"))
    return d.filter(pl.col("rk") <= top)["symbol"].unique().sort().to_list()


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["daily", "hourly", "funding", "bars"])
    ap.add_argument("--start", default="2022-01")
    ap.add_argument("--top", type=int, default=50)
    ap.add_argument("--tf", default="5m")
    ap.add_argument("--symbols", nargs="*")
    ap.add_argument("--conc", type=int, default=32)
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    want = months(a.start)
    if a.what == "daily":
        async with Net(8) as net:
            syms = await list_symbols(net)
        print(f"simboli USDT-M in archivio (delistati inclusi): {len(syms)}")
        parts, bad = await run_many(lambda n, s: fetch_bars(n, s, "1d", want), syms, a.conc, OUT / "cache/1d")
        df = pl.concat(parts)
        df.write_parquet(OUT / "um_1d.parquet")
        last = df.group_by("symbol").agg(pl.col("ts").max())
        dead = last.filter(pl.col("ts") < df["ts"].max() - 40 * 86_400_000).height
        print(f"1d: {df['symbol'].n_unique()} simboli, {len(df):,} righe, di cui morti/delistati {dead}; errori {len(bad)} {bad[:3]}")
    elif a.what in ("hourly", "funding"):
        syms = ever_top(pl.read_parquet(OUT / "um_1d.parquet"), a.top)
        fn = (lambda n, s: fetch_bars(n, s, "1h", want)) if a.what == "hourly" else (lambda n, s: fetch_funding(n, s, want))
        parts, bad = await run_many(fn, syms, a.conc, OUT / "cache" / a.what)
        df = pl.concat(parts)
        df.write_parquet(OUT / ("um_1h.parquet" if a.what == "hourly" else "um_funding.parquet"))
        print(f"{a.what}: {df['symbol'].n_unique()}/{len(syms)} simboli, {len(df):,} righe; errori {len(bad)} {bad[:3]}")
    else:
        for s in a.symbols:
            parts, bad = await run_many(lambda n, x: fetch_bars(n, x, a.tf, want), [s], a.conc)
            if parts:
                parts[0].write_parquet(OUT / f"{s}_{a.tf}.parquet")
                print(s, a.tf, f"{len(parts[0]):,}", "righe", bad)
            else:
                print(s, "nessun dato", bad)


if __name__ == "__main__":
    asyncio.run(main())
