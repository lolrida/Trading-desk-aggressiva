"""Statistiche che cercano di smentire la strategia, non di venderla."""
from __future__ import annotations

import math

import numpy as np
from scipy import stats as sst

EULER = 0.5772156649015329


def sharpe(r: np.ndarray, ppy: float) -> float:
    r = np.asarray(r, float)
    s = r.std(ddof=1) if len(r) > 1 else 0.0
    return float(r.mean() / s * math.sqrt(ppy)) if s > 0 else 0.0


def max_dd(r: np.ndarray) -> float:
    """Drawdown massimo della curva composta (numero positivo)."""
    c = np.cumprod(1 + np.asarray(r, float))
    p = np.maximum.accumulate(np.concatenate([[1.0], c]))[1:]
    return float((1 - c / p).max()) if len(c) else 0.0


def psr(r: np.ndarray, sr_bench: float = 0.0) -> float:
    """Probabilità che lo Sharpe per periodo superi `sr_bench`, corretta per asimmetria e code (Bailey, López de Prado)."""
    r = np.asarray(r, float)
    n = len(r)
    if n < 10 or r.std() == 0:
        return 0.0
    sr = r.mean() / r.std(ddof=1)
    g3, g4 = sst.skew(r), sst.kurtosis(r, fisher=False)
    den = math.sqrt(max(1e-12, 1 - g3 * sr + (g4 - 1) / 4 * sr * sr))
    return float(sst.norm.cdf((sr - sr_bench) * math.sqrt(n - 1) / den))


def dsr(r: np.ndarray, trial_sr: np.ndarray) -> float:
    """Deflated Sharpe Ratio: PSR contro il massimo atteso per puro caso da N tentativi.

    trial_sr: Sharpe PER PERIODO di tutte le varianti provate, comprese quelle scartate.
    """
    t = np.asarray(trial_sr, float)
    t = t[np.isfinite(t)]
    n = max(2, len(t))
    v = t.std(ddof=1) if len(t) > 1 else 0.0
    sr0 = v * ((1 - EULER) * sst.norm.ppf(1 - 1 / n) + EULER * sst.norm.ppf(1 - 1 / (n * math.e)))
    return psr(r, sr0)


def block_bootstrap(r: np.ndarray, n: int = 2000, block: int = 20, seed: int = 7) -> np.ndarray:
    """Bootstrap stazionario (Politis, Romano): conserva autocorrelazione e grappoli di volatilità."""
    r = np.asarray(r, float)
    T, rng = len(r), np.random.default_rng(seed)
    idx = np.empty((n, T), dtype=np.int64)
    idx[:, 0] = rng.integers(0, T, n)
    new = rng.random((n, T)) < 1 / block
    jump = rng.integers(0, T, (n, T))
    for t in range(1, T):
        idx[:, t] = np.where(new[:, t], jump[:, t], (idx[:, t - 1] + 1) % T)
    return r[idx]


def monte_carlo(r: np.ndarray, ppy: float, n: int = 2000, block: int = 20, seed: int = 7) -> dict:
    s = block_bootstrap(r, n, block, seed)
    sd = s.std(axis=1, ddof=1)
    sh = np.where(sd > 0, s.mean(axis=1) / np.where(sd > 0, sd, 1) * math.sqrt(ppy), 0)
    c = np.cumprod(1 + s, axis=1)
    pk = np.maximum.accumulate(np.concatenate([np.ones((n, 1)), c], axis=1), axis=1)[:, 1:]
    dd = (1 - c / pk).max(axis=1)
    return {"sharpe_p05": float(np.quantile(sh, 0.05)), "sharpe_p50": float(np.median(sh)),
            "p_loss": float((c[:, -1] < 1).mean()), "dd_p50": float(np.median(dd)), "dd_p95": float(np.quantile(dd, 0.95)),
            "dd_p99": float(np.quantile(dd, 0.99))}


def summary(r: np.ndarray, ppy: float, turnover: np.ndarray | None = None) -> dict:
    r = np.asarray(r, float)
    yrs = len(r) / ppy
    tot = float(np.prod(1 + r))
    out = {"periods": len(r), "years": round(yrs, 2), "sharpe": round(sharpe(r, ppy), 3),
           "ann_ret": round(float(r.mean() * ppy), 4), "ann_vol": round(float(r.std(ddof=1) * math.sqrt(ppy)), 4) if len(r) > 1 else 0.0,
           "cagr": round(tot ** (1 / yrs) - 1, 4) if yrs > 0 and tot > 0 else -1.0, "max_dd": round(max_dd(r), 4),
           "hit": round(float((r > 0).mean()), 3), "t": round(sharpe(r, 1) * math.sqrt(len(r)), 2)}
    if turnover is not None and np.sum(turnover) > 0:
        # edge netto per dollaro scambiato: è questo che deve battere l'errore sui costi
        out["net_bps_per_turnover"] = round(float(r.sum() / np.sum(turnover) * 1e4), 3)
        out["turnover_per_day"] = round(float(np.mean(turnover) * ppy / 365), 3)
    return out
