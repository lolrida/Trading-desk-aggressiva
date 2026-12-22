"""Gauntlet sulle famiglie crypto a panel orario.

    python -m desk.research.crypto_panel            # tutte le famiglie, stampa la tabella e salva i risultati
"""
from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from .families import FAMILIES, TRADFI, build_weights, hvol
from .panel import Costs, Panel, simulate
from .walkforward import DAY, to_daily, walk_forward

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "var/research"
P: Panel | None = None


def run_variant(p: Panel, fam: str, prm: dict, cost: Costs) -> dict:
    fn, mode, _ = FAMILIES[fam]
    prm = dict(prm)
    step, hold, top = prm.pop("step"), prm.pop("hold"), prm.pop("top")
    T = len(p.ts)
    t = np.arange(24 * 60, T - 2)
    t = t[(p.ts[t] // 3_600_000 + 1) % step == 0]         # si decide alla chiusura che precede l'ora tonda
    mask, rk = p.universe(t, top)
    W = build_weights(fn(p, t, **prm), mask, hvol(p, t, 24 * 14), mode, hold)
    return simulate(p, t, W, rk, cost)


def job(a):
    fam, i, mults = a
    prm = FAMILIES[fam][2][i]
    out = {}
    days = np.arange(P.ts[0] // DAY, P.ts[-1] // DAY + 1)
    for m in mults:
        s = run_variant(P, fam, prm, Costs(mult=m))
        out[m] = to_daily(s["t"], s["net"], days)
        if m == mults[0]:
            tot = {k: float(s[k].sum()) for k in ("gross", "funding", "cost", "turnover")}
    return fam, i, out, tot


def init():
    global P
    P = Panel.load(exclude=TRADFI)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--families", nargs="*", default=list(FAMILIES))
    ap.add_argument("--workers", type=int, default=3)
    a = ap.parse_args()
    t0 = time.time()
    init()
    print(f"panel {P.c.shape[0]:,} ore x {P.c.shape[1]} simboli, caricato in {time.time() - t0:.0f}s", flush=True)
    days = np.arange(P.ts[0] // DAY, P.ts[-1] // DAY + 1)
    jobs = [(f, i, (1.0, 2.5)) for f in a.families for i in range(len(FAMILIES[f][2]))]
    R: dict = {f: {1.0: [None] * len(FAMILIES[f][2]), 2.5: [None] * len(FAMILIES[f][2])} for f in a.families}
    tot: dict = {f: [None] * len(FAMILIES[f][2]) for f in a.families}
    with ProcessPoolExecutor(a.workers) as ex:              # fork: il panel è condiviso in memoria
        for f, i, out, tt in ex.map(job, jobs, chunksize=2):
            tot[f][i] = tt
            for m in out:
                R[f][m][i] = out[m]
    OUT.mkdir(parents=True, exist_ok=True)
    live = days >= days[0] + 60
    np.savez_compressed(OUT / "crypto_panel.npz", days=days[live],
                        **{f"{f}|{m}": np.array(R[f][m])[:, live] for f in R for m in R[f]})
    (OUT / "crypto_panel_params.json").write_text(json.dumps({f: {"grid": FAMILIES[f][2], "tot": tot[f]} for f in R}))
    print(f"{len(jobs)} varianti in {time.time() - t0:.0f}s", flush=True)
    for f in R:
        A = np.array(R[f][1.0])[:, live]
        wf = walk_forward(A, days[live])
        sr = A.mean(1) / A.std(1, ddof=1) * 365**0.5
        print(f"{f:14s} varianti {len(A):3d}  Sharpe netto in-sample: mediana {np.median(sr):6.2f} max {sr.max():6.2f}  |  OOS {wf['oos'].mean() / wf['oos'].std() * 365**0.5:6.2f}", flush=True)


if __name__ == "__main__":
    main()
