"""Backtest di portafoglio su panel orario crypto, senza survivorship bias e senza look-ahead.

Convenzione temporale, valida per ogni strategia:
  - il segnale al tempo t usa barre fino alla CHIUSURA di t compresa;
  - l'ordine si esegue all'APERTURA di t+1, più costi;
  - la posizione rende da open[t+1] a open[t'+1], dove t' è il ribilanciamento successivo.
L'universo a ogni t sono i primi N per volume medio degli ultimi 30 giorni, delistati compresi.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import polars as pl

ROOT = Path(__file__).resolve().parents[2]
H = 3_600_000
# perp su azioni, indici e metalli quotati da Binance dal dicembre 2025: non sono crypto
TRADFI_START = 1_764_547_200_000   # 2025-12-01


@dataclass
class Costs:
    """Costo per lato in frazione del nozionale: fee + mezzo spread + impatto, per fascia di liquidità."""
    fee: float = 4.5e-4                                       # taker base Hyperliquid
    slip: tuple = ((2, 1.0e-4), (10, 2.5e-4), (30, 5.0e-4), (999, 9.0e-4))
    mult: float = 1.0                                         # stress: moltiplica solo lo slippage

    def per_side(self, rank: np.ndarray) -> np.ndarray:
        out = np.full(rank.shape, self.fee + self.slip[-1][1] * self.mult)
        for lim, s in reversed(self.slip):
            out = np.where(rank < lim, self.fee + s * self.mult, out)
        return out


@dataclass
class Panel:
    ts: np.ndarray
    sym: list[str]
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    qv: np.ndarray
    tb: np.ndarray                 # quota di volume taker in acquisto
    fund: np.ndarray               # tasso pagato all'ora t (zero altrove)
    alive: np.ndarray              # la barra esiste e ha scambi
    adv: np.ndarray                # volume medio giornaliero a 30 giorni, solo passato

    @staticmethod
    def load(path: Path = ROOT / "data/binance", exclude: set[str] = frozenset()) -> Panel:
        k = pl.read_parquet(path / "um_1h.parquet").filter(~pl.col("symbol").is_in(list(exclude)))
        f = pl.read_parquet(path / "um_funding.parquet") if (path / "um_funding.parquet").exists() else None
        sym = sorted(k["symbol"].unique().to_list())
        t0, t1 = k["ts"].min(), k["ts"].max()
        T, N = (t1 - t0) // H + 1, len(sym)
        si = {s: i for i, s in enumerate(sym)}
        row = ((k["ts"].to_numpy() - t0) // H).astype(np.int64)
        col = k["symbol"].replace_strict(si, return_dtype=pl.Int64).to_numpy()

        def mat(name):
            m = np.full((T, N), np.nan)
            m[row, col] = k[name].to_numpy()
            return m
        o, h, lo, c, qv, tq = (mat(x) for x in ("open", "high", "low", "close", "quote_volume", "taker_quote"))
        alive = np.nan_to_num(qv) > 0
        # dopo il delisting il prezzo resta l'ultimo scambiato: chi era dentro si tiene la perdita
        c = ffill(np.where(alive, c, np.nan))
        o = np.where(alive, o, c)
        h, lo = np.where(alive, h, c), np.where(alive, lo, c)
        fund = np.zeros((T, N))
        if f is not None:
            f = f.filter(pl.col("symbol").is_in(sym))
            r = np.round((f["ts"].to_numpy() - t0) / H).astype(np.int64)
            cc = f["symbol"].replace_strict(si, return_dtype=pl.Int64).to_numpy()
            ok = (r >= 0) & (r < T)
            fund[r[ok], cc[ok]] = np.nan_to_num(f["funding"].to_numpy()[ok])
        v = np.nan_to_num(qv)
        cs = np.vstack([np.zeros((1, N)), np.cumsum(v, axis=0)])
        w = 720
        adv = np.full((T, N), np.nan)
        adv[w - 1:] = (cs[w:] - cs[:-w]) / 30
        tb = np.where(v > 0, np.nan_to_num(tq) / np.where(v > 0, v, 1), 0.5)
        return Panel(np.arange(T) * H + t0, sym, o, h, lo, c, v, tb, fund, alive, adv)

    def universe(self, t: np.ndarray, top: int, min_age: int = 24 * 45) -> tuple[np.ndarray, np.ndarray]:
        """(maschera, rango per liquidità) ai tempi t. Richiede scambi in tutte le ultime 24 ore e storia minima."""
        first = np.where(self.alive.any(0), self.alive.argmax(0), 10**9)
        live = np.stack([self.alive[max(0, i - 23):i + 1].all(0) for i in t])
        ok = live & (t[:, None] - first[None] >= min_age) & np.isfinite(self.adv[t])
        a = np.where(ok, self.adv[t], -1.0)
        rk = np.argsort(np.argsort(-a, axis=1), axis=1)
        return ok & (rk < top), rk


def ffill(x: np.ndarray) -> np.ndarray:
    idx = np.where(np.isfinite(x), np.arange(len(x))[:, None], 0)
    np.maximum.accumulate(idx, axis=0, out=idx)
    return np.take_along_axis(x, idx, axis=0)


def simulate(p: Panel, t: np.ndarray, W: np.ndarray, rank: np.ndarray, cost: Costs, *, lag: int = 1) -> dict:
    """W[k] = pesi decisi al tempo t[k]. Ritorna rendimenti netti per periodo e scomposizione."""
    e = t + lag                                     # barra di esecuzione
    keep = e < len(p.ts) - 1
    t, e, W, rank = t[keep], e[keep], np.nan_to_num(W[keep]), rank[keep]
    px = p.o[e]
    nxt = np.vstack([px[1:], p.c[-1:]])
    r = np.nan_to_num(nxt / px - 1)
    cf = np.vstack([np.zeros((1, p.fund.shape[1])), np.cumsum(p.fund, axis=0)])
    end = np.append(e[1:], len(p.ts) - 1)
    # il funding all'ora h spetta a chi è in posizione allo scoccare di h: entrati all'apertura di e, si paga da e+1
    fund = cf[end + 1] - cf[e + 1]
    gross = (W * r).sum(1)
    fpay = (W * fund).sum(1)
    drift = W * (1 + r) / (1 + gross - fpay)[:, None]
    prev = np.vstack([np.zeros((1, W.shape[1])), drift[:-1]])
    tr = np.abs(W - prev)
    c = (tr * cost.per_side(rank)).sum(1)
    c[-1] += (np.abs(drift[-1]) * cost.per_side(rank[-1:])[0]).sum()   # chiusura finale
    return {"t": p.ts[t], "net": gross - fpay - c, "gross": gross, "funding": -fpay, "cost": c, "turnover": tr.sum(1)}
