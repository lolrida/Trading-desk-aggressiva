"""Trend multi-asset su indici, forex e materie prime, eseguibile sui perpetual HIP-3 di Hyperliquid.

Regola preregistrata il 2026-12-22, PRIMA di scaricare i dati, presa dalla letteratura (Moskowitz, Ooi, Pedersen 2012) e non ottimizzata:
  segnale   = media dei segni dei rendimenti a 21, 63 e 252 sedute
  size      = ogni mercato a pari rischio (volatilità a 63 sedute), portafoglio riportato al 15% annuo di volatilità, leva massima 4x
  decisione = una volta a settimana alla chiusura del venerdì, eseguita alla chiusura del giorno dopo
  costi     = 3 bps per lato (fee HIP-3 0,9 più mezzo spread) e finanziamento per tenere la posizione
  prova     = 2015-2026, mai guardato prima. Si conferma se lo Sharpe netto supera 0,5 e resta positivo a costi doppi

    python -m desk.research.trend
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import polars as pl

from .stats import max_dd, monte_carlo, sharpe

ROOT = Path(__file__).resolve().parents[2]
F = ROOT / "data/yahoo/daily.parquet"
# mercato Hyperliquid -> serie lunga di riferimento
UNI = {"xyz:SP500": "ES=F", "xyz:XYZ100": "NQ=F", "xyz:EUR": "EURUSD=X", "xyz:JPY": "JPYUSD=X", "xyz:GBP": "GBPUSD=X", "xyz:GOLD": "GC=F", "xyz:SILVER": "SI=F",
       "xyz:CL": "CL=F", "xyz:BRENTOIL": "BZ=F", "xyz:COPPER": "HG=F", "xyz:NATGAS": "NG=F", "xyz:JP225": "^N225", "xyz:EWY": "EWY", "xyz:PLATINUM": "PL=F"}
RULE = {"L": (21, 63, 252), "vol": 63, "target": 0.15, "cap": 4.0, "every": 5, "cost": 3e-4, "test_from": 2015}


def download() -> pl.DataFrame:
    import yfinance as yf
    x = yf.download(sorted(set(UNI.values())), start="2000-01-01", auto_adjust=True, progress=False, threads=8)["Close"]
    x = pl.from_pandas(x.reset_index()).rename({"Date": "date"})
    F.parent.mkdir(parents=True, exist_ok=True)
    x.write_parquet(F)
    return x


def positions(C: np.ndarray, rule: dict = RULE) -> np.ndarray:
    """Pesi decisi a ogni seduta con soli prezzi fino a quella seduta. C: chiusure riempite in avanti."""
    r = np.zeros_like(C)
    r[1:] = C[1:] / C[:-1] - 1
    r = np.nan_to_num(np.clip(r, -0.3, 0.3))
    T, N = C.shape
    W = np.zeros((T, N))
    w = np.zeros(N)
    for t in range(max(rule["L"]) + 1, T):
        if t % rule["every"] == 0:
            ok = np.isfinite(C[t - max(rule["L"])])
            s = np.mean([np.sign(C[t] / C[t - L] - 1) for L in rule["L"]], axis=0)
            v = r[t - rule["vol"] + 1:t + 1].std(0) * 252**0.5
            w = np.where(ok & (v > 0.01), np.nan_to_num(s) / np.maximum(v, 0.02), 0.0)
            p = (r[t - rule["vol"] + 1:t + 1] @ w).std() * 252**0.5
            w = w * (rule["target"] / p if p > 0 else 0)
            g = np.abs(w).sum()
            w = w * min(1.0, rule["cap"] / g) if g > 0 else w
        W[t] = w
    return W


def run(C: np.ndarray, *, cost: float, carry: np.ndarray | float = 0.0, lag: int = 1) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(rendimento netto, turnover, pesi in essere). `carry`: costo annuo per tenere un long, incassato dagli short."""
    r = np.zeros_like(C)
    r[1:] = np.nan_to_num(C[1:] / C[:-1] - 1)
    W = positions(C)
    H = np.vstack([np.zeros((1 + lag, C.shape[1])), W[:-1 - lag]])        # decisi a t, eseguiti alla chiusura di t+lag, rendono dal giorno dopo
    to = np.abs(np.diff(H, axis=0, prepend=np.zeros((1, C.shape[1])))).sum(1)
    return (H * r).sum(1) - to * cost - (H * carry).sum(1) / 252, to, H


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fresh", action="store_true")
    a = ap.parse_args()
    x = download() if a.fresh or not F.exists() else pl.read_parquet(F)
    x = x.filter(pl.col("date").dt.weekday() <= 5).sort("date").fill_null(strategy="forward")
    names = [k for k, v in UNI.items() if v in x.columns]
    C = np.column_stack([x[UNI[k]].cast(pl.Float64).to_numpy() for k in names]).astype(float)
    C[C <= 0] = np.nan                                                     # il petrolio del 20 aprile 2020 chiuse sotto zero: non è un prezzo su cui calcolare rendimenti
    for i in range(1, len(C)):
        C[i] = np.where(np.isfinite(C[i]), C[i], C[i - 1])
    y = x["date"].dt.year().to_numpy()
    print(f"{len(names)} mercati, {x['date'][0]} → {x['date'][-1]}")
    for lab, m in (("2002-2014 (letteratura)", (y >= 2002) & (y < RULE["test_from"])), (f"{RULE['test_from']}-2026 (prova)", y >= RULE["test_from"])):
        for nm, kw in (("costi base", dict(cost=RULE["cost"])), ("costi doppi", dict(cost=2 * RULE["cost"])), ("costi base + 6%/anno sui long", dict(cost=RULE["cost"], carry=0.06))):
            r, to, H = run(C, **kw)
            r, to = r[m], to[m]
            s = f"{lab:26s} {nm:32s} Sharpe {sharpe(r, 252):5.2f} rendimento {r.mean() * 252:6.1%} vol {r.std() * 252**.5:5.1%} DD {max_dd(r):5.1%} turnover/anno {to.mean() * 252:4.0f}x leva {np.abs(H[m]).sum(1).mean():.1f}x"
            if nm == "costi base":
                s += f" | Sharpe 5° pct {monte_carlo(r, 252)['sharpe_p05']:.2f} | per anno " + " ".join(f"{k % 100:02d}:{r[y[m] == k].sum():+.0%}" for k in np.unique(y[m]))
            print(s)
    r, _, H = run(C, cost=RULE["cost"])
    w = H[-1]
    print("oggi:", " ".join(f"{n.split(':')[1]} {v:+.2f}" for n, v in sorted(zip(names, w), key=lambda z: -z[1])))


if __name__ == "__main__":
    main()
