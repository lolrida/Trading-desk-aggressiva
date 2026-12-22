"""Gli agenti sanno qualcosa? Una sola prova per agente, con segno e finestre decisi prima.

    python -m desk.swarm.study

Decisione a mezzanotte UTC con dati già pubblici, esecuzione alle 01:00, costi 6 bps per lato e funding vero. La posizione è
il punteggio (-1..+1) su BTC ed ETH in parti uguali. Un agente passa se guadagna in entrambe le metà della storia e se il
suo Sharpe supera quello che il migliore di tanti agenti inutili avrebbe per fortuna.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from ..research.factory import hurdle
from ..research.stats import max_dd, psr, sharpe
from .agents import AGENTS, Ctx, committee
from .sources import JOBS, derive, load

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "var/research/swarm.json"
COST = 6e-4
MIN_SR = 0.5


def market() -> tuple[np.ndarray, dict, dict, dict]:
    """(giorni, prezzo di esecuzione all'01:00, funding del giorno, serie degli agenti). Prezzi e funding pagati sono dei perpetual di Binance, dal 2020."""
    E, F = {}, {}
    raw = derive({k: load(k) for k in JOBS})
    parts = [np.load(ROOT / f"data/lab/{f}.npz", allow_pickle=True) for f in ("holdout", "search")]
    ts = np.concatenate([p["ts"] for p in parts])                                     # apertura della barra oraria
    at = {int(t): i for i, t in enumerate(ts // 3_600_000)}
    d = ts // 86_400_000
    days = np.arange(d[0] + 1, d[-1])
    for a in ("BTC", "ETH"):
        col = [list(p["sym"]).index(a + "USDT") for p in parts]
        o, f = (np.concatenate([p[k][:, j] for p, j in zip(parts, col)]).astype(float) for k in ("o", "fund"))
        E[a] = np.array([o[i] if (i := at.get(int(k) * 24 + 1)) is not None else np.nan for k in days])
        cf = np.concatenate([[0.0], np.cumsum(np.nan_to_num(f))])
        F[a] = np.array([cf[at.get(int(k) * 24, 0)] - cf[at.get(int(k) * 24 - 24, 0)] for k in days])       # maturato nelle 24 ore prima di mezzanotte
        k = f"fund_{a.lower()}"
        hl0 = min(raw[k], default=10**9)                                              # prima che Hyperliquid esistesse valgono i tassi di Binance
        raw[k] = {int(x) - 1: float(y) for x, y in zip(days, F[a]) if x - 1 < hl0} | raw[k]
    return days, E, F, raw


def pnl(w: np.ndarray, px: np.ndarray, fund: np.ndarray) -> np.ndarray:
    """Rendimento giornaliero netto: la posizione decisa al giorno i vive dall'01:00 di i all'01:00 di i+1."""
    w = np.nan_to_num(w)
    r = np.append(px[1:] / px[:-1] - 1, 0.0)
    f = np.append(fund[1:], 0.0)
    return np.nan_to_num(w * (r - f)) - np.abs(np.diff(w, prepend=0.0)) * COST


def main() -> None:
    days, E, F, raw = market()
    c = Ctx(days, raw)
    S, com = committee(c)
    S["comitato"] = com
    P = {a: c.series(f"px_{a.lower()}") for a in E}
    mom = {a: np.append(np.full(28, np.nan), np.sign(P[a][28:] / P[a][:-28] - 1)) for a in P}
    tr = 0.5 * (pnl(mom["BTC"], E["BTC"], F["BTC"]) + pnl(mom["ETH"], E["ETH"], F["ETH"]))
    bh = 0.5 * (pnl(np.ones(len(days)), E["BTC"], F["BTC"]) + pnl(np.ones(len(days)), E["ETH"], F["ETH"]))
    cut = 19723                                            # 1 gennaio 2024
    res = {}
    print(f"{len(days)} giorni; prima metà 2020-2023, seconda 2024-2026. BTC+ETH fermi: {sharpe(bh[days < cut], 365):+.2f} e {sharpe(bh[days >= cut], 365):+.2f}")
    print(f"{'agente':18s} {'giorni':>6s} {'Sh 1a':>6s} {'Sh 2a':>6s} {'tot':>6s} {'+costi':>6s} {'DD':>5s} {'corr trend':>10s} {'corr BTC':>8s} {'prob':>5s}  esito")
    for k, s in S.items():
        on = np.isfinite(s["BTC"]) & np.isfinite(s["ETH"])
        i0 = int(np.argmax(on))
        g = 0.5 * (pnl(s["BTC"], E["BTC"], F["BTC"]) + pnl(s["ETH"], E["ETH"], F["ETH"]))
        turn = 0.5 * sum(np.abs(np.diff(np.nan_to_num(s[a]), prepend=0.0)) for a in s)
        m = np.arange(len(days)) >= i0
        a, b = m & (days < cut), m & (days >= cut)
        sa, sb, st = sharpe(g[a], 365), sharpe(g[b], 365), sharpe(g[m], 365)
        stress = sharpe((g - turn * COST)[m], 365)
        pr = psr(g[m], hurdle(len(AGENTS) + 1, int(m.sum())))
        ok = min(sa, sb) > 0 and st >= MIN_SR and pr >= 0.5
        ct, cb = (float(np.corrcoef(g[m], y[m])[0, 1]) for y in (tr, bh))
        res[k] = {"sr_a": sa, "sr_b": sb, "sr": st, "stress": stress, "psr": pr, "corr_trend": ct, "corr_btc": cb, "days": int(m.sum()), "ok": bool(ok)}
        print(f"{k:18s} {m.sum():6d} {sa:+6.2f} {sb:+6.2f} {st:+6.2f} {stress:+6.2f} {max_dd(g[m]):5.0%} {ct:+10.2f} {cb:+8.2f} {pr:5.2f}  {'PASSA' if ok else 'no'}")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
