"""Scanner di arbitraggi strutturali su Polymarket: eventi con esiti esclusivi (neg-risk) e coppie YES/NO.

    python -m desk.data.poly_arb

Tre controlli, tutti sul book vero e con le fee vere:
  tutti i SÌ      comprare un SÌ per ogni esito: uno e uno solo paga 1 (solo se l'elenco degli esiti è completo)
  tutti i NO      comprare un NO per ogni esito: ne pagano N-1
  SÌ + NO         comprare entrambi i lati dello stesso mercato sotto 1
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import orjson

from .net import Net
from .poly import CLOB, GAMMA, HDR, Book, fee, parse_market

ROOT = Path(__file__).resolve().parents[2]


async def active_events(net: Net, min_liq: float = 2000) -> list[dict]:
    out, cur = [], ""
    while True:
        r = await net.json(f"{GAMMA}/events/keyset?limit=100&closed=false&active=true&order=liquidity&ascending=false&liquidity_min={min_liq:.0f}{cur}", headers=HDR)
        ev = r.get("events") or r.get("data") or []
        out += ev
        nxt = r.get("next_cursor") or (r.get("pagination") or {}).get("next_cursor")
        if not ev or not nxt:
            return out
        cur = f"&after_cursor={nxt}"


async def books(net: Net, tokens: list[str]) -> dict[str, Book]:
    out = {}

    async def chunk(ts):
        r = orjson.loads(await net.raw(f"{CLOB}/books", method="POST", data=orjson.dumps([{"token_id": t} for t in ts]), headers={**HDR, "Content-Type": "application/json"}))
        for b in r:
            k = Book()
            k.snapshot(b)
            out[b["asset_id"]] = k
    await asyncio.gather(*(chunk(tokens[i:i + 200]) for i in range(0, len(tokens), 200)), return_exceptions=True)
    return out


def walk(legs: list[tuple[Book, float]], payoff: float, max_qty: float = 5000) -> tuple[float, float]:
    """Compra la stessa quantità di ogni gamba finché il costo marginale resta sotto l'incasso. -> (quantità, profitto)."""
    lad = [sorted(b.asks.items()) for b, _ in legs]
    if not all(lad):
        return 0.0, 0.0
    i, left = [0] * len(legs), [x[0][1] for x in lad]
    q = pnl = 0.0
    while q < max_qty:
        c = sum(lad[k][i[k]][0] + fee(lad[k][i[k]][0], legs[k][1]) for k in range(len(legs)))
        if c >= payoff - 1e-6:
            break
        d = min(*left, max_qty - q) if len(left) > 1 else min(left[0], max_qty - q)
        q += d
        pnl += d * (payoff - c)
        for k in range(len(legs)):
            left[k] -= d
            if left[k] <= 1e-9:
                i[k] += 1
                if i[k] >= len(lad[k]):
                    return q, pnl
                left[k] = lad[k][i[k]][1]
    return q, pnl


async def scan(net: Net, min_liq: float = 2000) -> dict:
    t0 = time.time()
    ev = await active_events(net, min_liq)
    pre = []
    for e in ev:
        raw = [m for m in e.get("markets", []) if not m.get("closed") and m.get("enableOrderBook", True)]
        ms = [(m, parse_market(m)) for m in raw]
        if any(p is None for _, p in ms) or not ms:
            ms = [(m, p) for m, p in ms if p]
            complete = False
        else:
            complete = True
        ask = [float(m.get("bestAsk") or 1) for m, _ in ms]
        bid = [float(m.get("bestBid") or 0) for m, _ in ms]
        nr = bool(e.get("negRisk")) and len(ms) >= 2
        # esiti aggiungibili in corsa ("altro"): comprare tutti i SÌ non copre tutto
        full = complete and nr and not e.get("negRiskAugmented") and all(m.get("active") for m, _ in ms) and len(raw) == len(e.get("markets", []))
        if nr:
            if full and sum(ask) < 1.01:
                pre.append(("tutti i SÌ", e, ms, 1.0))
            if sum(1 - b for b in bid) < len(ms) - 1 + 0.01:
                pre.append(("tutti i NO", e, ms, len(ms) - 1.0))
        for m, p in ms:
            if float(m.get("bestAsk") or 1) + 1 - float(m.get("bestBid") or 0) < 1.0:
                pre.append(("SÌ + NO", e, [(m, p)], 1.0))
    tok = sorted({t for _, _, ms, _ in pre for _, p in ms for t in (p.up, p.dn)})
    bk = await books(net, tok)
    out = []
    for kind, e, ms, pay in pre:
        if kind == "SÌ + NO":
            legs = [(bk.get(ms[0][1].up), ms[0][1].rate), (bk.get(ms[0][1].dn), ms[0][1].rate)]
        else:
            legs = [(bk.get(p.up if kind == "tutti i SÌ" else p.dn), p.rate) for _, p in ms]
        if any(b is None for b, _ in legs):
            continue
        q, pnl = walk(legs, pay)
        end = max(p.end for _, p in ms)
        if pnl > 0:
            cost = q * pay - pnl
            days = max((end - time.time()) / 86400, 0.02)
            out.append({"kind": kind, "event": e["slug"], "legs": len(legs), "qty": round(q, 1), "pnl": round(pnl, 2), "cost": round(cost, 2),
                        "ret": pnl / cost if cost else 0, "days": round(days, 2), "ann": pnl / cost * 365 / days if cost else 0,
                        "tokens": [(p.up if kind != "tutti i NO" else p.dn) for _, p in ms] if kind != "SÌ + NO" else [ms[0][1].up, ms[0][1].dn]})
    return {"ts": time.time(), "events": len(ev), "candidates": len(pre), "books": len(bk), "secs": round(time.time() - t0, 1), "found": sorted(out, key=lambda x: -x["pnl"])}


async def main() -> None:
    async with Net(12) as net:
        r = await scan(net)
    f = ROOT / "var/signals/poly_arb.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(r))
    print(f"{r['events']} eventi, {r['candidates']} candidati, {r['books']} book, {r['secs']}s, arbitraggi veri {len(r['found'])}")
    for x in r["found"][:15]:
        print(f"  {x['kind']:10s} {x['event'][:60]:60s} gambe {x['legs']:3d} qta {x['qty']:7.0f} profitto ${x['pnl']:7.2f} su ${x['cost']:9.0f} ({x['ret']:.2%}, {x['days']:.1f} giorni, {x['ann']:.0%} annuo)")


if __name__ == "__main__":
    asyncio.run(main())
