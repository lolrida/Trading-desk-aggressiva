"""Pesi dal vivo delle formule promosse dalla fabbrica, con lo stesso codice che le ha giudicate.

    python -m desk.signals.factory        # scrive var/signals/fabbrica.json
"""
from __future__ import annotations

import asyncio
import json
import time
import warnings
from pathlib import Path

import numpy as np

from ..research.lab import Cfg, Lab, norm, show
from .hl_panel import H, load

ROOT = Path(__file__).resolve().parents[2]
SRC, OUT = ROOT / "var/signals/factory_alphas.json", ROOT / "var/signals/fabbrica.json"
SEED = ROOT / "config/fabbrica.json"


def promoted(src: Path = SRC, seed: Path = SEED) -> list[dict]:
    """Le formule promosse qui; su una macchina nuova, quelle salvate nel progetto."""
    if src.exists():
        return json.loads(src.read_text())["alphas"]
    return [x for x in json.loads(seed.read_text())["formule"] if x["stage"] == "PAPER"] if seed.exists() else []


def uses_funding(e) -> bool:
    return any(x == "fund" or x == "mkt_fund" or (isinstance(x, tuple) and uses_funding(x)) for x in e)


async def main() -> dict | None:
    warnings.simplefilter("ignore", RuntimeWarning)
    A = promoted()
    if not A:
        print("nessuna formula promossa: niente da eseguire")
        return None
    ex = [(norm(a["expr"]), Cfg(**a["cfg"])) for a in A]
    d = await load(with_funding=any(uses_funding(e) for e, _ in ex))
    lab = Lab(d, 100)
    tot, parts, dec = np.zeros(lab.N), [], 0
    for e, c in ex:
        k, W, _ = lab.weights(e, c)
        w = W[-1]
        tot += w / len(ex)
        dec = max(dec, int(lab.ts[lab.rows[k[-1]]] + H))
        parts.append({"text": show(e), "gross": round(float(np.abs(w).sum()), 3), "decision": int(lab.ts[lab.rows[k[-1]]] + H)})
    out = {"ts": time.time(), "decision": dec, "alphas": parts,
           "weights": {f"{s}-USD-PERP.HYPERLIQUID": round(float(w), 5) for s, w in zip(lab.sym, tot) if abs(w) > 2e-4}}
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(out))
    tmp.replace(OUT)
    return out


if __name__ == "__main__":
    r = asyncio.run(main())
    if r:
        w = sorted(r["weights"].items(), key=lambda x: -x[1])
        print(f"{len(r['alphas'])} formule, lordo {sum(abs(v) for _, v in w):.2f}, netto {sum(v for _, v in w):+.2f}: " + " ".join(f"{k.split('-')[0]} {v:+.3f}" for k, v in w))
