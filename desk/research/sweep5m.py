"""Sweep massiccio con vectorbt: strategie intraday su 8 perpetual crypto, candele da 5 minuti, 2023-2026.

    python -m desk.research.sweep5m

Sette famiglie, tutte le combinazioni decise prima. Segnale alla chiusura della candela, ordine all'apertura della successiva,
fee taker più mezzo spread. Ogni combinazione ha gli stessi parametri su tutte le monete: scegliere la moneta migliore
sarebbe un modo per ingannarsi. Le migliori si scelgono sul periodo fino a marzo 2025 e si giudicano solo su quello dopo.
"""
from __future__ import annotations

import gc
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd
import polars as pl

from .factory import hurdle
from .stats import psr, sharpe

ROOT = Path(__file__).resolve().parents[2]
COINS = {"BTC": 5.5e-4, "ETH": 5.5e-4, "SOL": 6e-4, "XRP": 6.5e-4, "DOGE": 7e-4, "BNB": 6.5e-4, "HYPE": 7e-4, "ZEC": 8e-4}      # costo per lato
CUT = pd.Timestamp("2025-04-01")
DAY = 288


def grid() -> list[tuple]:
    g = [("donchian", n, x) for n in (24, 48, 96, 144, 288, 576, 1152) for x in (2, 4)]
    g += [("ema", a, b) for a in (6, 12, 24, 48, 96) for b in (48, 96, 192, 288, 576, 1152) if b >= 2 * a]
    g += [("zrev", n, z, e) for n in (12, 24, 48, 96, 288) for z in (1.5, 2, 2.5, 3, 4) for e in (0.0, 0.5)]
    g += [("rsi", n, k) for n in (7, 14, 28, 56) for k in (30, 25, 20, 15, 10)]
    g += [("shock", k, x, h, d) for k in (1, 3, 12) for x in (2, 3, 4) for h in (6, 12, 48, 144) for d in (1, -1)]
    g += [("hour", h, n, d) for h in range(24) for n in (12, 48) for d in (1, -1)]
    g += [("lead", k, x, h) for k in (1, 3, 6, 12) for x in (1.5, 2, 3) for h in (1, 3, 6, 12)]
    g += [("squeeze", n, q, h) for n in (48, 144, 288) for q in (0.1, 0.2) for h in (12, 48, 144)]
    return g


def ema(x: np.ndarray, n: int) -> np.ndarray:
    return pd.Series(x).ewm(span=n, adjust=False, min_periods=n).mean().to_numpy()


def hold(sig: np.ndarray, h: int) -> np.ndarray:
    """Posizione = ultimo segnale non nullo delle ultime h barre."""
    i = np.where(sig != 0, np.arange(len(sig)), -10**9)
    i = np.maximum.accumulate(i)
    ok = np.arange(len(sig)) - i < h
    return np.where(ok, sig[np.maximum(i, 0)], 0.0)


def latch(on: np.ndarray, off: np.ndarray) -> np.ndarray:
    """on = +1/-1 dove si entra, off = si esce. L'ingresso vince sull'uscita."""
    x = np.where(on != 0, on, np.where(off, 0.0, np.nan))
    return np.nan_to_num(pd.Series(x).ffill().to_numpy())


class Coin:
    def __init__(self, d: pl.DataFrame, btc: Coin | None) -> None:
        self.o, self.h, self.l, self.c, v = (d[k].to_numpy() for k in ("open", "high", "low", "close", "quote_volume"))
        self.ix = pd.to_datetime(d["ts"].to_numpy(), unit="ms")
        self.lr = np.diff(np.log(self.c), prepend=np.log(self.c[0]))
        self.sd = pd.Series(self.lr).rolling(DAY).std().to_numpy()
        self.v = v / np.maximum(pd.Series(v).rolling(DAY).mean().to_numpy(), 1)
        self.hour = self.ix.hour.to_numpy() * 12 + self.ix.minute.to_numpy() // 5
        self.btc = btc
        self.memo: dict = {}

    def roll(self, k: str, n: int, f: str) -> np.ndarray:
        key = (k, n, f)
        if key not in self.memo:
            self.memo[key] = getattr(pd.Series(getattr(self, k)).rolling(n), f)().to_numpy()
        return self.memo[key]

    def pos(self, g: tuple) -> np.ndarray:
        c, name = self.c, g[0]
        with np.errstate(all="ignore"):
            if name == "donchian":
                n, m = g[1], g[1] // g[2]
                hi, lo = np.roll(self.roll("h", n, "max"), 1), np.roll(self.roll("l", n, "min"), 1)
                xh, xl = np.roll(self.roll("h", m, "max"), 1), np.roll(self.roll("l", m, "min"), 1)
                a = latch(np.where(c > hi, 1.0, 0.0), c < xl)
                b = latch(np.where(c < lo, 1.0, 0.0), c > xh)
                return a - b
            if name == "ema":
                return np.nan_to_num(np.sign(ema(c, g[1]) - ema(c, g[2])))
            if name == "zrev":
                z = (c - self.roll("c", g[1], "mean")) / self.roll("c", g[1], "std")
                return latch(np.where(z < -g[2], 1.0, 0.0), z > -g[3]) - latch(np.where(z > g[2], 1.0, 0.0), z < g[3])
            if name == "rsi":
                u = pd.Series(np.maximum(self.lr, 0)).ewm(alpha=1 / g[1], adjust=False).mean().to_numpy()
                d = pd.Series(np.maximum(-self.lr, 0)).ewm(alpha=1 / g[1], adjust=False).mean().to_numpy()
                r = 100 * u / np.maximum(u + d, 1e-12)
                return latch(np.where(r < g[2], 1.0, 0.0), r > 50) - latch(np.where(r > 100 - g[2], 1.0, 0.0), r < 50)
            if name == "shock":
                r = pd.Series(self.lr).rolling(g[1]).sum().to_numpy() / (self.sd * g[1] ** 0.5)
                return g[4] * hold(np.where((np.abs(r) > g[2]) & (self.v > 3), np.sign(r), 0.0), g[3])
            if name == "hour":
                return np.where((self.hour - g[1] * 12) % DAY < g[2], float(g[3]), 0.0)
            if name == "lead":
                b = self.btc or self
                rb = pd.Series(b.lr, b.ix).rolling(g[1]).sum() / (pd.Series(b.sd, b.ix) * g[1] ** 0.5)
                rb = rb.reindex(self.ix).to_numpy()
                ra = pd.Series(self.lr).rolling(g[1]).sum().to_numpy() / (self.sd * g[1] ** 0.5)
                return hold(np.where((np.abs(rb) > g[2]) & (np.abs(ra) < 0.5 * np.abs(rb)), np.sign(rb), 0.0), g[3]) if self.btc else np.zeros(len(c))
            w = self.roll("c", g[1], "std") / self.roll("c", g[1], "mean")
            q = pd.Series(w).rolling(DAY * 7).quantile(g[2]).to_numpy()
            hi, lo = np.roll(self.roll("h", g[1], "max"), 1), np.roll(self.roll("l", g[1], "min"), 1)
            tight = np.roll(w, 1) < np.roll(q, 1)
            return hold(np.where(tight & (c > hi), 1.0, np.where(tight & (c < lo), -1.0, 0.0)), g[3])


def main() -> None:
    import vectorbt as vbt
    G, t0 = grid(), time.time()
    names = ["_".join(map(str, g)) for g in G]
    R: dict[str, pd.DataFrame] = {}
    stat = {n: [0, 0.0] for n in names}                          # giri completi, somma dei rendimenti lordi
    btc = None
    for s, cost in COINS.items():
        x = Coin(pl.read_parquet(ROOT / f"data/binance/{s}USDT_5m.parquet").sort("ts"), btc)
        btc = btc or x
        nxt = np.append(x.o[1:], x.c[-1])
        day = x.ix.normalize()
        out = []
        for a in range(0, len(G), 24):
            P = np.stack([np.nan_to_num(x.pos(g)) for g in G[a:a + 24]], 1)
            P[:DAY * 7] = 0.0
            ch = np.vstack([P[:1] != 0, P[1:] != P[:-1]])
            pf = vbt.Portfolio.from_orders(pd.DataFrame(np.repeat(x.c[:, None], P.shape[1], 1), x.ix), np.where(ch, P, np.nan), size_type="targetpercent", price=nxt[:, None], fees=cost,
                                           init_cash=1e5, freq="5min")
            v = pf.value()
            d = v.groupby(day).last()
            out.append((d / d.shift(1).fillna(1e5) - 1).set_axis(names[a:a + 24], axis=1))
            tr = np.abs(np.diff(P, axis=0, prepend=0.0)).sum(0)
            gross = (P[:-1] * (nxt[1:] / nxt[:-1] - 1)[:, None]).sum(0)
            for n, u, w in zip(names[a:a + 24], tr, gross):
                stat[n][0] += u
                stat[n][1] += w
        R[s] = pd.concat(out, axis=1)
        x.memo.clear()
        del out
        gc.collect()
        print(f"{s}: {len(G)} combinazioni in {time.time() - t0:.0f}s", flush=True)
    D = sum(r.reindex(R["BTC"].index).fillna(0.0) for r in R.values()) / len(R)
    A, B = D[D.index < CUT], D[D.index >= CUT]
    sa, sb = (pd.Series({k: sharpe(z[k].to_numpy(), 365) for k in z}) for z in (A, B))
    sa, sb = sa.fillna(0), sb.fillna(0)
    top = sa.sort_values(ascending=False).index[:10]
    H = hurdle(len(G), len(A))
    print(f"\n{len(G)} combinazioni x {len(R)} monete = {len(G) * len(R):,} backtest da {len(D)} giorni in {time.time() - t0:.0f}s")
    print(f"Sharpe netto positivo: {np.mean(sa > 0):.0%} fino a marzo 2025, {np.mean(sb > 0):.0%} dopo; asticella per {len(G)} tentativi {H * 365**0.5:.2f}; correlazione fra le due metà {sa.corr(sb):+.2f}")
    print(f"{'migliori sulla prima metà':26s} {'Sh 1a':>6s} {'Sh 2a':>6s} {'lordo bps/lato':>14s} {'prob':>5s}")
    res = {}
    for k in top:
        p = psr(A[k].to_numpy(), H)
        g = stat[k][1] / max(stat[k][0], 1) * 1e4
        res[k] = {"a": round(sa[k], 2), "b": round(sb[k], 2), "bps": round(g, 2), "psr": round(p, 3), "ok": bool(p > 0.9 and sb[k] > 0.5)}
        print(f"{k:26s} {sa[k]:+6.2f} {sb[k]:+6.2f} {g:+14.2f} {p:5.2f}  {'PASSA' if res[k]['ok'] else 'no'}")
    fam = {f: [n for n in names if n.split("_")[0] == f] for f in dict.fromkeys(g[0] for g in G)}
    print("\nguadagno lordo medio per lato, in bps (il costo è 5,5-8):", ", ".join(f"{f} {sum(stat[n][1] for n in v) / max(sum(stat[n][0] for n in v), 1) * 1e4:+.2f}" for f, v in fam.items()))
    (ROOT / "var/research/sweep5m.json").write_text(json.dumps({"n": len(G) * len(R), "pos_a": float(np.mean(sa > 0)), "pos_b": float(np.mean(sb > 0)), "corr": float(sa.corr(sb)), "top": res}, indent=1))


if __name__ == "__main__":
    main()
