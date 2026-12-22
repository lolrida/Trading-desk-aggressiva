"""Ricerca di microstruttura sul nastro registrato: cosa predice il prezzo nei prossimi 10-300 secondi, netto costi.

    python -m desk.research.micro            # una riga per strumento e orizzonte, più il totale

Regole: la decisione a t usa solo quote arrivate entro t; si entra e si esce al book che si trova `LAT` secondi dopo,
pagando spread e fee taker. Si addestra sulla prima parte del nastro e si misura solo sull'ultima.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
import yaml

from .tape import Grid, coins, trades

ROOT = Path(__file__).resolve().parents[2]
LAT = 0.5
LEAD = ["BTC", "ETH", "xyz:SP500", "xyz:XYZ100", "xyz:NVDA", "xyz:GOLD", "xyz:EUR", "xyz:CL"]


def fees() -> dict[str, float]:
    """Fee taker effettive salvate dal nodo o dal downloader; quelle dei dex in growth mode sono 0,9 bps."""
    f = ROOT / "var/signals/fees.json"
    return {k: v[0] for k, v in json.loads(f.read_text()).items()} if f.exists() else {}


def lagret(m: np.ndarray, k: int) -> np.ndarray:
    out = np.zeros_like(m)
    out[k:] = 1e4 * (m[k:] / m[:-k] - 1)
    return out


def ewm(x: np.ndarray, hl: float) -> np.ndarray:
    a = 1 - 0.5 ** (1 / hl)
    out = np.empty_like(x)
    s = np.zeros(x.shape[1])
    for i in range(len(x)):
        s = s + a * (x[i] - s)
        out[i] = s
    return out


def flow(g: Grid, hl: float) -> np.ndarray:
    """Sbilanciamento dei trade: nozionale compratore meno venditore, normalizzato, memoria esponenziale."""
    n = len(g.t)
    buy, tot = np.zeros((n, len(g.names))), np.zeros((n, len(g.names)))
    for j, c in enumerate(g.names):
        d = trades(c)
        if d is None or not len(d):
            continue
        i = np.searchsorted(g.t, d["t"].to_numpy(), side="left")           # il trade entra nella griglia al passo successivo
        ok = i < n
        s = np.where(d["aggressor_side"].cast(str).str.to_uppercase().str.contains("BUY").to_numpy(), 1.0, -1.0)
        v = (d["price"] * d["size"]).to_numpy()
        np.add.at(buy[:, j], i[ok], (s * v)[ok])
        np.add.at(tot[:, j], i[ok], v[ok])
    return ewm(buy, hl) / (ewm(tot, hl) + 1e-9)


def features(g: Grid) -> tuple[list[str], list[np.ndarray]]:
    k = lambda s: max(1, int(round(s / g.step)))
    imb = (g.bs - g.az) / (g.bs + g.az)
    F = {"imb": imb, "imb_10s": ewm(np.nan_to_num(imb), k(10)), "flow_10s": flow(g, k(10)), "flow_60s": flow(g, k(60))}
    for s in (1, 5, 30, 300):
        F[f"r{s}"] = lagret(g.mid, k(s))
    sp = 1e4 * (g.ask - g.bid) / g.mid
    F["micro"] = imb * sp / 2
    for ln in LEAD:
        if ln in g.names:
            j = g.j(ln)
            for s in (1, 5, 30):
                x = lagret(g.mid[:, j:j + 1], k(s))
                F[f"{ln}_r{s}"] = np.repeat(x, len(g.names), 1)
    return list(F), list(F.values())


def fit_ridge(X: np.ndarray, y: np.ndarray, lam: float) -> np.ndarray:
    A = X.T @ X + lam * len(y) * np.eye(X.shape[1])
    return np.linalg.solve(A, X.T @ y)


def evaluate(g: Grid, tk: dict[str, float], hs=(10, 60, 300), lam=0.02, split=0.6, thr=(0.0, 1.0)) -> list[dict]:
    names, F = features(g)
    L = max(1, int(round(LAT / g.step)))
    n = len(g.t)
    cut = int(n * split)
    warm = int(300 / g.step)
    out = []
    for h in hs:
        H = int(h / g.step)
        fut = np.full(g.mid.shape, np.nan)
        fut[:n - L - H] = 1e4 * (g.mid[L + H:] / g.mid[L:n - H] - 1)
        for j, c in enumerate(g.names):
            X = np.stack([f[:, j] for f in F], 1)
            X = np.nan_to_num(X)
            tr = np.arange(warm, cut - L - H)
            te = np.arange(cut, n - L - H)
            tr = tr[np.isfinite(fut[tr, j])]
            te = te[np.isfinite(fut[te, j])]
            if len(tr) < 800 or len(te) < 400:
                continue
            mu, sd = X[tr].mean(0), X[tr].std(0) + 1e-9
            Z = np.clip((X - mu) / sd, -5, 5)
            ym = fut[tr, j].mean()
            w = fit_ridge(Z[tr], np.clip(fut[tr, j] - ym, -50, 50), lam)
            p = Z @ w                                         # senza la deriva media: non si scommette sul trend del campione
            fee = tk.get(c, 4.5e-4) * 1e4
            hsp = 5e3 * (g.ask[:, j] - g.bid[:, j]) / g.mid[:, j]
            ic = np.corrcoef(p[te], fut[te, j])[0, 1] if p[te].std() > 0 else 0.0
            for q in thr:
                pnl, i = [], cut
                while i < n - L - H:
                    if abs(p[i]) > 2 * fee + 2 * hsp[i] + q:
                        d = 1 if p[i] > 0 else -1
                        a, b = i + L, i + L + H
                        pin = g.ask[a, j] if d > 0 else g.bid[a, j]
                        pout = g.bid[b, j] if d > 0 else g.ask[b, j]
                        pnl.append(d * 1e4 * (pout / pin - 1) - 2 * fee)
                        i = b
                    else:
                        i += 1
                out.append({"coin": c, "h": h, "q": q, "ic": float(ic), "n": len(pnl), "net": float(np.mean(pnl)) if pnl else 0.0,
                            "sum": float(np.sum(pnl)), "pnl": pnl, "cost": 2 * fee + 2 * float(np.nanmedian(hsp)), "w": dict(zip(names, w.round(3)))})
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--step", type=float, default=0.5)
    a = ap.parse_args()
    t0 = time.time()
    u = yaml.safe_load((ROOT / "config/universe.yaml").read_text())["hyperliquid"]
    main_set = [c for v in u.values() for c in v if c in coins()]
    g = Grid(main_set, a.step)
    r = evaluate(g, fees())
    print(f"{len(g.t) * g.step / 60:.0f} minuti, {len(g.names)} strumenti, {time.time() - t0:.0f}s")
    for h in (10, 60, 300):
        x = [z for z in r if z["h"] == h and z["q"] == 0]
        print(f"orizzonte {h}s: IC medio fuori campione {np.mean([z['ic'] for z in x]):+.3f} | " + " ".join(f"{z['coin'].split(':')[-1]}:{z['ic']:+.2f}" for z in sorted(x, key=lambda z: -z['ic'])[:12]))
        for q in (0.0, 1.0):
            y = [z for z in r if z["h"] == h and z["q"] == q]
            p = np.concatenate([z["pnl"] for z in y]) if any(z["n"] for z in y) else np.array([])
            if len(p) > 5:
                print(f"   margine {q:g} bps: {len(p)} operazioni, netto {p.mean():+.2f} bps, t {p.mean() / p.std() * len(p) ** .5:+.1f}")


if __name__ == "__main__":
    main()
