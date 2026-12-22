"""Prova su anni mai guardati (2020-2021), con regola fissata PRIMA di scaricare i dati.

Regola preregistrata il 2026-12-22, scelta sul plateau 2022-2026 e non sul picco:
  punteggio = media dei ranghi del momentum normalizzato per volatilità a 14, 30 e 60 giorni
  universo  = 20 perp più scambiati negli ultimi 30 giorni, long sul quintile alto e short sul basso, pesi a volatilità inversa
  ribilancio= ogni giorno alle 00:00 UTC, un settimo del portafoglio alla volta (tenuta 7 giorni)
  costi     = 4,5 bps di fee taker più slippage per fascia di liquidità, funding reale
Conferma se lo Sharpe netto 2020-2021 è sopra 0,5 e a slippage 2,5x resta positivo.

    python -m desk.research.holdout download && python -m desk.research.holdout test
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path

import numpy as np
import polars as pl

from ..data.binance_vision import fetch_bars, fetch_funding, list_symbols, months, run_many
from ..data.net import Net
from .families import TRADFI, build_weights, hvol, s_mom
from .panel import Costs, Panel, simulate
from .stats import monte_carlo, summary
from .walkforward import DAY, to_daily

ROOT = Path(__file__).resolve().parents[2]
HO = ROOT / "data/binance_holdout"
RULE = {"L": [336, 720, 1440], "step": 24, "hold": 7, "top": 20, "q": 0.2, "min_sharpe": 0.5}


async def download() -> None:
    want = months("2020-01", "2021-12")
    async with Net(8) as net:
        syms = await list_symbols(net)
    HO.mkdir(parents=True, exist_ok=True)
    b, e1 = await run_many(lambda n, s: fetch_bars(n, s, "1h", want), syms, 40, HO / "cache/1h")
    pl.concat(b).write_parquet(HO / "um_1h.parquet")
    names = sorted(x["symbol"][0] for x in b)
    f, e2 = await run_many(lambda n, s: fetch_funding(n, s, want), names, 40, HO / "cache/funding")
    pl.concat(f).write_parquet(HO / "um_funding.parquet")
    print(f"holdout: {len(b)} simboli, funding per {len(f)}; errori {len(e1) + len(e2)} {(e1 + e2)[:3]}")


def rank01(x: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Rango tra 0 e 1 dentro l'universo del momento."""
    v = np.where(mask & np.isfinite(x), x, np.nan)
    n = np.isfinite(v).sum(1, keepdims=True)
    r = np.argsort(np.argsort(np.where(np.isfinite(v), v, np.inf), axis=1), axis=1)
    return np.where(np.isfinite(v), r / np.maximum(n - 1, 1), np.nan)


def ensemble(p: Panel, cost: Costs, *, Ls=RULE["L"], step=RULE["step"], hold=RULE["hold"], top=RULE["top"], q=RULE["q"], warm: int = 60) -> dict:
    t = np.arange(24 * warm, len(p.ts) - 2)
    t = t[(p.ts[t] // 3_600_000 + 1) % step == 0]
    mask, rk = p.universe(t, top)
    s = np.mean([rank01(s_mom(p, t, L), mask) for L in Ls], axis=0)
    W = build_weights(s, mask, hvol(p, t, 24 * 14), "xs", hold, q)
    return {**simulate(p, t, W, rk, cost), "W": W, "rows": t}


def report(p: Panel, label: str) -> dict:
    days = np.arange(p.ts[0] // DAY, p.ts[-1] // DAY + 1)
    out = {}
    for m in (1.0, 2.5):
        x = ensemble(p, Costs(mult=m))
        r = to_daily(x["t"], x["net"], days)[61:]
        out[m] = summary(r, 365, to_daily(x["t"], x["turnover"], days)[61:])
        if m == 1.0:
            mc = monte_carlo(r, 365)
            y = np.array([1970 + int(d // 365.2425) for d in days[61:]])
            print(f"{label}: Sharpe {out[m]['sharpe']}, rendimento annuo {out[m]['ann_ret']:.1%}, vol {out[m]['ann_vol']:.1%}, DD {out[m]['max_dd']:.1%}, t {out[m]['t']}, "
                  f"edge netto {out[m]['net_bps_per_turnover']} bps/turnover | per anno {({int(k): round(float(r[y == k].sum()), 3) for k in np.unique(y)})} | Sharpe 5° percentile bootstrap {mc['sharpe_p05']:.2f}")
        else:
            print(f"{label}: con slippage 2,5x Sharpe {out[m]['sharpe']}")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["download", "test", "insample"])
    a = ap.parse_args()
    if a.what == "download":
        asyncio.run(download())
    elif a.what == "insample":
        report(Panel.load(exclude=TRADFI), "2022-2026")
    else:
        r = report(Panel.load(HO, exclude=TRADFI), "HOLDOUT 2020-2021")
        ok = r[1.0]["sharpe"] > RULE["min_sharpe"] and r[2.5]["sharpe"] > 0
        print("ESITO:", "CONFERMATO" if ok else "NON CONFERMATO")
        with (ROOT / "var/research/registry.jsonl").open("a") as f:
            f.write(json.dumps({"name": "xs_momentum_holdout_2020_2021", "passed": ok, "rule": RULE, "metrics": r, "ts": time.time()}, default=float) + "\n")


if __name__ == "__main__":
    main()
