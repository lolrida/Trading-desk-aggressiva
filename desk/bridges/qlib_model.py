"""Qlib sui perpetual crypto: 158 fattori Alpha158 più il funding, LightGBM riaddestrato ogni 90 giorni solo sul passato.

    envs/desk/bin/python -m desk.bridges.qlib_model prepare     # barre giornaliere nel formato di Qlib
    envs/qlib/bin/python -m desk.bridges.qlib_model train       # previsioni fuori campione, una finestra alla volta
    envs/desk/bin/python -m desk.bridges.qlib_model judge       # conto economico al netto dei costi

Prova 1, bocciata: con l'etichetta a ranghi l'IC è 0,13 ma lo Sharpe netto è -0,04. È un miraggio: le monete più nervose hanno
rendimento mediano basso e rare esplosioni al rialzo, quindi la classifica si indovina e il guadagno no.
Prova 2: stesso modello, etichetta = rendimento a 3 giorni diviso la volatilità a 20 giorni, tolta la media del giorno. È quello
che guadagna davvero un portafoglio a volatilità inversa. Essendo la seconda prova, l'asticella tiene conto di due tentativi.

Scelte fissate prima di vedere un risultato:
  dati       barre giornaliere UTC 2020-2026, delistati compresi; ogni giorno contano solo le 40 monete più scambiate dei 30 giorni prima
  etichetta  prova 1: rendimento a 3 giorni dall'apertura successiva, trasformato in rango fra le monete dello stesso giorno
  modello    LightGBM del benchmark Alpha158 di Qlib, con regolarizzazione e foglie ridotte in proporzione alle righe (24 mila contro 1,6 milioni);
             730 giorni di addestramento, ultimi 90 per fermarsi, 5 di distacco
  portafoglio primi 20 per volume, quintile alto contro quintile basso, peso a volatilità inversa, tre tranche da un giorno
Passa se lo Sharpe netto 2022-26 è almeno 0,8, positivo in entrambe le metà e a slippage 2,5x, e se resta un guadagno
(t > 2) dopo aver tolto quello che già spiega il momentum.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
DIR = ROOT / "data/qlib"
H, HOR, TRAIN, VALID, GAP, STEP = 3_600_000, 3, 730, 90, 5, 90
FIELDS = ("open", "high", "low", "close", "volume", "vwap", "fund")


def prepare(top: int = 40) -> None:
    import polars as pl

    from ..research.families import TRADFI
    src = DIR / "src"
    src.mkdir(parents=True, exist_ok=True)
    day = pl.col("ts") // (24 * H)
    k = pl.concat([pl.scan_parquet(ROOT / f"data/{d}/um_1h.parquet").select("ts", "open", "high", "low", "close", "volume", "quote_volume", "symbol") for d in ("binance_holdout", "binance")])
    d = (k.filter(~pl.col("symbol").is_in(list(TRADFI)) & (pl.col("quote_volume") > 0)).sort("symbol", "ts").group_by("symbol", day.alias("d"), maintain_order=True)
         .agg(pl.col("open").first(), pl.col("high").max(), pl.col("low").min(), pl.col("close").last(), pl.col("volume").sum(), pl.col("quote_volume").sum().alias("qv"), pl.len().alias("n")).collect())
    f = (pl.concat([pl.scan_parquet(ROOT / f"data/{x}/um_funding.parquet").select("ts", "funding", "symbol") for x in ("binance_holdout", "binance")])
         .group_by("symbol", ((pl.col("ts") + 60_000) // (24 * H)).alias("d")).agg(pl.col("funding").sum().alias("fund")).collect())
    d = d.join(f, on=["symbol", "d"], how="left").with_columns(pl.col("fund").fill_null(0.0), (pl.col("qv") / pl.col("volume")).alias("vwap")).sort("symbol", "d")
    # volume medio dei 30 giorni finiti con il giorno stesso, età minima 45 giorni, giornata intera
    d = d.with_columns(pl.col("qv").rolling_mean(30).over("symbol").alias("adv"), pl.col("d").cum_count().over("symbol").alias("age"))
    d = d.with_columns(pl.when((pl.col("age") >= 45) & (pl.col("n") == 24)).then(pl.col("adv")).alias("adv"))
    d = d.with_columns(pl.col("adv").rank("ordinal", descending=True).over("d").alias("rk"))
    keep = d.filter(pl.col("rk") <= top)["symbol"].unique().to_list()
    d = d.filter(pl.col("symbol").is_in(keep)).with_columns((pl.col("d") * 86_400_000).cast(pl.Datetime("ms")).dt.strftime("%Y-%m-%d").alias("date"))
    for x in src.glob("*.csv"):
        x.unlink()
    for (s,), g in d.group_by("symbol"):
        g.sort("d").select("date", *FIELDS).write_csv(src / f"{s}.csv")
    d.select("symbol", "d", "date", "rk", "adv").write_parquet(DIR / "rank.parquet")
    subprocess.run([str(ROOT / "envs/qlib/bin/python"), str(ROOT / "vendor/qlib/scripts/dump_bin.py"), "dump_all", "--data_path", str(src), "--qlib_dir", str(DIR / "bin"),
                    "--include_fields", ",".join(FIELDS), "--freq", "day", "--date_field_name", "date", "--file_suffix", ".csv", "--max_workers", "3"], check=True, capture_output=True)
    print(f"{len(keep)} monete, {d['date'].min()} - {d['date'].max()}, {len(d):,} righe")


def features() -> tuple[list[str], list[str]]:
    from qlib.contrib.data.loader import Alpha158DL
    f, n = Alpha158DL.get_feature_config()
    return f + ["$fund", "Mean($fund,3)", "Mean($fund,7)", "Mean($fund,30)", "Std($fund,30)"], n + ["FUND0", "FUND3", "FUND7", "FUND30", "FUNDSD"]


def train(label: str) -> None:
    import lightgbm as lgb
    import pandas as pd
    import qlib
    from qlib.data import D
    qlib.init(provider_uri=str(DIR / "bin"), region="us", kernels=2, logging_level=30)
    f, n = features()
    t0 = time.time()
    X = D.features(D.instruments("all"), f, freq="day").astype("float32")
    X.columns = n
    y = D.features(D.instruments("all"), [f"Ref($open,-{1 + HOR})/Ref($open,-1)-1"], freq="day").iloc[:, 0]
    rk = pd.read_parquet(DIR / "rank.parquet")
    rk.index = pd.MultiIndex.from_arrays([rk["symbol"].str.upper(), pd.to_datetime(rk["date"])])
    X.index = X.index.set_levels(X.index.levels[0].str.upper(), level=0)
    y.index = X.index
    r = rk["rk"].reindex(X.index)
    m = (r <= 40).to_numpy()
    X, y, r = X[m].replace([np.inf, -np.inf], np.nan), y[m], r[m]
    if label == "rank":
        lab = (y.groupby(level=1).rank(pct=True) - 0.5) * 3.46                 # come CSRankNorm di Qlib: varianza circa uno
    else:
        sd = D.features(D.instruments("all"), ["Std($close/Ref($close,1)-1, 20)"], freq="day").iloc[:, 0].to_numpy()[m]
        z = (y / (np.maximum(sd, 0.005) * HOR**0.5)).clip(-5, 5)
        lab = z - z.groupby(level=1).transform("mean")
    dt = X.index.get_level_values(1)
    d = ((dt - pd.Timestamp("1970-01-01")) // pd.Timedelta(days=1)).to_numpy()
    ok = lab.notna().to_numpy()
    print(f"{X.shape[1]} fattori, {len(X):,} righe in {time.time() - t0:.0f}s", flush=True)
    par = {"objective": "mse", "colsample_bytree": 0.8879, "learning_rate": 0.0421, "subsample": 0.8789, "subsample_freq": 1, "lambda_l1": 205.6999 / 66, "lambda_l2": 580.9768 / 66, "max_depth": 8,
           "num_leaves": 31, "min_data_in_leaf": 100, "num_threads": 2, "verbosity": -1, "seed": 7}
    first, last, out, imp = pd.Timestamp("2022-01-01"), dt.max(), [], np.zeros(X.shape[1])
    s = int((first - pd.Timestamp("1970-01-01")).days)
    end = int(d.max())
    while s <= end:
        hi = s - 1 - HOR - GAP                                              # l'etichetta dell'ultimo giorno usato è già tutta nel passato
        tr = ok & (d > hi - TRAIN) & (d <= hi - VALID)
        va = ok & (d > hi - VALID) & (d <= hi)
        te = (d >= s) & (d < s + STEP)
        # i 5 giorni prima della validazione si buttano: le etichette si sovrappongono
        tr &= d <= hi - VALID - HOR - GAP
        b = lgb.train(par, lgb.Dataset(X[tr], lab[tr]), 1000, [lgb.Dataset(X[va], lab[va])], callbacks=[lgb.early_stopping(50, verbose=False)])
        p = pd.Series(b.predict(X[te]), X.index[te])
        ic = pd.concat([p, y[te]], axis=1).dropna().groupby(level=1).corr(method="spearman").iloc[0::2, 1].mean()
        out.append(p)
        imp += b.feature_importance("gain") / max(b.feature_importance("gain").sum(), 1e-9)
        print(f"{pd.Timestamp('1970-01-01') + pd.Timedelta(days=s):%Y-%m-%d}: {tr.sum():6d} righe, {b.best_iteration:4d} alberi, IC fuori campione {ic:+.3f}", flush=True)
        s += STEP
    q = pd.concat(out)
    pd.DataFrame({"symbol": q.index.get_level_values(0), "date": q.index.get_level_values(1), "pred": q.to_numpy(), "y": y.reindex(q.index).to_numpy()}).to_parquet(DIR / f"pred_{label}.parquet")
    top = sorted(zip(imp / len(out), n), reverse=True)[:12]
    print("fattori più usati:", ", ".join(f"{k} {v:.1%}" for v, k in top), f"| fino al {last:%F}, {time.time() - t0:.0f}s")


def judge(label: str) -> None:
    import pandas as pd

    from ..research.families import TRADFI, build_weights, hvol
    from ..research.holdout import ensemble
    from ..research.panel import Costs, Panel, simulate
    from ..research.factory import hurdle
    from ..research.stats import max_dd, psr, sharpe
    from ..research.walkforward import DAY, to_daily
    q = pd.read_parquet(DIR / f"pred_{label}.parquet")
    ics = q.dropna().groupby("date")[["pred", "y"]].corr(method="spearman").iloc[0::2, 1]
    P = Panel.load(ROOT / "data/binance", exclude=TRADFI)
    t = np.arange(24 * 60, len(P.ts) - 2)
    t = t[(P.ts[t] // H + 1) % 24 == 0]
    mask, rk = P.universe(t, 20)
    S = np.full(mask.shape, np.nan)
    col = {s: j for j, s in enumerate(P.sym)}
    row = {int(x): i for i, x in enumerate(P.ts[t] // DAY)}                 # la barra che chiude a mezzanotte appartiene al giorno appena finito
    dd = (pd.to_datetime(q["date"]) - pd.Timestamp("1970-01-01")) // pd.Timedelta(days=1)
    for s, d, p in zip(q["symbol"], dd, q["pred"]):
        if d in row and s in col:
            S[row[d], col[s]] = p
    W = build_weights(S, mask, hvol(P, t, 336), "xs", HOR, 0.2)
    days = np.arange(P.ts[0] // DAY, P.ts[-1] // DAY + 1)
    r = {m: to_daily((x := simulate(P, t, W, rk, Costs(mult=m)))["t"], x["net"], days)[61:] for m in (1.0, 2.5)}
    x = ensemble(P, Costs())
    mom = to_daily(x["t"], x["net"], days)[61:]
    y = np.array([1970 + int(d // 365.2425) for d in days[61:]])
    a, b = r[1.0][y < 2024], r[1.0][y >= 2024]
    be = np.cov(r[1.0], mom)[0, 1] / mom.var()
    e = r[1.0] - be * mom
    res = {"ic": round(float(ics.mean()), 4), "ic_t": round(float(ics.mean() / ics.std() * (len(ics) / HOR) ** 0.5), 2), "sharpe": round(sharpe(r[1.0], 365), 2), "sharpe_a": round(sharpe(a, 365), 2),
           "sharpe_b": round(sharpe(b, 365), 2), "stress": round(sharpe(r[2.5], 365), 2), "ann": round(float(r[1.0].mean() * 365), 3), "dd": round(float(max_dd(r[1.0])), 3),
           "corr_mom": round(float(np.corrcoef(r[1.0], mom)[0, 1]), 2), "alpha_t": round(float(e.mean() / e.std() * len(e) ** 0.5), 2), "per_anno": {int(k): round(float(r[1.0][y == k].sum()), 3) for k in np.unique(y)}}
    res["prob"] = round(psr(r[1.0], hurdle(2, len(r[1.0]))), 3)              # probabilità che non sia il migliore di due tentativi inutili
    res["ok"] = bool(res["sharpe"] >= 0.8 and min(res["sharpe_a"], res["sharpe_b"], res["stress"]) > 0 and res["alpha_t"] > 2 and res["prob"] > 0.9)
    f = ROOT / "var/research/qlib.json"
    f.write_text(json.dumps((json.loads(f.read_text()) if f.exists() else {}) | {label: res}, indent=1))
    print(json.dumps(res), "PASSA" if res["ok"] else "NON PASSA")


if __name__ == "__main__":
    lab = sys.argv[2] if len(sys.argv) > 2 else "risk"
    prepare() if sys.argv[1] == "prepare" else {"train": train, "judge": judge}[sys.argv[1]](lab)
