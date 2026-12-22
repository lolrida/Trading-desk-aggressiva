"""Registra i mercati up/down di Polymarket accanto allo spot, per una ricerca senza look-ahead.

    python -m desk.data.updown_tape --minutes 600

Ogni 500 ms una riga per mercato attivo: book dei due token e prezzo di tre exchange, con l'ora di ARRIVO.
Il dato è quello che una strategia avrebbe davvero visto da questa macchina, latenza compresa.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path

import polars as pl

from .net import Net
from .poly import SECS, Market, PolyFeed, updown
from .spot import SpotFeed

ROOT = Path(__file__).resolve().parents[2]
SERIES = [(a, tf) for a in ("btc", "eth", "sol", "xrp", "doge", "hype") for tf in ("5m", "15m", "1h")]


async def main(minutes: float, out: Path, step: float) -> None:
    out.mkdir(parents=True, exist_ok=True)
    stop, act = asyncio.Event(), {}
    side: dict[str, tuple[str, int]] = {}
    trades: list = []
    rows: list = []

    def on_trade(tok, px, sz, sd, ts):
        s = side.get(tok)
        if s:
            trades.append((ts, s[0], s[1], px, sz, sd))
    feed, spot = PolyFeed(on_trade), SpotFeed(tuple(dict.fromkeys(a for a, _ in SERIES)))
    meta = out / "markets.jsonl"
    seen: set[str] = set()
    missing: dict[str, float] = {}

    async def discover(net: Net) -> None:
        while not stop.is_set():
            now = time.time()
            want = []
            for a, tf in SERIES:
                n = SECS[tf]
                for k in (0, 1):
                    st = int(now // n + k) * n
                    slug = f"{a}-updown-{tf}-{st}"
                    if slug not in seen and missing.get(slug, 0) < now and (k == 0 or st - now < 90):
                        want.append((a, tf, st, slug))
            for (a, tf, st, slug), m in zip(want, await asyncio.gather(*(updown(net, a, tf, st) for a, tf, st, _ in want), return_exceptions=True)):
                if not isinstance(m, Market):
                    missing[slug] = now + 60
                    continue
                seen.add(slug)
                m.extra = {"asset": a, "tf": tf, "t0": st, "t1": st + SECS[tf]}
                act[slug] = m
                side[m.up], side[m.dn] = (slug, 1), (slug, -1)
                await feed.subscribe([m.up, m.dn])
                with meta.open("a") as f:
                    f.write(json.dumps({"slug": slug, "asset": a, "tf": tf, "t0": st, "t1": st + SECS[tf], "up": m.up, "dn": m.dn,
                                        "rate": m.rate, "tick": m.tick, "cond": m.cond}) + "\n")
            for slug in [s for s, m in act.items() if now > m.extra["t1"] + 5]:
                m = act.pop(slug)
                side.pop(m.up, None)
                side.pop(m.dn, None)
                await feed.unsubscribe([m.up, m.dn])
            await asyncio.sleep(5)

    def flush() -> None:
        tag = int(time.time())
        if rows:
            pl.DataFrame(rows, orient="row", schema=["ts", "slug", "ub", "ubs", "ua", "uas", "db", "dbs", "da", "das", "bts", "cb", "bg", "kr"]).write_parquet(out / f"snap_{tag}.parquet")
            rows.clear()
        if trades:
            pl.DataFrame(trades, orient="row", schema=["ts", "slug", "side", "px", "sz", "aggr"]).write_parquet(out / f"trades_{tag}.parquet")
            trades.clear()

    async def sample() -> None:
        t0, last = time.time(), time.time()
        nxt = t0
        while time.time() - t0 < minutes * 60:
            nxt += step
            await asyncio.sleep(max(0.0, nxt - time.time()))
            now = time.time()
            for slug, m in act.items():
                a, b = feed.books.get(m.up), feed.books.get(m.dn)
                if a is None or b is None or not (m.extra["t0"] - 60 <= now <= m.extra["t1"]):
                    continue
                c = m.extra["asset"]
                rows.append((now, slug, *a.top(), *b.top(), max(a.ts, b.ts), spot.src("coinbase", c, 15), spot.src("bitget", c, 15), spot.src("kraken", c, 15)))
            if now - last > 300:
                flush()
                last = now
                print(f"{now - t0:.0f}s mercati attivi {len(act)}, riconnessioni {feed.reconnects}/{spot.reconnects}", flush=True)
        stop.set()
        flush()
    async with Net(8) as net:
        tasks = [asyncio.create_task(c) for c in (feed.run(stop), spot.run(stop), discover(net))]
        await sample()
        await asyncio.wait(tasks, timeout=35)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=600)
    ap.add_argument("--step", type=float, default=0.5)
    ap.add_argument("--out", type=Path, default=ROOT / "var/updown")
    a = ap.parse_args()
    asyncio.run(main(a.minutes, a.out, a.step))
