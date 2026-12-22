"""Le scale "BTC sopra K" di Polymarket contro un modello a volatilità implicita/realizzata.

Il modello si sceglie sulla prima metà del campione (log-loss), il P&L si misura solo sulla seconda.
Errori standard raggruppati per giorno di scadenza: undici strike e quattro monete dello stesso giorno sono una sola scommessa.

    python -m desk.research.ladders
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import polars as pl
from scipy.special import ndtr

ROOT = Path(__file__).resolve().parents[2]
YEAR = 365.25 * 86400


def load() -> pl.DataFrame:
    m = pl.read_parquet(ROOT / "data/poly/ladder_markets.parquet")
    h = pl.read_parquet(ROOT / "data/poly/ladder_hist.parquet").join(m, on="slug")
    bars = []
    for a in ("btc", "eth", "sol", "xrp"):
        s = f"{a.upper()}USDT"
        old = pl.read_parquet(ROOT / f"data/binance/{s}_5m.parquet").select("ts", "close")
        new = pl.read_parquet(ROOT / "data/poly/recent_5m.parquet").filter(pl.col("symbol") == s).select("ts", "close")
        b = pl.concat([old, new]).unique("ts").sort("ts").filter(pl.col("ts") > (m["end"].min() - 40 * 86400) * 1000)
        r2 = (pl.col("close").log().diff() ** 2)
        b = b.with_columns(pl.lit(a).alias("asset"), ((pl.col("ts") // 1000) + 300).alias("t"),            # la barra è nota solo alla chiusura
                           *[(r2.ewm_mean(half_life=hl * 288) * 288 * 365.25).sqrt().alias(f"rv{hl}") for hl in (1, 5, 20)])
        bars.append(b.select("asset", "t", pl.col("close").alias("s"), "rv1", "rv5", "rv20"))
    b = pl.concat(bars).sort("t")
    dv = pl.read_parquet(ROOT / "data/poly/dvol.parquet").with_columns(((pl.col("ts") // 1000) + 3600).alias("t"), pl.col("dvol") / 100).select("asset", "t", "dvol").sort("t")
    h = h.sort("t").join_asof(b, on="t", by="asset", tolerance=900).join_asof(dv, on="t", by="asset", tolerance=7200)
    # SOL e XRP non hanno un indice implicito: si scala quello di ETH col rapporto delle volatilità realizzate
    e = h.filter(pl.col("asset") == "eth").select("t", pl.col("dvol").alias("dv_e"), pl.col("rv20").alias("rv_e")).unique("t").sort("t")
    h = h.join_asof(e, on="t", tolerance=7200).with_columns(pl.when(pl.col("dvol").is_null()).then(pl.col("dv_e") * pl.col("rv20") / pl.col("rv_e")).otherwise(pl.col("dvol")).alias("iv"))
    return h.with_columns((pl.col("end") - pl.col("t")).alias("tau")).drop_nulls(["s", "iv", "rv1"]).filter(pl.col("tau") > 600)


def prob(h: pl.DataFrame, sig: np.ndarray) -> np.ndarray:
    s, k, tau = h["s"].to_numpy(), h["k"].to_numpy(), h["tau"].to_numpy() / YEAR
    v = sig * np.sqrt(tau)
    return ndtr((np.log(s / k) - v * v / 2) / v)


def ll(p, u):
    p = np.clip(p, 0.003, 0.997)
    return -(u * np.log(p) + (1 - u) * np.log(1 - p))


def cluster_t(x: np.ndarray, g: np.ndarray) -> float:
    u, i = np.unique(g, return_inverse=True)
    mu = x.mean()
    s = np.bincount(i, weights=x - mu)
    return float(mu / (np.sqrt((s * s).sum()) / len(x))) if len(u) > 5 else float("nan")


def trades(h: pl.DataFrame, q: np.ndarray, thr: float, hs: float, lo: float, hi: float) -> pl.DataFrame:
    """Un ingresso per mercato, alla prima occasione, tenuto fino alla risoluzione. Prezzo = mid + mezzo spread, più fee."""
    p, r = h["p"].to_numpy(), h["rate"].to_numpy()
    ya, na = p + hs, 1 - p + hs
    ey, en = q - ya - r * ya * (1 - ya), (1 - q) - na - r * na * (1 - na)
    side = np.where(ey > en, 1, -1)
    d = h.with_columns(pl.Series("edge", np.maximum(ey, en)), pl.Series("side", side), pl.Series("px", np.where(side > 0, ya, na)))
    d = d.filter((pl.col("edge") > thr) & (pl.col("tau") > lo) & (pl.col("tau") <= hi) & (pl.col("px") > 0.03) & (pl.col("px") < 0.97))
    d = d.sort("t").group_by("slug", maintain_order=True).first()
    win = pl.when(pl.col("side") > 0).then(pl.col("up")).otherwise(1 - pl.col("up"))
    return d.with_columns((win - pl.col("px") - pl.col("rate") * pl.col("px") * (1 - pl.col("px"))).alias("pnl"), (pl.col("end") // 86400).alias("day"))


def main() -> None:
    h = load()
    cut = h["end"].quantile(0.5)
    A, B = h.filter(pl.col("end") < cut), h.filter(pl.col("end") >= cut)
    print(f"{len(h):,} osservazioni, {h['slug'].n_unique()} mercati, {(h['end'] // 86400).n_unique()} scadenze")
    cand = {"DVOL": lambda d: d["iv"].to_numpy(), "rv1": lambda d: d["rv1"].to_numpy(), "rv5": lambda d: d["rv5"].to_numpy(), "rv20": lambda d: d["rv20"].to_numpy(),
            "media DVOL/rv5": lambda d: np.sqrt((d["iv"].to_numpy() ** 2 + d["rv5"].to_numpy() ** 2) / 2), "media DVOL/rv1": lambda d: np.sqrt((d["iv"].to_numpy() ** 2 + d["rv1"].to_numpy() ** 2) / 2)}
    H = 3600
    for lab, lo, hi in (("<6h", 600, 6 * H), ("6-24h", 6 * H, 24 * H), ("1-3g", 24 * H, 72 * H), ("3-7g", 72 * H, 168 * H)):
        a = A.filter((pl.col("tau") > lo) & (pl.col("tau") <= hi) & (pl.col("p") > 0.02) & (pl.col("p") < 0.98))
        u = a["up"].to_numpy()
        base = ll(a["p"].to_numpy(), u)
        print(f"{lab:6s} n={len(a):6d} log-loss mercato {base.mean():.4f} | " + " ".join(f"{n} {ll(prob(a, f(a)), u).mean():.4f}" for n, f in cand.items()))
    best = {}
    for lab, lo, hi in (("<24h", 600, 24 * H), ("1-7g", 24 * H, 168 * H)):
        a = A.filter((pl.col("tau") > lo) & (pl.col("tau") <= hi) & (pl.col("p") > 0.02) & (pl.col("p") < 0.98))
        best[lab] = min(cand, key=lambda n: ll(prob(a, cand[n](a)), a["up"].to_numpy()).mean())
        f = cand[best[lab]]
        print(f"\n{lab}: modello scelto sulla prima metà: {best[lab]}")
        for hs in (0.01, 0.02):
            for thr in (0.02, 0.04, 0.07):
                o = []
                for nm, d in (("1a", A), ("2a", B)):
                    t = trades(d, prob(d, f(d)), thr, hs, lo, hi)
                    if len(t) < 20:
                        o.append(f"{nm} pochi ({len(t)})")
                        continue
                    x = t["pnl"].to_numpy()
                    o.append(f"{nm} metà n={len(t):4d} P&L {x.mean() * 100:+.2f}c/quota, resa {x.sum() / t['px'].sum():+.1%} (t {cluster_t(x, t['day'].to_numpy()):+.1f})")
                print(f"   mezzo spread {hs * 100:.0f}c soglia {thr * 100:.0f}c: " + " | ".join(o))


if __name__ == "__main__":
    main()
