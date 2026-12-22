"""Le strategie promosse rifatte con motori scritti da altri. Se i due conti non coincidono, uno dei due sbaglia.

    python -m desk.research.crosscheck                 # momentum e sciame con vectorbt, 2020-21 e 2022-26

Il momentum qui è riscritto da zero partendo dalla sola regola scritta in holdout.py: legge le candele grezze moneta per
moneta con pandas e numpy e non usa nulla di panel.py, families.py o lab.py. Il conto economico lo fa vectorbt
(ordini a percentuale obiettivo, cassa condivisa, commissioni su ogni ordine). Il funding, che vectorbt non conosce,
entra nel prezzo: ogni giorno il rendimento della moneta è quello del prezzo meno il funding pagato.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd
import polars as pl

from .families import TRADFI

ROOT = Path(__file__).resolve().parents[2]
H = 3_600_000
DAYS = (14, 30, 60)
FEE, SLIP = 4.5e-4, ((2, 1e-4), (10, 2.5e-4), (30, 5e-4), (9999, 9e-4))


def table(folder: Path) -> dict[str, pd.DataFrame]:
    """Per ogni mezzanotte e moneta: punteggi, volatilità, volume, prezzo di esecuzione e funding del giorno dopo."""
    cols = ("m14", "m30", "m60", "vol", "adv", "ok", "px", "fund")
    k = pl.scan_parquet(folder / "um_1h.parquet").select("ts", "open", "close", "quote_volume", "symbol").filter(~pl.col("symbol").is_in(list(TRADFI)))
    f = pl.read_parquet(folder / "um_funding.parquet")
    t0, t1 = k.select(pl.col("ts").min().alias("a"), pl.col("ts").max().alias("b")).collect().row(0)
    n = (t1 - t0) // H + 1
    night = np.arange((23 - t0 // H) % 24, n - 1, 24)              # barra che chiude a mezzanotte UTC; si esegue all'apertura dopo
    names = sorted(k.select(pl.col("symbol").unique()).collect()["symbol"].to_list())
    out = {c: np.full((len(night), len(names)), np.nan) for c in cols}
    F = {s[0]: g for s, g in f.group_by("symbol")}
    for j, s in enumerate(names):
        g = k.filter(pl.col("symbol") == s).collect().sort("ts")
        i = ((g["ts"].to_numpy() - t0) // H).astype(int)
        o, c, v = np.full(n, np.nan), np.full(n, np.nan), np.zeros(n)
        q = np.nan_to_num(g["quote_volume"].to_numpy())
        a = q > 0
        o[i[a]], c[i[a]], v[i[a]] = g["open"].to_numpy()[a], g["close"].to_numpy()[a], q[a]
        c = pd.Series(c).ffill().to_numpy()                        # dopo il delisting resta l'ultimo prezzo
        o = np.where(np.isfinite(o), o, c)
        lr = pd.Series(np.log(c)).diff().fillna(0.0)
        px = pd.Series(c)
        for d in DAYS:
            L = 24 * d
            out[f"m{d}"][:, j] = ((px / px.shift(L) - 1) / lr.rolling(L).std(ddof=0)).to_numpy()[night]
        out["vol"][:, j] = lr.rolling(336).std(ddof=0).to_numpy()[night]
        out["adv"][:, j] = (pd.Series(v).rolling(720).sum() / 30).to_numpy()[night]
        first = int(np.argmax(v > 0))
        out["ok"][:, j] = ((pd.Series(v > 0).rolling(24).sum() == 24).to_numpy() & (np.arange(n) - first >= 45 * 24))[night]
        out["px"][:, j] = o[night + 1]
        fu = np.zeros(n + 26)
        if s in F:
            fi = np.rint((F[s]["ts"].to_numpy() - t0) / H).astype(int)
            m = (fi >= 0) & (fi < n)
            fu[fi[m]] = np.nan_to_num(F[s]["funding"].to_numpy()[m])
        cs = np.concatenate([[0], np.cumsum(fu)])
        out["fund"][:, j] = cs[night + 26] - cs[night + 2]          # ore da +1 a +24 dopo l'ingresso
    ix = pd.to_datetime(t0 + (night + 1) * H, unit="ms", utc=True)
    return {c: pd.DataFrame(x, ix, names) for c, x in out.items()}


def rule(t: dict[str, pd.DataFrame], top: int = 20, q: float = 0.2, hold: int = 7) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(pesi, rango di liquidità) dalla regola preregistrata."""
    adv = t["adv"].where((t["ok"] == 1) & t["adv"].notna())
    liq = adv.rank(axis=1, ascending=False, method="first")
    u = liq <= top
    s = sum(((r := t[f"m{d}"].where(u).rank(axis=1, method="first")) - 1).div(r.max(axis=1) - 1, axis=0) for d in DAYS) / len(DAYS)
    n = s.notna().sum(axis=1)
    k = (n * q).round().clip(lower=2)
    lo, hi = s.rank(axis=1, method="first"), s.rank(axis=1, method="first", ascending=False)
    iv = 1 / t["vol"].clip(lower=1e-4)
    a, b = iv.where(hi.le(k, axis=0)), iv.where(lo.le(k, axis=0))
    w = 0.5 * a.div(a.sum(axis=1), axis=0).fillna(0) - 0.5 * b.div(b.sum(axis=1), axis=0).fillna(0)
    w[n < 8] = 0.0
    return w.rolling(hold, min_periods=1).sum() / hold, liq


def fees(liq: pd.DataFrame, mult: float = 1.0) -> pd.DataFrame:
    x = liq.fillna(9998).to_numpy() - 1
    out = np.full(x.shape, SLIP[-1][1])
    for lim, s in reversed(SLIP):
        out = np.where(x < lim, s, out)
    return pd.DataFrame(FEE + mult * out, liq.index, liq.columns)


def vbt_run(px: pd.DataFrame, fund: pd.DataFrame, w: pd.DataFrame, fee: pd.DataFrame) -> pd.Series:
    """Rendimenti giornalieri netti secondo vectorbt."""
    import vectorbt as vbt
    r = (px.shift(-1) / px - 1 - fund).fillna(0.0)
    ix = (1 + r).cumprod().shift(1).fillna(1.0) * 100
    keep = w.abs().sum() > 0
    p = vbt.Portfolio.from_orders(ix.loc[:, keep], w.loc[:, keep], size_type="targetpercent", fees=fee.loc[:, keep], group_by=True, cash_sharing=True, call_seq="auto",
                                  init_cash=1e6, freq="1D")
    return p.returns()


def stats(r: pd.Series) -> dict:
    e = (1 + r).cumprod()
    return {"sharpe": round(float(r.mean() / r.std() * np.sqrt(365)), 2), "ann": round(float(r.mean() * 365), 3), "dd": round(float(1 - (e / e.cummax()).min()), 3)}


def momentum(folder: str, exclude) -> dict:
    from .holdout import ensemble
    from .panel import Costs, Panel
    from .walkforward import DAY, to_daily
    t = table(ROOT / folder)
    w, liq = rule(t)
    start = t["px"].index[0] + pd.Timedelta(days=60)
    w.loc[w.index < start] = 0.0
    out = {}
    P = Panel.load(ROOT / folder, exclude=exclude)
    days = np.arange(P.ts[0] // DAY, P.ts[-1] // DAY + 2)
    for m in (1.0, 2.5):
        a = vbt_run(t["px"], t["fund"], w, fees(liq, m))
        a.index = a.index.tz_localize(None).normalize()
        x = ensemble(P, Costs(mult=m))
        b = pd.Series(to_daily(x["t"], x["net"], days), pd.to_datetime(days, unit="D"))
        # il rendimento della posizione aperta a mezzanotte del giorno d compare in vectorbt alla mezzanotte dopo
        z = pd.concat([a.shift(-1), b.shift(1)], axis=1, keys=["vbt", "mio"]).dropna()
        best = max(range(-2, 3), key=lambda k: z["vbt"].corr(z["mio"].shift(k)))
        z["mio"] = z["mio"].shift(best)
        z = z.dropna().loc[start.tz_localize(None) + pd.Timedelta(days=7):]
        out[f"slippage x{m:g}"] = {"vectorbt": stats(z["vbt"]), "desk": stats(z["mio"]), "corr": round(float(z["vbt"].corr(z["mio"])), 4)}
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=["2020", "2022"])
    a = ap.parse_args()
    res, t0 = {}, time.time()
    for y, f in (("2020", "data/binance_holdout"), ("2022", "data/binance")):
        if a.only in (None, y):
            res[y] = momentum(f, TRADFI)
            for k, v in res[y].items():
                print(f"momentum {'2020-21' if y == '2020' else '2022-26'} {k:14s} vectorbt {v['vectorbt']}  desk {v['desk']}  correlazione {v['corr']}", flush=True)
    f = ROOT / "var/research/crosscheck.json"
    old = json.loads(f.read_text()) if f.exists() else {}
    f.write_text(json.dumps(old | {f"momentum_{k}": v for k, v in res.items()}))
    print(f"{time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
