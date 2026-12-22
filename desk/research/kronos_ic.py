"""Kronos vede qualcosa che i prezzi semplici non dicono? Prova fissata prima di guardare i risultati.

    python -m desk.research.kronos_ic

Kronos è stato addestrato su dati fino a metà 2025: giudicarlo su quegli anni sarebbe barare. Si impara a leggere i suoi stati
interni (regressione ridge) fino al 31 agosto 2025 e si giudica SOLO dal 1° settembre 2025 al 30 novembre 2026.
  bersaglio   rendimento dall'apertura successiva, a 1, 4 e 24 ore, diviso la volatilità e al netto della media delle 16 monete
  confronto   la stessa regressione su otto grandezze semplici (rendimenti, volatilità, volume, posizione)
  portafoglio neutrale, peso proporzionale alla previsione, tranche sovrapposte, commissioni e slippage per fascia di liquidità
Passa se a costi base lo Sharpe netto supera 0,8 e il t dell'IC supera 3.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .panel import Costs
from .stats import sharpe

ROOT = Path(__file__).resolve().parents[2]
H = 3_600_000
HORS = (1, 4, 24)
ALPHAS = (1e2, 1e3, 1e4, 1e5, 1e6)


def ms(s: str) -> int:
    return int(np.datetime64(s).astype("datetime64[ms]").astype(np.int64))


def ridge(X: np.ndarray, Y: np.ndarray, fit: np.ndarray, val: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, list]:
    """Una ridge per orizzonte; la penalità si sceglie sull'ultima parte dell'addestramento, mai sulla prova."""
    mu, sd = np.zeros(X.shape[1]), np.zeros(X.shape[1])
    f = np.where(fit)[0]
    for a in range(0, len(f), 50_000):
        x = X[f[a:a + 50_000]].astype(np.float64)
        mu += x.sum(0)
        sd += (x * x).sum(0)
    mu /= len(f)
    sd = np.sqrt(np.maximum(sd / len(f) - mu**2, 1e-8))

    def gram(rows):
        A, B = np.zeros((X.shape[1],) * 2), np.zeros((X.shape[1], Y.shape[1]))
        for a in range(0, len(rows), 50_000):
            i = rows[a:a + 50_000]
            x = ((X[i].astype(np.float32) - mu) / sd).astype(np.float64)
            A += x.T @ x
            B += x.T @ np.nan_to_num(Y[i])
        return A, B
    A, B = gram(f)
    v = np.where(val)[0]
    xv = (X[v].astype(np.float32) - mu) / sd
    I, W, pick = np.eye(len(A)), np.zeros_like(B), []
    best = [-9.0] * Y.shape[1]
    for al in ALPHAS:
        w = np.linalg.solve(A + al * I, B)
        p = xv @ w
        for k in range(Y.shape[1]):
            c = np.corrcoef(p[:, k], np.nan_to_num(Y[v, k]))[0, 1]
            if c > best[k]:
                best[k], W[:, k] = c, w[:, k]
                pick = [*pick[:k], al, *pick[k + 1:]]
    return mu, sd, W, pick


def main() -> None:
    z = np.load(ROOT / "data/lab/search.npz")
    ts, o, c, qv, hi, lo, rk = (z[k].astype(np.float64) if k not in ("ts", "rk") else z[k] for k in ("ts", "o", "c", "qv", "h", "l", "rk"))
    T, N = c.shape
    fs = [np.load(ROOT / f"data/kronos/feat_1h.{i}.npz") for i in (0, 1)]
    X = np.concatenate([f["h"] for f in fs])
    t, j, zero = (np.concatenate([f[k] for f in fs]) for k in ("t", "j", "zero"))
    with np.errstate(all="ignore"):
        lr = np.nan_to_num(np.diff(np.log(c), axis=0, prepend=np.nan))
    c1, c2, cv = np.cumsum(lr, 0), np.cumsum(lr**2, 0), np.cumsum(np.nan_to_num(qv), 0)
    S = lambda x, L: x[t, j] - x[t - L, j]
    vol = np.sqrt(np.maximum(S(c2, 168) / 168, 1e-8))
    Y = np.full((len(t), len(HORS)), np.nan)
    for k, h in enumerate(HORS):
        ok = t + 1 + h < T
        Y[ok, k] = (o[t[ok] + 1 + h, j[ok]] / o[t[ok] + 1, j[ok]] - 1) / (vol[ok] * h**0.5)
    Y = np.clip(Y, -6, 6)

    def neutral(y):
        n = np.bincount(t, np.isfinite(y).astype(float), T)
        m = np.bincount(t, np.nan_to_num(y), T) / np.maximum(n, 1)
        return y - m[t]
    Y = np.stack([neutral(Y[:, k]) for k in range(len(HORS))], 1)
    base = np.stack([*(S(c1, L) / (vol * L**0.5) for L in (1, 4, 24, 72, 168)), np.sqrt(np.maximum(S(c2, 24) / 24, 1e-9)) / vol,
                     np.log(np.maximum(S(cv, 24) / 24, 1)) - np.log(np.maximum(S(cv, 168) / 168, 1)), (c[t, j] - lo[t, j]) / np.maximum(hi[t, j] - lo[t, j], 1e-12)], 1)
    tm = ts[t]
    fit, val, te = tm < ms("2025-05-01") - 48 * H, (tm >= ms("2025-05-01")) & (tm < ms("2025-09-01") - 48 * H), tm >= ms("2025-09-01")
    print(f"{len(t):,} letture; addestramento {fit.sum():,}, scelta penalità {val.sum():,}, prova {te.sum():,}", flush=True)
    i = np.where(te)[0]
    out = {}
    P = {}
    for name, F in (("kronos", X), ("semplici", base)):
        mu, sd, W, pick = ridge(F, Y, fit, val)
        P[name] = np.concatenate([((F[i[a:a + 50_000]].astype(np.float32) - mu) / sd) @ W for a in range(0, len(i), 50_000)])
        out[name] = {"penalita": pick}
    P["zero"] = np.repeat((zero[i] / vol[i])[:, None], len(HORS), 1)
    out["zero"] = {}
    tt, jj = t[i], j[i]
    ut, inv = np.unique(tt, return_inverse=True)
    cost = Costs()
    side = cost.per_side(rk[tt, jj].astype(int))
    day = ts[ut] // 86_400_000
    print(f"{'modello':10s} {'ore':>3s} {'IC':>7s} {'t':>6s} {'Sh lordo':>8s} {'Sh netto':>8s} {'bps lordi/giro':>14s} {'costo':>6s}")
    for name, p in P.items():
        for k, h in enumerate(HORS):
            q = p[:, k] - (np.bincount(inv, np.nan_to_num(p[:, k])) / np.bincount(inv))[inv]
            y = np.nan_to_num(Y[i, k])
            sxy, sx, sy = np.bincount(inv, q * y), np.bincount(inv, q * q), np.bincount(inv, y * y)
            ic = sxy / np.sqrt(np.maximum(sx * sy, 1e-18))
            g = np.array([ic[day == d].mean() for d in np.unique(day)])               # un voto al giorno: le ore dello stesso giorno non sono indipendenti
            tstat = float(g.mean() / g.std() * len(g) ** 0.5)
            w = q / vol[i]
            w /= np.maximum(np.bincount(inv, np.abs(w)), 1e-12)[inv]
            Wm = np.zeros((len(ut), N))
            Wm[inv, jj] = w
            cum = np.vstack([np.zeros((1, N)), np.cumsum(Wm, 0)])
            a = np.arange(1, len(ut) + 1)
            Wm = (cum[a] - cum[np.maximum(a - h, 0)]) / h
            Cs = np.full((len(ut), N), cost.fee + cost.slip[2][1])
            Cs[inv, jj] = side
            r1 = np.nan_to_num(np.where(ut[:, None] + 2 < T, o[np.minimum(ut + 2, T - 1)] / o[np.minimum(ut + 1, T - 1)] - 1, 0.0))
            gross = (Wm * r1).sum(1)
            tr = np.abs(np.diff(Wm, axis=0, prepend=0.0))
            c_ = (tr * Cs).sum(1)
            dg, dn = (np.bincount(np.unique(day, return_inverse=True)[1], x) for x in (gross, gross - c_))
            e = {"ic": round(float(g.mean()), 4), "t": round(tstat, 2), "sh_lordo": round(sharpe(dg, 365), 2), "sh_netto": round(sharpe(dn, 365), 2),
                 "bps": round(float(gross.sum() / tr.sum() * 1e4), 2), "costo_bps": round(float(c_.sum() / tr.sum() * 1e4), 2)}
            out[name][f"{h}h"] = e
            print(f"{name:10s} {h:3d} {e['ic']:+7.4f} {e['t']:+6.2f} {e['sh_lordo']:+8.2f} {e['sh_netto']:+8.2f} {e['bps']:+14.2f} {e['costo_bps']:6.2f}", flush=True)
    ok = [f"{h}h" for h in HORS if out["kronos"][f"{h}h"]["sh_netto"] > 0.8 and out["kronos"][f"{h}h"]["t"] > 3]
    out["passa"] = ok
    (ROOT / "var/research/kronos.json").write_text(json.dumps(out, indent=1))
    print("KRONOS PASSA a " + ", ".join(ok) if ok else "KRONOS NON PASSA: quello che vede non paga i costi")


if __name__ == "__main__":
    main()
