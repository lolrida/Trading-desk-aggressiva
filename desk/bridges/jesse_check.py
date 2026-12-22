"""Il comitato degli agenti rifatto con Jesse su candele vere da un minuto.

    envs/desk/bin/python -m desk.bridges.jesse_check --export      # pesi storici e candele, dal desk
    envs/jesse/bin/python -m desk.bridges.jesse_check              # Jesse opera e si confrontano i rendimenti

Jesse ha il suo motore: ordini, margine, commissioni e posizioni sono i suoi. Qui gli si danno solo i pesi del giorno.
Il funding è escluso da entrambi i conti: si confronta l'esecuzione.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
F = ROOT / "var/research/jesse_in.npz"
OUT = ROOT / "var/research/crosscheck.json"
DAY = 86_400_000
COST = 6e-4


def export() -> None:
    import polars as pl

    from ..swarm.agents import Ctx, committee
    from ..swarm.study import market, pnl
    days, E, Fu, raw = market()
    _, com = committee(Ctx(days, raw))
    c = {}
    for a in ("BTC", "ETH"):
        d = pl.read_parquet(ROOT / f"data/binance/{a}USDT_1m.parquet").sort("ts").select("ts", "open", "close", "high", "low", "volume")
        c[a] = d.to_numpy()
    t0, t1 = max(x[0, 0] for x in c.values()), min(x[-1, 0] for x in c.values())
    m = (days * DAY >= t0) & ((days + 1) * DAY <= t1)
    zero = np.zeros(len(days))
    mine = 0.5 * (pnl(com["BTC"], E["BTC"], zero) + pnl(com["ETH"], E["ETH"], zero))
    np.savez(F, days=days[m], BTC_w=0.5 * np.nan_to_num(com["BTC"][m]), ETH_w=0.5 * np.nan_to_num(com["ETH"][m]), mine=mine[m], BTC=c["BTC"], ETH=c["ETH"])
    print(f"{m.sum()} giorni, {len(c['BTC']):,} candele da un minuto per moneta")


def run() -> None:
    from jesse import research
    from jesse.strategies import Strategy
    z = np.load(F)
    days = z["days"].astype(int)
    W = {f"{a}-USDT": dict(zip(days.tolist(), z[f"{a}_w"].tolist())) for a in ("BTC", "ETH")}
    eq: dict[int, float] = {}
    orders = [0]

    class Swarm(Strategy):
        """A ogni ora l'obiettivo è il peso del giorno. Si decide alla chiusura della candela 00:00-01:00."""

        def target(self) -> float:
            t = int(self.time)                                         # inizio della candela appena chiusa
            now = t + 3_600_000
            w = W[self.symbol].get((now - 3_600_000) // DAY, 0.0)
            return w

        def fresh(self) -> bool:
            return int(self.time) % DAY == 0

        def should_long(self) -> bool:
            return self.target() > 0.005

        def should_short(self) -> bool:
            return self.target() < -0.005

        def go_long(self):
            self.buy = self.target() * self.portfolio_value / self.price, self.price

        def go_short(self):
            self.sell = -self.target() * self.portfolio_value / self.price, self.price

        def update_position(self):
            w = self.target()
            if w * self.position.qty <= 0 or abs(w) <= 0.005:
                self.liquidate()
                return
            if not self.fresh():
                return
            want, have = abs(w) * self.portfolio_value / self.price, abs(self.position.qty)
            if abs(want - have) * self.price < 20:
                return
            orders[0] += 1
            if want > have:
                if self.is_long:
                    self.buy = want - have, self.price
                else:
                    self.sell = want - have, self.price
            else:
                self.take_profit = have - want, self.price

        def before(self):
            if self.fresh() and self.symbol == "BTC-USDT":
                eq[int(self.time) // DAY] = self.portfolio_value

        def should_cancel_entry(self) -> bool:
            return True

    ex = "Binance Perpetual Futures"
    a, b = int(days[0]) * DAY, (int(days[-1]) + 1) * DAY
    candles = {f"{ex}-{s}-USDT": {"exchange": ex, "symbol": f"{s}-USDT", "candles": (x := z[s])[(x[:, 0] >= a) & (x[:, 0] < b)]} for s in ("BTC", "ETH")}
    r = research.backtest({"starting_balance": 1_000_000, "fee": COST, "type": "futures", "futures_leverage": 2, "futures_leverage_mode": "cross", "exchange": ex, "warm_up_candles": 0},
                          [{"exchange": ex, "strategy": Swarm, "symbol": f"{s}-USDT", "timeframe": "1h"} for s in ("BTC", "ETH")], [], candles, fast_mode=True)
    k = np.array(sorted(eq))
    v = np.array([eq[i] for i in k])
    jr = dict(zip(k[:-1].tolist(), (v[1:] / v[:-1] - 1).tolist()))
    x = np.array([(jr[d], m) for d, m in zip(days.tolist(), z["mine"].tolist()) if d in jr])
    s = lambda y: {"sharpe": round(float(y.mean() / y.std() * 365**0.5), 2), "totale": round(float(np.prod(1 + y) - 1), 4)}
    res = {"jesse": s(x[:, 0]), "desk": s(x[:, 1]), "corr": round(float(np.corrcoef(x.T)[0, 1]), 4), "days": len(x), "trades": int(r["metrics"].get("total", 0)), "fee": round(float(r["metrics"].get("fee", 0)), 0)}
    old = json.loads(OUT.read_text()) if OUT.exists() else {}
    OUT.write_text(json.dumps(old | {"swarm_jesse": res}))
    print(f"comitato su {res['days']} giorni di candele da un minuto: Jesse {res['jesse']}, desk {res['desk']}, correlazione {res['corr']}, {res['trades']} operazioni, {orders[0]} ribilanci")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--export", action="store_true")
    export() if ap.parse_args().export else run()
