"""Legge il nastro registrato (quote, trade, funding) e lo allinea su una griglia, senza guardare avanti.

La griglia usa l'ora di ARRIVO del dato su questa macchina: al secondo t c'è solo ciò che era già arrivato.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import polars as pl

ROOT = Path(__file__).resolve().parents[2]
TAPES = (ROOT / "var/tape", ROOT / "var/tape2")


def iid(coin: str) -> str:
    return coin if coin.endswith(".HYPERLIQUID") else f"{coin}-USD-PERP.HYPERLIQUID"


def _scan(kind: str, coin: str, since: float = 0.0) -> pl.DataFrame | None:
    out = []
    for t in TAPES:
        for f in sorted((t / "catalog/data" / kind / iid(coin)).glob("*.parquet")):
            out.append(pl.read_parquet(f))
    if not out:
        return None
    d = pl.concat(out)
    d = d.with_columns([pl.col(c).cast(pl.Float64) for c, ty in zip(d.columns, d.dtypes) if ty.is_decimal()])
    d = d.with_columns((pl.col("ts_init").dt.epoch("ns") / 1e9).alias("t"), (pl.col("ts_event").dt.epoch("ns") / 1e9).alias("te")).drop("ts_init", "ts_event")
    return d.filter(pl.col("t") >= since).unique().sort("t", maintain_order=True)


def quotes(coin: str, since: float = 0.0) -> pl.DataFrame | None:
    return _scan("quotes", coin, since)


def trades(coin: str, since: float = 0.0) -> pl.DataFrame | None:
    return _scan("trades", coin, since)


def coins() -> list[str]:
    s = set()
    for t in TAPES:
        p = t / "catalog/data/quotes"
        if p.exists():
            s |= {x.name.split("-USD-PERP")[0] for x in p.iterdir()}
    return sorted(s)


class Grid:
    """Matrici [tempo, strumento] a passo fisso. `age` = secondi dall'ultima quota arrivata."""

    def __init__(self, names: list[str], step: float = 0.5, since: float = 0.0, max_gap: float = 120.0):
        q = {n: quotes(n, since) for n in names}
        self.names = [n for n in names if q[n] is not None and len(q[n]) > 50]
        t0 = max(q[n]["t"][0] for n in self.names)
        t1 = min(q[n]["t"][-1] for n in self.names)
        self.t = np.arange(np.ceil(t0), t1, step)
        self.step = step
        k = (len(self.t), len(self.names))
        self.bid, self.ask, self.bs, self.az, self.age = (np.full(k, np.nan) for _ in range(5))
        for j, n in enumerate(self.names):
            d = q[n]
            ts = d["t"].to_numpy()
            i = np.searchsorted(ts, self.t, side="right") - 1
            for m, c in ((self.bid, "bid_price"), (self.ask, "ask_price"), (self.bs, "bid_size"), (self.az, "ask_size")):
                m[:, j] = d[c].to_numpy()[i]
            self.age[:, j] = self.t - ts[i]
        self.mid = (self.bid + self.ask) / 2
        # un buco del registratore: nessuno strumento aggiornato da troppo tempo
        self.ok = self.age.min(1) < max_gap if len(self.names) else np.array([])

    def j(self, n: str) -> int:
        return self.names.index(n)
