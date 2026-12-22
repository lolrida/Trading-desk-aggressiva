"""Quanto si perde stando sul book? Rigioca i trade veri degli ultimi giorni contro quote messe attorno al mid.

    python -m desk.research.poly_lp --n 160 --days 7

Il premio di liquidità è lordo: chi quota viene eseguito soprattutto quando ha torto. Qui si misura solo quella perdita.
Ipotesi prudenti: le quote si aggiornano una volta al minuto col mid del minuto PRIMA, un trade allo stesso prezzo ci
prende solo per metà, l'inventario finale vale il mid finale.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path

import numpy as np

from ..data.net import Net
from ..data.poly import DATA, HDR, history

ROOT = Path(__file__).resolve().parents[2]


async def trades(net: Net, cond: str, since: float, cap: int = 6000) -> list[tuple[float, float, float, int]]:
    """(ts, prezzo del SÌ, quantità, direzione del taker sul SÌ), in ordine di tempo."""
    out, cur = [], ""
    while len(out) < cap:
        r = await net.json(f"{DATA}/trades?condition_id={cond}&limit=500{cur}", headers=HDR)
        d = r.get("data") or []
        for x in d:
            s = 1 if x["side"] == "BUY" else -1
            yes = x["outcome_index"] == 0
            out.append((x["timestamp"], x["price"] if yes else 1 - x["price"], x["size"], s if yes else -s))
        nxt = (r.get("pagination") or {}).get("next_cursor") or r.get("next_cursor")
        if not d or not nxt or d[-1]["timestamp"] < since:
            break
        cur = f"&cursor={nxt}"
    return sorted(x for x in out if x[0] >= since)


def simulate(tm: np.ndarray, mid: np.ndarray, tr: list, d: float, q: float, tick: float, max_inv: float = 2.0, lag: float = 60.0,
             allow: np.ndarray | None = None) -> dict:
    """Quota a mid-d e mid+d con quantità q. Ritorna P&L contro il mid, giorni coperti, volume eseguito."""
    inv = cash = vol = 0.0
    n = 0
    left = {1: q, -1: q}
    last = -1
    lo = hi = 0.0
    for t, p, s, side in tr:
        i = int(np.searchsorted(tm, t - lag, side="right")) - 1
        if i < 0 or (allow is not None and not allow[i]):
            continue
        if i != last:                                    # quote nuove a ogni minuto
            last = i
            left = {1: q, -1: q}
            lo = np.floor((mid[i] - d) / tick + 1e-9) * tick
            hi = np.ceil((mid[i] + d) / tick - 1e-9) * tick
        if side < 0 and p <= lo + 1e-9 and inv < max_inv * q and lo > 0:
            f = min(left[1], s * (1.0 if p < lo - 1e-9 else 0.5))
            inv += f
            cash -= f * lo
            left[1] -= f
        elif side > 0 and p >= hi - 1e-9 and inv > -max_inv * q and hi < 1:
            f = min(left[-1], s * (1.0 if p > hi + 1e-9 else 0.5))
            inv -= f
            cash += f * hi
            left[-1] -= f
        else:
            continue
        vol += f
        n += f > 0
    days = (tm[-1] - tm[0]) / 86400
    return {"pnl": float(cash + inv * mid[-1]), "days": float(days), "n": n, "vol": float(vol), "inv": float(inv)}


async def main(n: int, days: float) -> None:
    t0 = time.time()
    r = json.loads((ROOT / "var/signals/poly_rewards.json").read_text())["markets"]
    r = [x for x in r if x["reward"] >= 1][:n]
    since = time.time() - days * 86400
    async with Net(24) as net:
        async def one(x):
            tr = await trades(net, x["cond"], since)
            h = await history(net, x["up"], int(since), int(time.time()) - 60, 300 if days > 2 else 60)
            return tr, h
        res = await asyncio.gather(*(one(x) for x in r), return_exceptions=True)
    out = []
    for x, z in zip(r, res):
        if isinstance(z, Exception) or len(z[1]) < 30:
            continue
        tm, mid = np.array([a for a, _ in z[1]], float), np.array([b for _, b in z[1]], float)
        o = {k: x[k] for k in ("slug", "event", "reward", "rate", "cap", "q", "d", "mid", "vol24", "share", "tags", "game", "end")}
        for k, d in (("a", x["d"]), ("b", max(x["d"], 0.015)), ("c", max(x["d"], 0.025))):
            o[k] = simulate(tm, mid, z[0], d, x["q"], x["tick"], lag=60)
        o["trades"] = len(z[0])
        o["sig"] = float(np.std(np.diff(mid))) if len(mid) > 5 else 0
        out.append(o)
    (ROOT / "var/research/poly_lp.json").write_text(json.dumps(out))
    print(f"{len(out)}/{len(r)} mercati, {time.time() - t0:.0f}s")

    def line(xs, lab):
        if not xs:
            return
        s = f"{lab:28s} {len(xs):3d} mercati, premio stimato ${sum(x['reward'] for x in xs):6.0f}/g su ${sum(x['cap'] for x in xs):6,.0f}"
        for k in "abc":
            p = np.array([x[k]["pnl"] / max(x[k]["days"], 0.2) for x in xs])
            s += f" | {'d' if k == 'a' else '1,5c' if k == 'b' else '2,5c'}: {p.sum():+7.1f}/g (t {p.mean() / (p.std() + 1e-9) * len(p) ** .5:+.1f}, mediana {np.median(p):+.2f})"
        print(s)
    line(out, "tutti")
    now = time.time()
    line([x for x in out if x["game"]], "partite")
    line([x for x in out if "weather" in x["tags"]], "meteo")
    line([x for x in out if not x["game"] and "weather" not in x["tags"]], "altri")
    line([x for x in out if not x["game"] and "weather" not in x["tags"] and x["end"] - now > 5 * 86400], "altri, oltre 5 giorni")
    line([x for x in out if x["vol24"] < 500], "volume 24h sotto 500")
    line([x for x in out if 500 <= x["vol24"] < 5000], "volume 24h 500-5000")
    line([x for x in out if x["vol24"] >= 5000], "volume 24h oltre 5000")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=160)
    ap.add_argument("--days", type=float, default=7)
    a = ap.parse_args()
    asyncio.run(main(a.n, a.days))
