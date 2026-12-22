"""Sceglie i mercati Polymarket su cui quotare per i premi: premio atteso contro perdita attesa, entrambi misurati.

    python -m desk.signals.poly_lp        # scrive var/signals/poly_lp.json

- Premio: regola ufficiale applicata al book vero, con gli altri contati al massimo punteggio possibile, poi tagliato
  del 40% perché la concorrenza vista ora può aumentare.
- Quando si quota: solo a prezzo calmo e lontano dalla scadenza (desk.research.poly_lp_rules). Il premio si conta per la
  quota di tempo in cui la regola lo avrebbe permesso.
- Perdita: i trade veri degli ultimi 5 giorni contro le nostre quote, mescolati con la perdita media misurata su 639
  mercati già risolti, salto finale incluso: chi non ha ancora fatto male non è gratis.
"""
from __future__ import annotations

import asyncio
import json
import time
from collections import Counter
from pathlib import Path

import numpy as np

from ..data.net import Net
from ..data.poly import history
from ..data.poly_rewards import points, scan, share, tape
from ..research.poly_lp import simulate, trades
from ..strategies.poly_lp import invalid
from ..research.poly_lp_rules import LEFT, PER_THEME, RANGE, VOL, calm, features, theme

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "var/signals/poly_lp.json"
HAIRCUT = 0.6                 # quanto del premio stimato si considera buono
PRIOR = ((0.012, 0.60 / 20), (1.0, 0.40 / 20))   # fino a questa distanza, $ al giorno per azione: un terzo più del misurato
PRIOR_DAYS = 4.0
DAYS = 5
# meteo: sui mercati risolti chi quota perde 6-11 $ al giorno, più di quanto il premio renda di solito
SKIP = {"weather", "daily-temperature", "crypto-prices", "up-or-down", "5m", "15m", "1h"}


def usable(x: dict, now: float) -> bool:
    if abs(x["raw"] - x["mid"]) > 0.025:                  # ordini minuscoli dentro lo spread: la strategia non quoterebbe
        return False
    return not x["game"] and not (set(x["tags"]) & SKIP) and x["end"] - now > (LEFT + 0.5) * 86400 and 0.08 < x["mid"] < 0.92 and x["v"] >= 0.01 and x["tick"] <= x["v"] / 2


def best(x: dict, tr: list, h: list) -> dict | None:
    """Miglior coppia (quantità, distanza) per questo mercato, o None se il premio non paga il rischio."""
    f = features({"tm": np.array([a for a, _ in h], float), "mid": np.array([b for _, b in h], float), "end": x["end"]})
    tm, mid, ok = np.array([a for a, _ in h], float), f["mid"], calm(f)
    if f["sig"][-1] > VOL or f["rng"][-1] > RANGE + 1e-9:
        return None                                       # nervoso adesso: si riguarda fra venti minuti
    up = float(ok[-576:].mean())                          # ultimi due giorni
    win = None
    for k in (1, 2):
        q = max(x["min"], x["min_order"], 20.0) * k
        for d in sorted({round(max(x["d"], x["tick"], 0.005), 4), round(max(x["d"], 0.35 * x["v"]), 4), round(max(x["d"], 0.55 * x["v"]), 4)}):
            pt = points(x["v"], d)
            if pt <= 0:
                continue
            rew = up * x["rate"] * share(x["others"], pt * q)
            s = simulate(tm, mid, tr, d, q, x["tick"], allow=ok)
            days = max(s["days"], 0.05)
            prior = next(v for lim, v in PRIOR if d <= lim)
            loss = up * (min(0.0, s["pnl"]) - prior * q * PRIOR_DAYS) / (days + PRIOR_DAYS)      # chi ha guadagnato conta zero
            net = HAIRCUT * rew + loss
            cap = q * (1 - 2 * d)
            if net >= 0.5 and HAIRCUT * rew >= 1.5 * -loss and (win is None or net / cap ** 0.5 > win["net"] / win["cap"] ** 0.5):
                win = {"q": q, "d": d, "reward": round(rew, 3), "loss": round(loss, 3), "net": round(net, 3), "cap": round(cap, 1), "uptime": round(up, 2),
                       "sim": round(s["pnl"], 2), "sim_days": round(s["days"], 2), "sim_fills": s["n"]}
    return win


async def main() -> None:
    t0 = time.time()
    async with Net(24) as net:
        r = await scan(net)
        tape(r)
        now = time.time()
        c = sorted((x for x in r if usable(x, now) and x["reward"] >= 0.7), key=lambda x: -x["reward"])[:320]

        async def one(x):
            since = now - DAYS * 86400
            return await asyncio.gather(trades(net, x["cond"], since, 3000), history(net, x["up"], int(since), int(now) - 60, 300))
        res = await asyncio.gather(*(one(x) for x in c), return_exceptions=True)
    out, ev = [], Counter()
    for x, z in zip(c, res):
        if isinstance(z, BaseException) or len(z[1]) < 20:
            continue
        w = best(x, *z)
        if w:
            row = {**{k: x[k] for k in ("slug", "event", "cond", "up", "dn", "rate", "min", "v", "tick", "mid", "end", "fee", "neg", "min_order", "tags", "vol24", "others")}, **w}
            if (bad := invalid(row)):
                raise ValueError(f"riga malformata per {x['slug']}: {bad}")
            out.append(row)
    out.sort(key=lambda x: -x["net"] / x["cap"])
    keep = []
    for x in out:                                         # pochi mercati per tema: la stessa notizia li muove insieme
        if ev[theme(x["event"])] < PER_THEME:
            ev[theme(x["event"])] += 1
            keep.append(x)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps({"ts": time.time(), "markets": keep}))
    tmp.replace(OUT)
    k = np.cumsum([x["cap"] for x in keep]) if keep else np.array([])
    s = " ".join(f"con ${b:,}: premi ${sum(x['reward'] for x in keep[:n]):,.0f}/g, perdite ${sum(x['loss'] for x in keep[:n]):,.0f}/g ({n} mercati, in quota {np.mean([x['uptime'] for x in keep[:n]] or [0]):.0%} del tempo)."
                 for b in (2000, 4000, 8000) if (n := int((k <= b).sum())))
    print(f"{len(r)} mercati con premi, {len(c)} esaminati, {len(keep)} scelti in {time.time() - t0:.0f}s; {s}")


if __name__ == "__main__":
    asyncio.run(main())
