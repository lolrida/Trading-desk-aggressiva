"""Arbitraggio di funding tra dex HIP-3: stesso sottostante, long dove il funding è più basso, short dove è più alto.

    python -m desk.research.funding_arb

Convenzioni contro il look-ahead: il funding pagato all'ora t è noto a t, la decisione presa a t si esegue alla
CHIUSURA della barra t (un'ora dopo) e incassa solo i funding successivi. Costi per lato e per gamba: fee taker + metà
dello spread d'impatto misurato oggi, moltiplicati per `mult` nello scenario di stress.
"""
from __future__ import annotations

import itertools
import json
from pathlib import Path

import numpy as np
import polars as pl

ROOT = Path(__file__).resolve().parents[2]
H = 3_600_000


def load():
    f = pl.read_parquet(ROOT / "data/hl/pairs_funding.parquet").with_columns((pl.col("ts") // H * H).alias("ts"))
    c = pl.read_parquet(ROOT / "data/hl/pairs_1h.parquet")
    m = json.loads((ROOT / "data/hl/pairs_meta.json").read_text())
    t0, t1 = max(f["ts"].min(), c["ts"].min()), min(f["ts"].max(), c["ts"].max())
    ts = np.arange(t0, t1 + H, H)
    F, C = {}, {}
    for (k,), g in f.group_by("coin"):
        x = np.full(len(ts), np.nan)
        i = ((g["ts"].to_numpy() - t0) // H).astype(int)
        ok = (i >= 0) & (i < len(ts))
        x[i[ok]] = g["rate"].to_numpy()[ok]
        F[k] = x
    for (k,), g in c.group_by("coin"):
        x = np.full(len(ts), np.nan)
        i = ((g["ts"].to_numpy() - t0) // H).astype(int)
        ok = (i >= 0) & (i < len(ts))
        x[i[ok]] = g["c"].to_numpy()[ok]
        for j in range(1, len(x)):
            if not np.isfinite(x[j]):
                x[j] = x[j - 1]
        C[k] = x
    return ts, F, C, m


def ema(x: np.ndarray, hl: float) -> np.ndarray:
    """Media esponenziale che salta i buchi; vale nan finché non ha visto almeno una emivita di dati."""
    a = 1 - 0.5 ** (1 / hl)
    out, s, n = np.full(len(x), np.nan), np.nan, 0
    for i, v in enumerate(x):
        if np.isfinite(v):
            s = v if not np.isfinite(s) else s + a * (v - s)
            n += 1
        if n >= hl:
            out[i] = s
    return out


def same(x: np.ndarray, y: np.ndarray) -> bool:
    """Due strumenti hanno lo stesso sottostante solo se i rendimenti a 8 ore si muovono insieme."""
    a, b = (np.diff(np.log(z[::8])) for z in (x, y))
    ok = np.isfinite(a) & np.isfinite(b)
    return ok.sum() > 30 and np.corrcoef(a[ok], b[ok])[0, 1] > 0.8


def run(ts, F, C, m, *, hl: float, enter: float, leave: float = 0.3, mult: float = 1.0, gap_max: float = 0.02):
    """P&L orario per coppia, per dollaro di nozionale su ciascuna gamba. enter = differenziale annuo minimo per aprire."""
    out, trades = {}, []
    for g, coins in m["groups"].items():
        a, b = coins[:2]
        if a not in F or b not in F or a not in C or b not in C:
            continue
        r = F[b] - F[a]                                   # funding incassato stando long a / short b
        s = ema(r, hl) * 24 * 365
        lr = np.diff(np.log(C[a]), prepend=np.nan) - np.diff(np.log(C[b]), prepend=np.nan)
        cost = mult * sum(m["mk"][x]["taker"] + m["mk"][x]["impact"] / 2 for x in (a, b))     # per lato, entrambe le gambe
        lvl = np.log(C[a] / C[b])
        if not same(C[a], C[b]):                          # stesso ticker, sottostanti diversi (STX: Stacks contro Seagate)
            continue
        base = ema(lvl, 72)
        pos, pnl, ent = 0, np.zeros(len(ts)), 0
        for i in range(1, len(ts)):
            # posizione decisa a i-1 ed eseguita alla chiusura della barra i-1: prende il ritorno e il funding dell'ora i
            if pos:
                x = pos * (np.nan_to_num(lr[i]) + np.nan_to_num(r[i]))
                pnl[i] += x
            want = pos
            if np.isfinite(s[i]):
                # non si entra se il rapporto dei prezzi è anomalo: spesso è uno split o un book vuoto
                sane = np.isfinite(base[i]) and abs(lvl[i] - base[i]) < gap_max
                if pos == 0 and abs(s[i]) > enter and sane:
                    want = 1 if s[i] > 0 else -1
                elif pos and (s[i] * pos < leave * enter):
                    want = 0
            if want != pos:
                pnl[i] -= cost * abs(want - pos)
                if pos:
                    trades.append((g, ent, i, pos, float(pnl[ent:i + 1].sum())))
                if want:
                    ent = i
                pos = want
        if pos:
            pnl[-1] -= cost
            trades.append((g, ent, len(ts) - 1, pos, float(pnl[ent:].sum())))
        out[g] = pnl
    return out, trades


def stats(p: np.ndarray) -> str:
    d = p[:len(p) // 24 * 24].reshape(-1, 24).sum(1)
    sh = d.mean() / d.std() * np.sqrt(365) if d.std() > 0 else 0.0
    eq = np.cumsum(d)
    dd = (np.maximum.accumulate(eq) - eq).max()
    return f"{d.sum():+7.2%} Sharpe {sh:+5.2f} DD {dd:5.2%} t {d.mean() / d.std() * np.sqrt(len(d)) if d.std() > 0 else 0:+.1f}"


def main() -> None:
    ts, F, C, m = load()
    n = len(ts)
    print(f"{n} ore, {len(m['groups'])} sottostanti. P&L = somma per dollaro di gamba, media sulle coppie attive non applicata")
    for g, (a, b, *_) in m["groups"].items():
        r = (F[b] - F[a]) * 24 * 365
        k = [np.nanmean(x) for x in np.array_split(r, 3)]
        c = 2e4 * sum(m["mk"][x]["taker"] + m["mk"][x]["impact"] / 2 for x in (a, b))
        if not same(C[a], C[b]):
            print(f"  {g:8s} {a} e {b}: NON sono lo stesso sottostante, esclusi")
            continue
        print(f"  {g:8s} {a:12s} {b:12s} differenziale annuo per terzi {k[0]:+7.1%} {k[1]:+7.1%} {k[2]:+7.1%} | costo giro {c:5.1f} bps | volume/g ${m['mk'][a]['vol'] / 1e6:8.1f}M ${m['mk'][b]['vol'] / 1e6:6.2f}M")
    h = n // 2
    res = []
    for hl, en in itertools.product((24, 72, 168), (0.10, 0.20, 0.40)):
        o, tr = run(ts, F, C, m, hl=hl, enter=en)
        P = np.array(list(o.values()))
        res.append((hl, en, P, tr))
    print("\nportafoglio: capitale uguale su 10 coppie al massimo (P&L totale / 10)")
    for hl, en, P, tr in res:
        p = P.sum(0) / 10
        print(f"  memoria {hl:3d}h soglia {en:.0%}: 1a metà {stats(p[:h])} | 2a metà {stats(p[h:])} | trade {len(tr)}")
    best = max(res, key=lambda x: (x[2].sum(0)[:h].mean() / (x[2].sum(0)[:h].std() + 1e-12)))
    hl, en, P, tr = best
    print(f"\nscelta sulla 1a metà: memoria {hl}h soglia {en:.0%}")
    for mult in (1.0, 2.0, 3.0):
        o, tr = run(ts, F, C, m, hl=hl, enter=en, mult=mult)
        p = np.array(list(o.values())).sum(0) / 10
        print(f"  costi x{mult:g}: 2a metà {stats(p[h:])}")
    o, tr = run(ts, F, C, m, hl=hl, enter=en)
    by = sorted(((g, x[h:].sum()) for g, x in o.items()), key=lambda z: -z[1])
    print("  2a metà per coppia:", " ".join(f"{g}:{v:+.1%}" for g, v in by if abs(v) > 1e-4))


if __name__ == "__main__":
    main()
