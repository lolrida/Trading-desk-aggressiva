"""Swing sugli indici azionari, eseguibile su xyz:SP500 e xyz:XYZ100 (Hyperliquid, fee 0,9 bps, aperti sempre).

Tre regole prese dalla letteratura così come sono, fissate il 2026-12-22 prima di scaricare i dati:
  rsi2       compra quando RSI(2) < 10 e la chiusura è sopra la media a 200 sedute, vende alla prima chiusura sopra la media a 5 (Connors e Alvarez 2008)
  notte      in posizione solo dalla chiusura all'apertura (Cooper, Cliff, Gulen 2008)
  fine_mese  dalla penultima seduta del mese alla terza del mese dopo (Lakonishok e Smidt 1988)
Decisione alla chiusura, esecuzione all'apertura dopo (per notte e fine mese il calendario si conosce prima: si esegue alla chiusura).
Costi 1,5 bps per lato più finanziamento del 6% annuo sul tempo in posizione. Metà SPY e metà QQQ.
Passa se lo Sharpe netto 2010-2026 supera 0,5, è sopra 0,3 in entrambe le metà (2010-18, 2019-26), resta positivo a costi tripli e supera l'asticella
per tre tentativi. IWM, DIA, EFA e EEM non decidono nulla: dicono se la regola vale anche altrove.

    python -m desk.research.equity_swing
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .factory import hurdle
from .stats import max_dd, psr, sharpe

ROOT = Path(__file__).resolve().parents[2]
F = ROOT / "data/yahoo/etf.parquet"
MAIN, OTHER = ("SPY", "QQQ"), ("IWM", "DIA", "EFA", "EEM")
COST, FIN = 1.5e-4, 0.06


def download() -> pd.DataFrame:
    import yfinance as yf
    x = yf.download([*MAIN, *OTHER], start="2004-01-01", auto_adjust=True, progress=False)[["Open", "High", "Low", "Close"]]
    x = x.stack(level=1, future_stack=True).reset_index()
    x.columns = ["date", "sym", "open", "high", "low", "close"]
    x = x.dropna()
    F.parent.mkdir(parents=True, exist_ok=True)
    x.to_parquet(F)
    return x


def rsi(c: pd.Series, n: int) -> pd.Series:
    d = c.diff()
    u, v = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean(), (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 * u / (u + v)


def rsi2(d: pd.DataFrame) -> pd.Series:
    """1 se alla chiusura di quel giorno si vuole essere dentro. Usa solo prezzi fino a quella chiusura."""
    c = d["close"]
    on, off = (rsi(c, 2) < 10) & (c > c.rolling(200).mean()), c > c.rolling(5).mean()
    return pd.Series(np.where(on, 1.0, np.where(off, 0.0, np.nan)), d.index).ffill().fillna(0.0)


def returns(d: pd.DataFrame, rule: str, mult: float = 1.0) -> pd.Series:
    """Rendimento netto per seduta."""
    o, c = d["open"], d["close"]
    day, night = c / o - 1, o / c.shift(1) - 1
    gap = pd.Series(d.index, d.index).diff().dt.days.fillna(1.0)
    fin = FIN / 365
    if rule == "rsi2":
        w = rsi2(d).shift(1).fillna(0.0)                         # deciso ieri in chiusura, dentro da stamattina
        p = w.shift(1).fillna(0.0)                               # chi c'era già stanotte
        r = p * night + w * day - (w - p).abs() * COST * mult - p * fin * gap
    elif rule == "notte":
        r = night - 2 * COST * mult - fin * gap
    else:
        m = d.index.to_period("M")
        k, n = pd.Series(1, d.index).groupby(m).cumsum(), pd.Series(1, d.index).groupby(m).transform("sum")
        w = ((n - k <= 1) | (k <= 2)).astype(float)              # dentro alla chiusura: penultima, ultima, prima e seconda seduta
        if m[-1] == pd.Timestamp.now().to_period("M"):
            w[m == m[-1]] = (k[m == m[-1]] <= 2).astype(float)   # il mese in corso non è finito: la fine non si sa
        p = w.shift(1).fillna(0.0)
        r = p * (c / c.shift(1) - 1) - (w - p).abs() * COST * mult - p * fin * gap
    return r.fillna(0.0)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fetch", action="store_true")
    x = download() if ap.parse_args().fetch or not F.exists() else pd.read_parquet(F)
    D = {s: g.set_index("date").sort_index()[["open", "high", "low", "close"]] for s, g in x.groupby("sym")}
    res = {}
    print(f"dati fino al {x['date'].max():%F}; SPY+QQQ comprati e tenuti: Sharpe {sharpe((0.5 * sum(D[s]['close'].pct_change() for s in MAIN)).loc['2010':].to_numpy(), 252):.2f}")
    print(f"{'regola':10s} {'Sh 10-18':>8s} {'Sh 19-26':>8s} {'tot':>6s} {'costi x3':>8s} {'annuo':>6s} {'DD':>5s} {'dentro':>6s} {'prob':>5s} {'altri 4 ETF':>11s}  esito")
    for k in ("rsi2", "notte", "fine_mese"):
        g = lambda S, m=1.0, k=k: pd.concat([returns(D[s], k, m) for s in S], axis=1).mean(axis=1).loc["2010":]
        r = g(MAIN)
        a, b, t, s3, ot = (sharpe(v.to_numpy(), 252) for v in (r.loc[:"2018"], r.loc["2019":], r, g(MAIN, 3.0), g(OTHER)))
        p = psr(r.to_numpy(), hurdle(3, len(r)))
        inn = float((r != 0).mean())
        ok = t > 0.5 and min(a, b) > 0.3 and s3 > 0 and p > 0.9
        res[k] = {"a": round(a, 2), "b": round(b, 2), "sharpe": round(t, 2), "x3": round(s3, 2), "ann": round(float(r.mean() * 252), 3), "dd": round(float(max_dd(r.to_numpy())), 3), "prob": round(p, 3), "altri": round(ot, 2), "ok": bool(ok)}
        print(f"{k:10s} {a:+8.2f} {b:+8.2f} {t:+6.2f} {s3:+8.2f} {r.mean() * 252:6.1%} {res[k]['dd']:5.0%} {inn:6.0%} {p:5.2f} {ot:+11.2f}  {'PASSA' if ok else 'no'}")
    (ROOT / "var/research/equity_swing.json").write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
