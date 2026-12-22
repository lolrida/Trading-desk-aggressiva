"""La regola RSI(2) su SPY e QQQ rifatta con zipline: calendario NYSE, ordini, slippage e commissioni sono i suoi.

    envs/desk/bin/python -m desk.bridges.zipline_check --export
    envs/zipline/bin/python -m desk.bridges.zipline_check
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DIR = ROOT / "data/zipline"
OUT = ROOT / "var/research/crosscheck.json"
SYMS = ("SPY", "QQQ")


def export() -> None:
    import pandas as pd

    from ..research import equity_swing as es
    es.FIN = 0.0                                                    # zipline non conosce il finanziamento dei perpetual: fuori da entrambi i conti
    x = pd.read_parquet(es.F)
    (DIR / "daily").mkdir(parents=True, exist_ok=True)
    r = {}
    for s in SYMS:
        d = x[x["sym"] == s].set_index("date").sort_index().loc["2008":"2026-11-30", ["open", "high", "low", "close"]]
        d.assign(volume=10_000_000, dividend=0.0, split=1.0).to_csv(DIR / "daily" / f"{s}.csv", index_label="date")
        r[s] = es.returns(d, "rsi2")
    (pd.concat(r, axis=1).mean(axis=1)).loc["2010":].to_frame("mine").to_parquet(DIR / "mine.parquet")
    print("dati pronti")


def run() -> None:
    os.environ["ZIPLINE_ROOT"] = str(DIR / "root")
    import pandas as pd
    from zipline import run_algorithm
    from zipline.api import order_target_percent, record, schedule_function, set_commission, set_slippage, symbol
    from zipline.data.bundles import ingest, register
    from zipline.data.bundles.csvdir import csvdir_equities
    from zipline.finance import commission, slippage
    from zipline.utils.calendar_utils import get_calendar
    from zipline.utils.events import date_rules, time_rules
    a, b = pd.Timestamp("2008-01-02"), pd.Timestamp("2026-11-30")
    register("desk", csvdir_equities(["daily"], str(DIR)), calendar_name="XNYS", start_session=a, end_session=b)
    ingest("desk", show_progress=False)

    def rsi(c, n):
        d = c.diff()
        u, v = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean().iloc[-1], (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean().iloc[-1]
        return 100 * u / (u + v) if u + v > 0 else 50

    def init(ctx):
        ctx.s = [symbol(s) for s in SYMS]
        ctx.on = {s: False for s in ctx.s}
        set_commission(us_equities=commission.PerDollar(cost=1.5e-4))
        set_slippage(us_equities=slippage.NoSlippage())
        schedule_function(trade, date_rules.every_day(), time_rules.market_close())

    def trade(ctx, data):
        for s in ctx.s:
            c = data.history(s, "price", 260, "1d")
            if rsi(c, 2) < 10 and c.iloc[-1] > c.iloc[-200:].mean():
                ctx.on[s] = True
            elif c.iloc[-1] > c.iloc[-5:].mean():
                ctx.on[s] = False
            order_target_percent(s, 0.5 if ctx.on[s] else 0.0)
        record(n=sum(ctx.on.values()))
    p = run_algorithm(start=pd.Timestamp("2010-01-04"), end=b, initialize=init, capital_base=1e6, data_frequency="daily", bundle="desk", trading_calendar=get_calendar("XNYS"),
                      benchmark_returns=pd.Series(0.0, get_calendar("XNYS").sessions_in_range(a, b)))
    z = p["returns"]
    z.index = pd.to_datetime(z.index).tz_localize(None).normalize()
    m = pd.read_parquet(DIR / "mine.parquet")["mine"]
    m.index = pd.to_datetime(m.index)
    q = pd.concat([z, m], axis=1, keys=["z", "m"]).dropna()
    s = lambda y: round(float(y.mean() / y.std() * 252**0.5), 2)
    res = {"zipline": s(q["z"]), "desk": s(q["m"]), "corr": round(float(q["z"].corr(q["m"])), 3), "days": len(q)}
    old = json.loads(OUT.read_text()) if OUT.exists() else {}
    OUT.write_text(json.dumps(old | {"rsi2_zipline": res}))
    print(f"RSI(2) su SPY e QQQ, {len(q)} sedute, senza finanziamento: zipline Sharpe {res['zipline']}, desk {res['desk']}, correlazione {res['corr']} (zipline esegue alla chiusura dopo, il desk all'apertura dopo)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--export", action="store_true")
    export() if ap.parse_args().export else run()
