"""Quando smettere di quotare per i premi? Regole provate su mercati già risolti, con i trade veri e l'esito vero.

    python -m desk.research.poly_lp_rules --fetch 900 --days 30     # scarica una volta sola
    python -m desk.research.poly_lp_rules                           # confronta le regole

Le regole si scelgono sulla metà A dei mercati (divisi per evento) e si confermano sulla metà B.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import pickle
import time
import zlib
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from ..data.net import Net
from ..data.poly import GAMMA, HDR, history, parse_market
from .poly_lp import trades

ROOT = Path(__file__).resolve().parents[2]
F = ROOT / "data/poly/lp_resolved.pkl"
BAD = {"weather", "sports", "crypto-prices", "up-or-down", "esports", "games", "tennis", "soccer", "nba", "nfl", "nhl", "recurring", "5m", "15m", "1h", "daily-temperature"}
Q = 20.0
KEEP = ("slug", "conditionId", "clobTokenIds", "outcomePrices", "closed", "closedTime", "endDate", "startDate", "eventStartTime", "feeSchedule", "feesEnabled",
        "orderPriceMinTickSize", "orderMinSize", "negRisk", "rewardsMinSize", "rewardsMaxSpread")


def when(s: str | None) -> float:
    if not s:
        return 0.0
    s = s.replace(" ", "T").replace("Z", "+00:00")
    if s.endswith("+00"):
        s += ":00"
    t = datetime.fromisoformat(s)
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp()


async def fetch(n: int, days: float) -> None:
    now, iso = time.time(), lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    async with Net(12) as net:
        async def win(a, b):
            out, cur = [], ""
            for _ in range(10):
                x = await net.json(f"{GAMMA}/events/keyset?closed=true&limit=100&end_date_min={iso(a)}&end_date_max={iso(b)}{cur}", headers=HDR)
                ev = x.get("events") or x.get("data") or []
                # gli eventi chiusi in un mese sono 120.000: si tiene solo il necessario, o la memoria non basta
                out += [(e["slug"], {k: m.get(k) for k in KEEP}) for e in ev if not ({t.get("slug") for t in e.get("tags", [])} & BAD) and "up-or-down" not in e["slug"]
                        and "updown" not in e["slug"] for m in e.get("markets", []) if m.get("closed") and float(m.get("rewardsMinSize") or 0) > 0 and not m.get("gameStartTime")]
                nc = x.get("next_cursor")
                if not nc or not ev:
                    break
                cur = f"&after_cursor={nc}"
            return out
        step = 86400 / 4
        r = await asyncio.gather(*(win(now - (k + 1) * step, now - k * step) for k in range(int(days * 4))), return_exceptions=True)
        ms = list({m["slug"]: (e, m) for x in r if not isinstance(x, BaseException) for e, m in x}.values())
        pick = np.random.default_rng(5).permutation(len(ms))[:n]
        print(f"{len({e for e, _ in ms})} eventi, {len(ms)} mercati con premi già risolti, ne leggo {len(pick)}", flush=True)

        async def one(k):
            e, m = ms[k]
            p = parse_market(m)
            op = [float(z) for z in json.loads(m["outcomePrices"])]
            t1 = when(m.get("closedTime")) or p.end
            t0 = t1 - 10 * 86400
            tr, h = await asyncio.gather(trades(net, p.cond, t0, 4000), history(net, p.up, int(t0), int(t1), 300))
            return {"slug": p.slug, "event": e, "end": p.end, "closed": t1, "win": op[0], "tick": p.tick, "min": float(m.get("rewardsMinSize")),
                    "v": float(m.get("rewardsMaxSpread") or 0) / 100, "tm": np.array([a for a, _ in h], float), "mid": np.array([b for _, b in h], float), "tr": tr}
        res = await asyncio.gather(*(one(k) for k in pick), return_exceptions=True)
    ok = [x for x in res if not isinstance(x, BaseException) and len(x["tm"]) >= 30 and x["win"] in (0.0, 1.0, 0.5)]
    F.write_bytes(pickle.dumps(ok))
    print(f"{len(ok)} mercati salvati, {sum(isinstance(x, BaseException) for x in res)} errori, {time.time() - now:.0f}s", flush=True)


def simulate(x: dict, d: float, allow: np.ndarray, *, q: float = Q, max_inv: float = 2.0, lag: float = 60.0) -> tuple[float, float, int]:
    """(P&L con inventario portato all'esito vero, giorni in cui si è quotato, esecuzioni)."""
    tm, mid, tick = x["tm"], x["mid"], x["tick"]
    inv = cash = 0.0
    n, last, left, lo, hi = 0, -1, {1: q, -1: q}, 0.0, 0.0
    for t, p, s, side in x["tr"]:
        i = int(np.searchsorted(tm, t - lag, side="right")) - 1
        if i < 0 or t - tm[i] > 1200 or not allow[i]:
            continue
        if i != last:
            last, left = i, {1: q, -1: q}
            lo, hi = np.floor((mid[i] - d) / tick + 1e-9) * tick, np.ceil((mid[i] + d) / tick - 1e-9) * tick
        if side < 0 and p <= lo + 1e-9 and inv < max_inv * q and lo > 0:
            f = min(left[1], s * (1.0 if p < lo - 1e-9 else 0.5), max_inv * q - inv)
            inv, cash, left[1] = inv + f, cash - f * lo, left[1] - f
        elif side > 0 and p >= hi - 1e-9 and inv > -max_inv * q and hi < 1:
            f = min(left[-1], s * (1.0 if p > hi + 1e-9 else 0.5), max_inv * q + inv)
            inv, cash, left[-1] = inv - f, cash + f * hi, left[-1] - f
        else:
            continue
        n += f > 0
    return cash + inv * x["win"], float(allow.sum()) * 300 / 86400, n


def features(x: dict) -> dict[str, np.ndarray]:
    """Tutto ciò che si sa al minuto i, senza guardare avanti."""
    tm, m = x["tm"], x["mid"]
    n = len(m)
    med, rng, sig = np.full(n, np.nan), np.full(n, np.nan), np.full(n, np.nan)
    dm = np.abs(np.diff(m, prepend=m[0]))
    c2 = np.cumsum(dm**2)
    for i in range(n):
        a = np.searchsorted(tm, tm[i] - 3600, "left")
        w = m[a:i + 1]
        med[i], rng[i] = np.median(w), w.max() - w.min()
        b = np.searchsorted(tm, tm[i] - 86400, "left")
        sig[i] = np.sqrt((c2[i] - (c2[b] if b < i else 0)) * 86400 / max(tm[i] - tm[b], 3600))
    return {"left": (x["end"] - tm) / 86400, "gap": np.abs(m - med), "rng": rng, "sig": sig, "mid": m, "age": (tm - tm[0]) / 3600}


# Scelta sulla metà A e confermata sulla B (639 mercati risolti, 296 eventi): a 1c dal mid la perdita per 20 azioni
# passa da 1,47 e 1,48 $ al giorno (A, B) a circa 0,40. Le soglie stanno in mezzo a un tratto monotono, non su un picco.
LEFT, RANGE, VOL = 3.0, 0.02, 0.06       # giorni alla scadenza, escursione in 1 ora, volatilità in 24 ore


def calm(f: dict) -> np.ndarray:
    return (f["mid"] > 0.08) & (f["mid"] < 0.92) & (f["left"] > LEFT) & (f["rng"] <= RANGE + 1e-9) & (f["sig"] <= VOL)


PER_THEME = 3
_SKIP = {"will", "the", "a", "an", "of", "in", "on", "by", "to", "for", "who", "what", "which", "how", "many", "next", "be"}


def theme(event: str) -> str:
    """Chiave grossolana di argomento: le stesse elezioni in cento dipartimenti sono cento eventi ma una scommessa sola."""
    w = [x for x in event.lower().split("-") if x not in _SKIP and not x.isdigit()]
    return "-".join(w[:3]) or event


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fetch", type=int, default=0)
    ap.add_argument("--days", type=float, default=30)
    a = ap.parse_args()
    if a.fetch:
        asyncio.run(fetch(a.fetch, a.days))
        return
    X = pickle.loads(F.read_bytes())
    for x in X:
        x["f"] = features(x)
        x["half"] = zlib.crc32(x["event"].encode()) % 2
    print(f"{len(X)} mercati, {len({x['event'] for x in X})} eventi")
    base = lambda f: (f["mid"] > 0.08) & (f["mid"] < 0.92) & (f["age"] >= 1)
    R = {"sempre": base}
    for h in (1, 2, 3, 5):
        R[f"fermo a {h}g dalla scadenza"] = lambda f, h=h: base(f) & (f["left"] > h)
    for g in (0.01, 0.02):
        R[f"mid entro {g * 100:.0f}c dalla mediana 1h"] = lambda f, g=g: base(f) & (f["gap"] <= g)
    for g in (0.02, 0.04):
        R[f"escursione 1h sotto {g * 100:.0f}c"] = lambda f, g=g: base(f) & (f["rng"] <= g)
    for s in (0.04, 0.08):
        R[f"volatilità 24h sotto {s * 100:.0f}c"] = lambda f, s=s: base(f) & (f["sig"] <= s)
    R["regola adottata"] = lambda f: calm(f) & (f["age"] >= 1)
    R["2g + 1h 2c + vol 8c"] = lambda f: base(f) & (f["left"] > 2) & (f["rng"] <= 0.02) & (f["sig"] <= 0.08)
    R["2g + 1h 2c + vol 4c"] = lambda f: base(f) & (f["left"] > 2) & (f["rng"] <= 0.02) & (f["sig"] <= 0.04)
    for d in (0.01, 0.02):
        print(f"\nquote a {d * 100:.0f}c dal mid, {Q:g} azioni per lato, inventario fino all'esito")
        for k, rule in R.items():
            s = f"{k:32s}"
            for half in (0, 1):
                z = np.array([simulate(x, max(d, x["tick"]), rule(x["f"])) for x in X if x["half"] == half])
                ev = {}
                for x, r in zip([x for x in X if x["half"] == half], z):      # l'unità indipendente è l'evento, non il mercato
                    ev[x["event"]] = ev.get(x["event"], 0.0) + r[0]
                e = np.array(list(ev.values()))
                g = z[:, 1].sum()
                s += f" | {'AB'[half]}: {z[:, 0].sum() / max(g, 1e-9):+6.2f} $/g (t {e.mean() / e.std() * len(e) ** .5:+4.1f}) su {g:5.0f} giorni, {z[:, 2].sum() / max(g, 1e-9):4.1f} es/g, peggiore {z[:, 0].min():+5.0f}"
            print(s)


if __name__ == "__main__":
    main()
