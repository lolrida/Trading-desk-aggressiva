"""Rimbalzo dopo i crolli: l'unica famiglia dello sweep a 5 minuti rimasta positiva in entrambe le metà del 2023-26.

Storia delle prove, per intero, perché i numeri vanno letti con questa in mente:
  1. Sweep: 345 combinazioni, tutte bocciate. L'RSI estremo era la meno peggio, scelta guardando tutto il 2023-26.
  2. Regola fissata prima di provarla sul 2020-22 (compra i crolli E vende le salite, 13 monete di oggi): Sharpe 1,02.
  3. Guardando quel risultato ho tenuto solo gli acquisti (1,29): scelta fatta DOPO aver visto i dati, quindi non è una prova.
  4. Difetto: le 13 monete sono quelle grandi oggi. Per chi compra i crolli mancano proprio i casi peggiori (LUNA, FTT).
  5. Questa prova, con regola e soglia scritte prima di vedere l'esito:

  monete    = a inizio mese le 13 col volume medio più alto nei 30 giorni prima, fra tutti i perpetual di allora, anche poi spariti
  segnale   = media di cinque varianti vicine: RSI a 56 candele da 5 minuti sotto 25, 20, 15 e RSI a 28 candele sotto 15 e 10.
              Solo acquisti; si esce quando l'RSI ripassa 50
  quantità  = decisa quando cambia il segnale e poi ferma: mai comprare ancora solo perché il prezzo scende
  costi     = 5,5 bps per lato su BTC ed ETH, 7 sulle altre, funding vero; poi 50 bps per lato, come in un crollo vero
  Resta in paper solo se lo Sharpe netto è almeno 0,7 sia nel 2020-22 sia nel 2023-26, e almeno 0,3 a 50 bps per lato.

    python -m desk.research.crash
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import polars as pl

from ..core.limits import DESK_LIMITS
from ..data.binance_vision import fetch_bars
from ..data.net import Net
from .families import TRADFI
from .stats import max_dd, psr, sharpe
from .sweep5m import Coin

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "data/binance_pit/5m"
VAR = [("rsi", 56, 25), ("rsi", 56, 20), ("rsi", 56, 15), ("rsi", 28, 15), ("rsi", 28, 10)]
TOP = 13
SPLIT = pd.Timestamp("2023-01-01")
DAY = 86_400_000


def universe() -> dict[str, list[str]]:
    """Mese -> monete, scelte solo con i 30 giorni prima dell'inizio del mese."""
    a = pl.scan_parquet(ROOT / "data/binance_holdout/um_1h.parquet").select("symbol", (pl.col("ts") // DAY * DAY).alias("ts"), "quote_volume")
    b = pl.scan_parquet(ROOT / "data/binance/um_1d.parquet").select("symbol", "ts", "quote_volume")
    d = pl.concat([a, b]).group_by("symbol", "ts").agg(pl.col("quote_volume").sum()).filter(~pl.col("symbol").is_in(list(TRADFI))).collect()
    out = {}
    for m in pd.date_range("2020-02-01", "2026-11-01", freq="MS"):
        t = int(m.timestamp() * 1000)
        w = d.filter((pl.col("ts") >= t - 30 * DAY) & (pl.col("ts") < t)).group_by("symbol").agg(pl.col("quote_volume").sum(), pl.len().alias("n"))
        out[f"{m:%Y-%m}"] = w.filter(pl.col("n") >= 28).sort("quote_volume", descending=True)["symbol"].head(TOP).to_list()
    return out


def position(d: pl.DataFrame, both: bool = False) -> tuple[Coin, np.ndarray]:
    x = Coin(d.sort("ts"), None)
    P = np.mean([np.nan_to_num(x.pos(g)) for g in VAR], axis=0)
    P[:288 * 7] = 0.0                                          # la prima settimana l'RSI si sta ancora assestando
    return x, P if both else np.maximum(P, 0.0)


def pnl(x: Coin, P: np.ndarray, cost: float, fund: pl.DataFrame | None = None, fixed: bool = True) -> pd.Series:
    """Guadagno per giorno su capitale 1."""
    return pd.Series(bars(x, P, cost, fund, fixed)[0], x.ix.normalize()).groupby(level=0).sum()


def bars(x: Coin, P: np.ndarray, cost: float, fund: pl.DataFrame | None = None, fixed: bool = True) -> tuple[np.ndarray, np.ndarray]:
    """(guadagno, esposizione) per candela, su capitale 1. Deciso alla chiusura della candela, eseguito all'apertura della successiva."""
    px = np.append(x.o[1:], x.c[-1])
    n = len(px)
    start = np.flatnonzero(np.diff(P, prepend=0.0) != 0)       # candele in cui cambia il segnale
    seg = np.zeros(n, int)
    seg[start] = start
    seg = np.maximum.accumulate(seg)
    q = P / (px[seg] if fixed else px)                         # quantità: ferma fra un cambio e l'altro, oppure (vecchio modo) esposizione costante
    move = np.append(np.diff(px), 0.0)
    trade = np.abs(np.diff(q, prepend=0.0)) * px
    if P[-1] != 0:
        trade[-1] += abs(q[-1]) * px[-1]                       # sparita dal listino con la posizione aperta: chiusa all'ultimo prezzo
    r = q * move - trade * cost
    if fund is not None and len(fund):
        i = np.searchsorted(x.ix.values.astype("datetime64[ms]").astype(np.int64) + 300_000, fund["ts"].to_numpy(), side="right") - 1
        ok = (i >= 0) & (i < n)
        np.add.at(r, i[ok], -(q[i[ok]] * px[i[ok]]) * fund["funding"].to_numpy()[ok])
    return r, np.abs(q) * px


def stopped(r: np.ndarray, e: np.ndarray, size: float, limit: float = DESK_LIMITS.max_strategy_daily_loss, cost: float = 20e-4) -> tuple[np.ndarray, int]:
    """Guadagno per giorno col limite di perdita di giornata del desk, che nella prova qui sopra non c'è, e quante volte scatta.

    r, e: giorni x candele, a taglia 1. Il limite chiude al prezzo della candela in cui si tocca; se il giorno dopo il segnale c'è ancora si ricompra."""
    c = size * np.cumsum(r, axis=1)
    out, hit = c[:, -1].copy(), np.flatnonzero((c <= -limit).any(axis=1))
    for d in hit:
        j = int((c[d] <= -limit).argmax())
        out[d] = c[d, j] - size * e[d, j] * cost
    for d in hit[hit + 1 < len(e)]:
        out[d + 1] -= size * e[d + 1, 0] * cost if e[d + 1, 0] > 0 else 0.0
    return out, len(hit)


def portfolio(U: dict[str, list[str]], F: dict) -> tuple[pd.DatetimeIndex, np.ndarray, np.ndarray]:
    """(giorni, guadagno, esposizione) di tutte le monete insieme, candela per candela a taglia 1, dalle candele già scaricate."""
    days = pd.date_range("2020-02-01", "2026-11-30")
    size, n, t0 = {m: len(v) for m, v in U.items()}, len(days) * 288, pd.Timestamp(days[0])
    r, e = np.zeros(n), np.zeros(n)
    for s in sorted({s for v in U.values() for s in v}):
        f = CACHE / f"{s}.parquet"
        if not f.exists():
            continue
        x, P = position(pl.read_parquet(f))
        ym = pd.Series(x.ix.strftime("%Y-%m"))
        Q = np.where(ym.isin([m for m, v in U.items() if s in v]), P, 0.0) / ym.map(size).fillna(TOP).to_numpy()
        a, b = bars(x, Q, 5.5e-4 if s in ("BTCUSDT", "ETHUSDT") else 7e-4, F.get(s))
        i = np.asarray((x.ix - t0) // pd.Timedelta("5min"))
        ok = (i >= 0) & (i < n)
        np.add.at(r, i[ok], a[ok])
        np.add.at(e, i[ok], b[ok])
    return days, r.reshape(-1, 288), e.reshape(-1, 288)


def sizes(days: pd.DatetimeIndex, r: np.ndarray, e: np.ndarray) -> dict[float, tuple[float, float, int]]:
    """Per ogni taglia: rendimento annuo e calo massimo col limite del desk, e quante volte scatta."""
    out = {}
    for k in (0.1, 0.2, 0.3, 0.5, 1.0, 2.0):
        y, n = stopped(r, e, k)
        out[k] = (float(y.mean() * 365), float(max_dd(y)), n)
        print(f"  {k:.1f} volte il capitale: {out[k][0]:+6.1%} l'anno, calo {out[k][1]:4.0%}, giorno peggiore {y.min():+.1%}, limite scattato {n} giorni (senza limite {k * r.sum() / len(r) * 365:+.1%})")
    low = np.cumsum(r, axis=1).min()
    print(f"  la taglia più grande che non l'avrebbe mai fatto scattare: {-DESK_LIMITS.max_strategy_daily_loss / low:.2f}")
    return out


def funding() -> dict[str, pl.DataFrame]:
    f = pl.concat([pl.read_parquet(ROOT / p) for p in ("data/binance_holdout/um_funding.parquet", "data/binance/um_funding.parquet")]).unique(["symbol", "ts"]).sort("ts")
    return {k[0]: v for k, v in f.partition_by("symbol", as_dict=True).items()}


async def download(need: dict[str, set[str]]) -> list[str]:
    CACHE.mkdir(parents=True, exist_ok=True)
    gate, bad = asyncio.Semaphore(6), []
    async with Net(24) as net:
        async def one(s: str, ms: set[str]) -> None:
            if (CACHE / f"{s}.parquet").exists():
                return
            async with gate:
                try:
                    d = await fetch_bars(net, s, "5m", sorted(ms))
                    d.select("ts", "open", "high", "low", "close", "quote_volume", "symbol").write_parquet(CACHE / f"{s}.parquet")
                except Exception as e:
                    bad.append(f"{s} {type(e).__name__}")
        await asyncio.gather(*(one(s, m) for s, m in need.items()))
    return bad


def main() -> None:
    U = universe()
    need: dict[str, set[str]] = {}
    for m, ss in U.items():
        for s in ss:
            need.setdefault(s, set()).update({m, f"{pd.Timestamp(m) - pd.offsets.MonthBegin(1):%Y-%m}"})
    print(f"{len(U)} mesi, {len(need)} monete diverse entrate fra le prime {TOP}", flush=True)
    bad = asyncio.run(download(need))
    if bad:
        print("non scaricate:", bad)
    F, runs, single = funding(), {}, {}
    size = {m: len(v) for m, v in U.items()}
    modes = {"compra i crolli": {}, "costi doppi": {"mult": 2.0}, "50 bps per lato": {"flat": 50e-4}, "100 bps per lato": {"flat": 100e-4}, "ordine 10 minuti dopo": {"lag": 2},
             "compra ancora mentre scende": {"fixed": False}, "compra e vende (regola 2)": {"both": True}}
    for s in need:
        f = CACHE / f"{s}.parquet"
        if not f.exists():
            continue
        d = pl.read_parquet(f)
        X = {b: position(d, b) for b in (False, True)}
        on = {m for m, v in U.items() if s in v}
        ym = X[False][0].ix.strftime("%Y-%m").to_numpy()
        inside, w = np.isin(ym, list(on)), pd.Series(ym).map(size).fillna(TOP).to_numpy()
        base = 5.5e-4 if s in ("BTCUSDT", "ETHUSDT") else 7e-4
        for k, o in modes.items():
            x, P = X[o.get("both", False)]
            Q = np.where(inside, P, 0.0) / w
            if o.get("lag"):
                Q = np.concatenate([np.zeros(o["lag"]), Q[:-o["lag"]]])
            r = pnl(x, Q, o.get("flat", base * o.get("mult", 1.0)), F.get(s), o.get("fixed", True))
            runs.setdefault(k, {})[s] = r
        single[s] = (float(runs["compra i crolli"][s].sum()), int((np.diff((np.where(inside, X[False][1], 0) > 0).astype(int)) > 0).sum()))
    idx = pd.date_range("2020-02-01", "2026-11-30")
    res = {}
    print(f"\n{'':28s} {'2020-22':>24s} {'2023-26':>24s}")
    for k, v in runs.items():
        q = pd.concat(v, axis=1).sum(axis=1).reindex(idx, fill_value=0.0)
        cell = []
        for g in (q[q.index < SPLIT], q[q.index >= SPLIT]):
            z = g.to_numpy()
            cell.append({"sharpe": round(sharpe(z, 365), 2), "ann": round(float(z.mean() * 365), 3), "dd": round(float(max_dd(z)), 3), "peggiore": round(float(z.min()), 3), "prob": round(float(psr(z)), 3)})
        res[k] = cell
        print(f"{k:28s} " + " ".join(f"{c['sharpe']:+.2f} {c['ann']:+6.1%} DD {c['dd']:4.0%}" for c in cell))
        if k == "compra i crolli":
            base_q = q
    w = sorted(single.items(), key=lambda t: t[1][0])
    print("\ncol limite di perdita di giornata del desk, per taglia:")
    lim = sizes(*portfolio(U, F))
    print("\npeggiori monete:", ", ".join(f"{s[:-4]} {v:+.1%} ({n} ingressi)" for s, (v, n) in w[:8]))
    print("migliori monete:", ", ".join(f"{s[:-4]} {v:+.1%} ({n})" for s, (v, n) in w[::-1][:6]))
    o = base_q.sort_values()
    print("giorni peggiori:", ", ".join(f"{d:%F} {v:+.1%}" for d, v in o.head(5).items()))
    print("giorni migliori:", ", ".join(f"{d:%F} {v:+.1%}" for d, v in o[::-1].head(5).items()), f"= {o[::-1].head(5).sum() / base_q.sum():.0%} del guadagno")
    print("per anno:", {int(y): f"{g.sum():+.1%}" for y, g in base_q.groupby(base_q.index.year)})
    a, b = res["compra i crolli"], res["50 bps per lato"]
    ok = all(c["sharpe"] >= 0.7 for c in a) and all(c["sharpe"] >= 0.3 for c in b)
    (ROOT / "var/research/crash.json").write_text(json.dumps({"prova": "monete scelte mese per mese, delistate comprese", "monete": len(need), "righe": res, "taglie": lim, "ok": ok, "monete_peggiori": w[:8]}, indent=1))
    print("\nPASSA" if ok else "\nNON PASSA")


if __name__ == "__main__":
    sys.exit(main())
