"""Il momentum rifatto con Lean, il motore di QuantConnect, sui futures di Binance.

    envs/desk/bin/python -m desk.bridges.lean_check              # tutti e due i periodi
    envs/desk/bin/python -m desk.bridges.lean_check --only 2020

Lean riceve candele orarie, funding e i pesi decisi a mezzanotte. Ordini, lotti, margine, commissioni, slippage e
pagamento del funding ogni otto ore sono i suoi. Serve `scripts/setup_envs.sh lean`.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import time
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import polars as pl

from ..research.crosscheck import FEE, fees, rule, stats, table, vbt_run

ROOT = Path(__file__).resolve().parents[2]
LEAN = ROOT / "vendor/Lean"
ENV = ROOT / "envs/lean"
DIR = ROOT / "data/lean"
OUT = ROOT / "var/research/crosscheck.json"
H = 3_600_000


def alias(s: str) -> str:
    """Lean vuole nomi latini: qualche moneta su Binance è scritta in cinese."""
    return s if s.isascii() else "Z" + s.encode().hex().upper()[:12] + "USDT"


def export(folder: Path, work: Path, mult: float) -> tuple[pd.Series, pd.Timestamp]:
    """Scrive i dati nel formato di Lean. Ritorna i rendimenti secondo vectorbt e il primo giorno."""
    t = table(folder)
    w, liq = rule(t)
    start = t["px"].index[0] + pd.Timedelta(days=60)
    w.loc[w.index < start] = 0.0
    fee = fees(liq, mult)
    vbt = vbt_run(t["px"], t["fund"], w, fee)
    w = w.loc[w.index >= start - pd.Timedelta(days=1), w.abs().sum() > 0]
    data = work / "data"
    shutil.rmtree(work, ignore_errors=True)
    for d in ("cryptofuture/binance/hour", "cryptofuture/binance/margin_interest"):
        (data / d).mkdir(parents=True)
    for d in ("market-hours", "symbol-properties"):
        shutil.copytree(LEAN / "Data" / d, data / d)
    rows, slip = [], (fee - FEE)
    for day, r in w.iterrows():
        x = r[r != 0]
        k = day.strftime("%Y%m%d%H")
        rows += [f"{k},{alias(s)},{v:.10f},{slip.at[day, s]:.6f}" for s, v in x.items()] or [f"{k},,,"]
    (work / "plan.csv").write_text("\n".join(rows) + "\n")
    db = data / "symbol-properties/symbol-properties-database.csv"
    have = {line.split(",")[1] for line in db.read_text().splitlines() if line.startswith("binance,") and ",cryptofuture," in line}
    miss = [alias(s) for s in w.columns if alias(s) not in have]
    with db.open("a") as f:
        f.write("".join(f"\nbinance,{s},cryptofuture,{s},USDT,1,0.0000001,0.001,{s}" for s in miss))
    k = pl.scan_parquet(folder / "um_1h.parquet").filter(pl.col("symbol").is_in(list(w.columns)) & (pl.col("quote_volume") > 0)).sort("symbol", "ts")
    k = k.select("symbol", "ts", "open", "high", "low", "close", "volume").collect()
    # le monete tolte da Binance restano ferme all'ultimo prezzo per dieci giorni: senza prezzi Lean non le lascia chiudere
    z = k.group_by("symbol").last().filter(pl.col("ts") < k["ts"].max()).join(pl.DataFrame({"n": range(1, 241)}), how="cross")
    p = pl.col("close")
    z = z.select("symbol", (pl.col("ts") + pl.col("n") * H).alias("ts"), p.alias("open"), p.alias("high"), p.alias("low"), p, pl.lit(0.0).alias("volume"))
    k = pl.concat([k, z]).sort("symbol", "ts").with_columns(pl.from_epoch("ts", time_unit="ms").dt.strftime("%Y%m%d %H:%M").alias("t")).select("symbol", "t", "open", "high", "low", "close", "volume")
    for (s,), g in k.group_by("symbol"):
        n = alias(s).lower()
        with zipfile.ZipFile(data / f"cryptofuture/binance/hour/{n}_trade.zip", "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(f"{n}_trade_perp.csv", g.drop("symbol").write_csv(include_header=False, float_precision=10))
    # Lean paga il funding alle 0, 8 e 16: dove è più frequente si somma quello delle ore precedenti
    f = pl.read_parquet(folder / "um_funding.parquet").filter(pl.col("symbol").is_in(list(w.columns)))
    f = f.with_columns(((((pl.col("ts") / H).round() / 8).ceil() * 8 * H).cast(pl.Int64)).alias("ts")).group_by("symbol", "ts").agg(pl.col("funding").sum()).sort("symbol", "ts")
    f = f.select("symbol", pl.from_epoch("ts", time_unit="ms").dt.strftime("%Y%m%d %H:%M:%S").alias("t"), "funding")
    for (s,), g in f.group_by("symbol"):
        (data / f"cryptofuture/binance/margin_interest/{alias(s).lower()}.csv").write_text(g.drop("symbol").write_csv(include_header=False, float_precision=10))
    print(f"{len(w)} giorni, {w.shape[1]} monete ({len(miss)} non più quotate o ignote a Lean), {len(k):,} candele", flush=True)
    return vbt, start


def run(work: Path) -> tuple[pd.Series, str]:
    """Rendimenti giornalieri: il giorno d va dalla mezzanotte in cui inizia a quella dopo, commissioni comprese."""
    b = LEAN / "Launcher/bin/Release"
    cfg = {"environment": "backtesting", "algorithm-type-name": "DeskMomentum", "algorithm-language": "CSharp", "algorithm-location": str(ENV / "algo/DeskMomentum.dll"),
           "data-folder": str(work / "data") + "/", "results-destination-folder": str(work), "object-store-root": str(work / "store"), "cache-location": str(work / "data"),
           "close-automatically": True, "log-handler": "QuantConnect.Logging.ConsoleLogHandler", "messaging-handler": "QuantConnect.Messaging.Messaging",
           "job-queue-handler": "QuantConnect.Queues.JobQueue", "api-handler": "QuantConnect.Api.Api", "map-file-provider": "QuantConnect.Data.Auxiliary.LocalDiskMapFileProvider",
           "factor-file-provider": "QuantConnect.Data.Auxiliary.LocalDiskFactorFileProvider", "data-provider": "QuantConnect.Lean.Engine.DataFeeds.DefaultDataProvider",
           "data-channel-provider": "DataChannelProvider", "object-store": "QuantConnect.Lean.Engine.Storage.LocalObjectStore",
           "data-aggregator": "QuantConnect.Lean.Engine.DataFeeds.AggregationManager", "job-user-id": "0", "api-access-token": "", "job-organization-id": "",
           "symbol-minute-limit": 10000, "symbol-second-limit": 10000, "symbol-tick-limit": 10000, "maximum-data-points-per-chart-series": 1000000, "maximum-chart-series": 30,
           "show-missing-data-logs": False, "force-exchange-always-open": False,
           "parameters": {"plan": str(work / "plan.csv"), "out": str(work / "equity.csv"), "fee": str(FEE)},
           "environments": {"backtesting": {"live-mode": False, "setup-handler": "QuantConnect.Lean.Engine.Setup.BacktestingSetupHandler",
                                            "result-handler": "QuantConnect.Lean.Engine.Results.BacktestingResultHandler", "data-feed-handler": "QuantConnect.Lean.Engine.DataFeeds.FileSystemDataFeed",
                                            "real-time-handler": "QuantConnect.Lean.Engine.RealTime.BacktestingRealTimeHandler",
                                            "history-provider": ["QuantConnect.Lean.Engine.HistoricalData.SubscriptionDataReaderHistoryProvider"],
                                            "transaction-handler": "QuantConnect.Lean.Engine.TransactionHandlers.BacktestingTransactionHandler"}}}
    (work / "config.json").write_text(json.dumps(cfg))
    e = {"PATH": os.environ["PATH"], "HOME": str(ENV), "DOTNET_ROOT": str(ENV / "dotnet"), "DOTNET_CLI_TELEMETRY_OPTOUT": "1"}
    with (work / "lean.log").open("w") as log:
        subprocess.run([str(ENV / "dotnet/dotnet"), str(b / "QuantConnect.Lean.Launcher.dll"), "--config", str(work / "config.json")], cwd=b, env=e, stdout=log, stderr=subprocess.STDOUT, timeout=3000, check=False)
    note = [x.split("DESK ", 1)[1] for x in (work / "lean.log").read_text().splitlines() if "DESK ordini" in x]
    if not note:
        raise RuntimeError(f"Lean non ha finito: vedi {work / 'lean.log'}")
    x = pd.read_csv(work / "equity.csv", names=["t", "v"], dtype={"t": str})
    v = pd.Series(x["v"].to_numpy(), pd.to_datetime(x["t"], format="%Y%m%d%H"))
    return (v.shift(-1) / v - 1).dropna(), note[0]


def compare(lean: pd.Series, vbt: pd.Series, mine: pd.Series, start: pd.Timestamp) -> dict:
    """Gli altri due conti datano il rendimento a fine giornata: si cerca lo scarto, uguale per tutta la serie, che li allinea."""
    def fit(x):
        k = max(range(-2, 3), key=lambda i: lean.corr(x.shift(i, freq="D")))
        return x.shift(k, freq="D")
    vbt = vbt.copy()
    vbt.index = vbt.index.tz_localize(None).normalize()
    z = pd.concat({"lean": lean, "vbt": fit(vbt), "desk": fit(mine)}, axis=1, sort=True).dropna().loc[start.tz_localize(None) + pd.Timedelta(days=7):]
    return {"lean": stats(z["lean"]), "vectorbt": stats(z["vbt"]), "desk": stats(z["desk"]), "corr": round(float(z["lean"].corr(z["desk"])), 4), "days": len(z)}


def main() -> None:
    from ..research.families import TRADFI
    from ..research.holdout import ensemble
    from ..research.panel import Costs, Panel
    from ..research.walkforward import DAY, to_daily
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=["2020", "2022"])
    ap.add_argument("--tieni", action="store_true", help="non cancella i dati preparati per Lean")
    a = ap.parse_args()
    for y, f in (("2020", ROOT / "data/binance_holdout"), ("2022", ROOT / "data/binance")):
        if a.only not in (None, y):
            continue
        t0, work = time.time(), DIR / y
        vbt, start = export(f, work, 1.0)
        lean, note = run(work)
        P = Panel.load(f, exclude=TRADFI)
        days = np.arange(P.ts[0] // DAY, P.ts[-1] // DAY + 2)
        x = ensemble(P, Costs(mult=1.0))
        res = compare(lean, vbt, pd.Series(to_daily(x["t"], x["net"], days), pd.to_datetime(days, unit="D")), start) | {"note": note}
        old = json.loads(OUT.read_text()) if OUT.exists() else {}
        OUT.write_text(json.dumps(old | {f"momentum_lean_{y}": res}))
        print(f"momentum {'2020-21' if y == '2020' else '2022-26'}, {res['days']} giorni: Lean {res['lean']}  vectorbt {res['vectorbt']}  desk {res['desk']}  correlazione Lean-desk {res['corr']}; {note}; {time.time() - t0:.0f}s", flush=True)
        if not a.tieni:
            shutil.rmtree(work)


if __name__ == "__main__":
    main()
