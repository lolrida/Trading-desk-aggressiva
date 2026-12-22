"""Walk-forward: i parametri si scelgono solo sul passato, il giudizio si dà solo sul futuro."""
from __future__ import annotations

import numpy as np

from .stats import sharpe

DAY = 86_400_000


def to_daily(ts: np.ndarray, r: np.ndarray, days: np.ndarray) -> np.ndarray:
    """Somma i rendimenti per giorno UTC di decisione."""
    d = (ts // DAY).astype(np.int64)
    i = np.searchsorted(days, d)
    return np.bincount(i, weights=r, minlength=len(days))[:len(days)]


def walk_forward(R: np.ndarray, days: np.ndarray, *, train: int = 365, test: int = 90, embargo: int = 3,
                 pick: int = 3) -> dict:
    """R: [varianti, giorni] di rendimenti netti. Ogni `test` giorni tiene la media delle `pick` varianti
    migliori per Sharpe sul training. L'embargo evita che posizioni aperte in training tocchino il test."""
    V, T = R.shape
    oos, chosen = np.full(T, np.nan), []
    for s in range(train + embargo, T, test):
        a, b = s - embargo - train, s - embargo
        tr = R[:, a:b]
        sd = tr.std(1, ddof=1)
        sh = np.where(sd > 0, tr.mean(1) / np.where(sd > 0, sd, 1), -9)
        best = np.argsort(-sh)[:pick]
        e = min(T, s + test)
        oos[s:e] = R[best, s:e].mean(0)
        chosen.append({"day": int(days[s]), "best": best.tolist(), "train_sharpe": round(float(sh[best].mean() * 365**0.5), 2),
                       "test_sharpe": round(sharpe(oos[s:e], 365), 2)})
    ok = np.isfinite(oos)
    return {"oos": oos[ok], "days": days[ok], "chosen": chosen}


def vol_target(r: np.ndarray, target: float = 0.25, win: int = 45, cap: float = 3.0, ppy: int = 365) -> tuple[np.ndarray, np.ndarray]:
    """Leva decisa solo con la volatilità realizzata fino al giorno prima. Costi e funding scalano con la leva."""
    r = np.asarray(r, float)
    lev = np.zeros(len(r))
    for i in range(win, len(r)):
        s = r[i - win:i].std(ddof=1) * ppy**0.5
        lev[i] = min(cap, target / s) if s > 0 else 0.0
    return r * lev, lev
