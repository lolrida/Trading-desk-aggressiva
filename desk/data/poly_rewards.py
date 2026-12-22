"""Premi di liquidità di Polymarket: quali mercati pagano di più chi quota, a parità di capitale.

    python -m desk.data.poly_rewards        # scrive var/signals/poly_rewards.json

Regola ufficiale (docs.polymarket.com/programs/liquidity-rewards): ogni minuto un ordine a distanza s dal mid vale
((v - s) / v)^2 * quantità, con v = spread massimo ammesso; il premio del giorno si divide in proporzione ai punti.
La quota stimata usa i punti di tutto il book visibile: chi è già lì viene contato per intero.
Riscontro: su 438 mercati la "market_competitiveness" pubblicata da Polymarket e questi punti hanno correlazione 0,94.
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import polars as pl

from ..poly.paper import crowd, cutoff_mid, points
from .net import Net
from .poly import parse_market
from .poly_arb import active_events, books

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "var/signals/poly_rewards.json"
TAPE = ROOT / "var/rewards"


def share(others: float, mine: float) -> float:
    return mine / (mine + others) if mine > 0 else 0.0


async def scan(net: Net, min_liq: float = 1000) -> list[dict]:
    ev = await active_events(net, min_liq)
    ms = []
    for e in ev:
        for m in e.get("markets", []):
            if m.get("closed") or not m.get("enableOrderBook", True):
                continue
            rate = sum(float(x.get("rewardsDailyRate") or 0) for x in (m.get("clobRewards") or []))
            p = parse_market(m)
            if rate >= 3 and p and p.end > time.time():
                ms.append((rate, p, m, e))
    bk = await books(net, [x[1].up for x in ms])
    out = []
    for rate, p, m, e in ms:
        b, v, mn = bk.get(p.up), float(m.get("rewardsMaxSpread") or 0) / 100, float(m.get("rewardsMinSize") or 0)
        if b is None or v <= 0 or not b.bids or not b.asks:
            continue
        mid = cutoff_mid(b, mn)
        if not 0.03 < mid < 0.97:
            continue
        oth = crowd(b, v, mn, mid)
        sp = min(b.asks) - max(b.bids)
        d = max(p.tick, sp / 2)                     # ci si mette al livello dei migliori, mai più stretti di un tick
        q = max(mn, 50.0)
        s = share(oth, points(v, d) * q)
        cap = q * (1 - 2 * d)                       # SÌ al bid più NO al suo bid: capitale fermo
        out.append({"slug": p.slug, "event": e["slug"], "cond": p.cond, "up": p.up, "dn": p.dn, "rate": rate, "min": mn, "v": v, "tick": p.tick,
                    "mid": round(mid, 4), "raw": round((max(b.bids) + min(b.asks)) / 2, 4), "spread": round(sp, 4), "d": round(d, 4), "q": q, "share": round(s, 4), "reward": round(rate * s, 3), "cap": round(cap, 1),
                    "yield": rate * s / cap, "vol24": float(m.get("volume24hr") or 0), "vol1w": float(m.get("volume1wk") or 0), "end": p.end, "fee": p.rate,
                    "chg1d": float(m.get("oneDayPriceChange") or 0), "chg1w": float(m.get("oneWeekPriceChange") or 0), "game": bool(m.get("gameStartTime")),
                    "start": m.get("gameStartTime"), "neg": bool(m.get("negRisk")), "others": round(oth, 1), "min_order": p.min_size,
                    "tags": [t.get("slug") for t in e.get("tags", [])][:8]})
    return sorted(out, key=lambda x: -x["yield"])


def tape(r: list[dict]) -> None:
    """Conserva ogni scansione: serve a sapere quanto è stabile la concorrenza durante la giornata."""
    TAPE.mkdir(parents=True, exist_ok=True)
    t = time.time()
    pl.DataFrame([{"ts": t, **{k: x[k] for k in ("cond", "slug", "rate", "mid", "spread", "others", "v", "min", "vol24")}} for x in r]).write_parquet(TAPE / f"{int(t)}.parquet")


async def main() -> None:
    t0 = time.time()
    async with Net(12) as net:
        r = await scan(net)
    tape(r)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps({"ts": time.time(), "markets": r}))
    tmp.replace(OUT)
    top = r[:100]
    print(f"{len(r)} mercati con premi in {time.time() - t0:.0f}s; i 100 migliori: ${sum(x['reward'] for x in top):,.0f} al giorno su ${sum(x['cap'] for x in top):,.0f} di capitale, prima delle perdite di esecuzione")


if __name__ == "__main__":
    asyncio.run(main())
