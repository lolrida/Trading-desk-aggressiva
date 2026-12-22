"""Strategie intraday su indici, metalli e FX con barre a 1 minuto (2017-2026).

Esecuzione sempre all'apertura del minuto SUCCESSIVO alla decisione, più costo per lato.
I costi di riferimento sono quelli dei perp HIP-3 di Hyperliquid (taker 0,9 bps + mezzo spread).

    python -m desk.research.intraday
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import polars as pl

from .walkforward import walk_forward

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "var/research"
# costo per lato in bps: fee taker + mezzo spread + slippage osservati su Hyperliquid xyz a dicembre 2026
COST = {"SPXUSD": 1.3, "NSXUSD": 1.4, "XAUUSD": 9.6, "XAGUSD": 1.6, "WTIUSD": 1.6, "EURUSD": 2.0, "USDJPY": 2.0, "GBPUSD": 2.4}
# stesso FX su un broker ECN (spread raw + commissione): serve a capire se il limite è l'edge o la sede
COST_ECN = {"EURUSD": 0.55, "USDJPY": 0.60, "GBPUSD": 0.75, "AUDUSD": 0.9, "USDCAD": 0.8, "USDCHF": 0.9, "EURJPY": 0.9}


def day_matrix(sym: str, tz: str, start: int, end: int) -> dict:
    """Matrici [giorno, minuto] di open e close nella finestra locale [start, end) in minuti dalla mezzanotte."""
    d = pl.read_parquet(ROOT / f"data/histdata/{sym}_1m.parquet").with_columns(
        pl.from_epoch("ts", time_unit="ms").dt.replace_time_zone("UTC").dt.convert_time_zone(tz).alias("lt"))
    d = d.with_columns(pl.col("lt").dt.date().alias("day"), (pl.col("lt").dt.hour().cast(pl.Int32) * 60 + pl.col("lt").dt.minute()).alias("m"))
    d = d.filter((pl.col("m") >= start) & (pl.col("m") < end))
    days = d["day"].unique().sort()
    di = {x: i for i, x in enumerate(days.to_list())}
    M = end - start
    o, c, h, lo = (np.full((len(days), M), np.nan) for _ in range(4))
    r = d["day"].replace_strict(di, return_dtype=pl.Int64).to_numpy()
    k = d["m"].to_numpy() - start
    for a, n in ((o, "open"), (c, "close"), (h, "high"), (lo, "low")):
        a[r, k] = d[n].to_numpy()
    ok = np.isfinite(c).mean(1) > 0.8                        # scarta festivi e giornate monche
    o, c, h, lo = o[ok], c[ok], h[ok], lo[ok]
    # buchi: il prezzo resta l'ultimo noto (mai il successivo)
    first = np.nan_to_num(np.array([row[np.isfinite(row)][0] for row in o]))
    c[:, 0] = np.where(np.isfinite(c[:, 0]), c[:, 0], first)
    for j in range(1, M):
        c[:, j] = np.where(np.isfinite(c[:, j]), c[:, j], c[:, j - 1])
    o[:, 0] = np.where(np.isfinite(o[:, 0]), o[:, 0], first)
    o[:, 1:] = np.where(np.isfinite(o[:, 1:]), o[:, 1:], c[:, :-1])
    h, lo = np.where(np.isfinite(h), h, c), np.where(np.isfinite(lo), lo, c)
    dd = np.array([x.toordinal() - 719163 for x, k_ in zip(days.to_list(), ok) if k_])
    return {"o": o, "c": c, "h": h, "l": lo, "days": dd, "sym": sym}


def pnl_from_pos(D: dict, pos: np.ndarray, cost_bps: float) -> tuple[np.ndarray, np.ndarray]:
    """pos[d, j] = posizione decisa alla chiusura del minuto j, eseguita all'apertura di j+1. Piatti a fine sessione."""
    o = D["o"]
    q = np.zeros_like(o)
    q[:, 1:] = pos[:, :-1]
    q[:, -1] = 0.0                                          # ultima apertura: chiude tutto
    dq = np.diff(q, axis=1, prepend=0.0)
    r = np.zeros_like(o)
    r[:, :-1] = o[:, 1:] / o[:, :-1] - 1
    to = np.abs(dq).sum(1)
    return (q * r).sum(1) - to * cost_bps * 1e-4, to


def lagged_mean(x: np.ndarray, w: int) -> np.ndarray:
    """Media delle w righe PRECEDENTI (esclusa quella corrente)."""
    c = np.vstack([np.zeros((1, *x.shape[1:])), np.cumsum(x, 0)])
    out = np.full_like(x, np.nan)
    out[w:] = (c[w:-1] - c[:-w - 1]) / w
    return out


def daily_vol(D: dict, w: int = 14) -> np.ndarray:
    r = np.concatenate([[np.nan], D["c"][1:, -1] / D["c"][:-1, -1] - 1])
    v = np.full(len(r), np.nan)
    for i in range(w + 1, len(r)):
        v[i] = r[i - w:i].std(ddof=1)
    return v


def noise_breakout(D: dict, *, look: int, k: float, step: int, target: float = 0.02, lev: float = 4.0, vwap_stop: bool = True) -> np.ndarray:
    """Momentum intraday fuori dalla 'zona di rumore' (Zarattini, Aziz, Barbon 2024)."""
    o, c = D["o"], D["c"]
    op = o[:, :1]
    move = np.abs(c / op - 1)
    sig = lagged_mean(move, look)
    pc = np.vstack([[np.nan], c[:-1, -1:]])
    up, dn = np.fmax(op, pc) * (1 + k * sig), np.fmin(op, pc) * (1 - k * sig)
    twap = np.cumsum(c, 1) / np.arange(1, c.shape[1] + 1)    # niente volumi su CFD: media temporale
    size = np.minimum(lev, target / daily_vol(D))[:, None]
    pos = np.zeros_like(c)
    cur = np.zeros(len(c))
    for j in range(c.shape[1]):
        if (j + 1) % step == 0:
            long_, short = c[:, j] > up[:, j], c[:, j] < dn[:, j]
            if vwap_stop:
                cur = np.where((cur > 0) & (c[:, j] < np.fmax(up[:, j], twap[:, j])), 0, cur)
                cur = np.where((cur < 0) & (c[:, j] > np.fmin(dn[:, j], twap[:, j])), 0, cur)
            cur = np.where(long_, 1.0, np.where(short, -1.0, cur))
        pos[:, j] = cur
    return np.nan_to_num(pos * size)


def orb(D: dict, *, rng: int, hold: int, target: float = 0.02, lev: float = 4.0, sgn: int = 1) -> np.ndarray:
    """Rottura del range di apertura; stop sul lato opposto del range."""
    c = D["c"]
    hi, lo = D["h"][:, :rng].max(1), D["l"][:, :rng].min(1)
    size = np.nan_to_num(np.minimum(lev, target / daily_vol(D)))
    pos = np.zeros_like(c)
    cur, used, t_in = np.zeros(len(c)), np.zeros(len(c), bool), np.zeros(len(c))
    for j in range(rng, c.shape[1]):
        x = c[:, j]
        cur = np.where((cur > 0) & ((x < lo) | (j - t_in >= hold)), 0, cur)
        cur = np.where((cur < 0) & ((x > hi) | (j - t_in >= hold)), 0, cur)
        go = ~used & (cur == 0)
        L, S = go & (x > hi), go & (x < lo)
        cur = np.where(L, 1.0, np.where(S, -1.0, cur))
        t_in = np.where(L | S, j, t_in)
        used |= L | S
        pos[:, j] = cur * sgn
    return pos * size[:, None]


def last_leg(D: dict, *, sig_min: int, leg: int, thr: float, sgn: int = 1, lev: float = 3.0) -> np.ndarray:
    """La prima parte della seduta prevede l'ultima (Gao, Han, Li, Zhou 2018)."""
    c = D["c"]
    pc = np.concatenate([[np.nan], c[:-1, -1]])
    v = daily_vol(D)
    r = c[:, sig_min - 1] / pc - 1
    s = np.where(np.abs(r) > thr * v, np.sign(r), 0.0)
    pos = np.zeros_like(c)
    pos[:, c.shape[1] - leg - 1:] = (np.nan_to_num(s) * sgn * np.minimum(lev, 0.02 / np.nan_to_num(v, nan=9)))[:, None]
    return pos


def zrev(D: dict, *, win: int, z_in: float, hold: int, a: int, b: int, sgn: int = -1, lev: float = 4.0) -> np.ndarray:
    """Ritorno alla media (o continuazione) su z-score intraday, solo nella finestra [a, b)."""
    c = D["c"]
    lc = np.log(c)
    M = c.shape[1]
    cs, c2 = np.cumsum(np.pad(lc, ((0, 0), (1, 0))), 1), np.cumsum(np.pad(lc * lc, ((0, 0), (1, 0))), 1)
    pos = np.zeros_like(c)
    cur, t_in = np.zeros(len(c)), np.zeros(len(c))
    for j in range(win, M):
        m = (cs[:, j + 1] - cs[:, j + 1 - win]) / win
        sd = np.sqrt(np.maximum((c2[:, j + 1] - c2[:, j + 1 - win]) / win - m * m, 1e-14))
        z = (lc[:, j] - m) / sd
        out = (cur * z * sgn <= 0) & (cur != 0) | (j - t_in >= hold) | (j >= b)
        cur = np.where(out, 0.0, cur)
        go = (cur == 0) & (j >= a) & (j < b) & (np.abs(z) > z_in)
        cur = np.where(go, np.sign(z) * sgn, cur)
        t_in = np.where(go, j, t_in)
        pos[:, j] = cur
    return pos * lev


def hour_season(D: dict, *, look: int, tmin: float, block: int, lev: float = 4.0) -> np.ndarray:
    """Stagionalità intraday: tiene i blocchi orari con t-stat passata oltre soglia (Breedon, Ranaldo 2013)."""
    o = D["o"]
    M = o.shape[1]
    nb = M // block
    e = np.arange(nb) * block
    px = np.concatenate([o[:, e], D["c"][:, -1:]], 1)
    r = px[:, 1:] / px[:, :-1] - 1
    m, s2 = lagged_mean(r, look), lagged_mean(r * r, look)
    t = m / np.sqrt(np.maximum(s2 - m * m, 1e-16) / look)
    s = np.where(np.abs(t) > tmin, np.sign(t), 0.0)
    pos = np.zeros_like(o)
    for k in range(nb):
        a, b = e[k] - 1, (e[k + 1] - 1 if k + 1 < nb else M)
        pos[:, max(a, 0):b] = np.nan_to_num(s[:, k])[:, None]   # nota all'inizio della giornata
    return pos * lev


def g(**k):
    import itertools
    return [dict(zip(k, v)) for v in itertools.product(*k.values())]


SETS = {
    # nome: (simboli, fuso, inizio, fine, funzione, griglia)
    "idx_noise": (["SPXUSD", "NSXUSD"], "America/New_York", 570, 960, noise_breakout, g(look=[14, 30, 60], k=[0.8, 1.0, 1.3], step=[5, 15, 30], vwap_stop=[True, False])),
    "idx_orb": (["SPXUSD", "NSXUSD"], "America/New_York", 570, 960, orb, g(rng=[5, 15, 30, 60], hold=[60, 180, 400], sgn=[1, -1])),
    "idx_lastleg": (["SPXUSD", "NSXUSD"], "America/New_York", 570, 960, last_leg, g(sig_min=[30, 60, 330], leg=[30, 60], thr=[0.0, 0.3, 0.6], sgn=[1, -1])),
    "idx_zrev": (["SPXUSD", "NSXUSD"], "America/New_York", 570, 960, zrev, g(win=[20, 60], z_in=[2.0, 2.5, 3.0], hold=[30, 90], a=[30], b=[380], sgn=[-1, 1])),
    "gold_orb_london": (["XAUUSD", "XAGUSD"], "Europe/London", 420, 1020, orb, g(rng=[30, 60, 120], hold=[120, 300, 600], sgn=[1, -1])),
    "gold_noise": (["XAUUSD", "XAGUSD"], "Europe/London", 480, 1260, noise_breakout, g(look=[14, 60], k=[0.8, 1.2], step=[15, 30, 60], vwap_stop=[True, False])),
    "fx_season": (["EURUSD", "USDJPY", "GBPUSD"], "Europe/London", 0, 1260, hour_season, g(look=[120, 250, 500], tmin=[1.0, 1.65, 2.2], block=[60, 120, 240])),
    "fx_asia_rev": (["EURUSD", "USDJPY", "GBPUSD"], "Europe/London", 0, 1260, zrev, g(win=[30, 60, 120], z_in=[2.0, 2.5, 3.0], hold=[60, 180], a=[30], b=[360], sgn=[-1])),
    "fx_day_rev": (["EURUSD", "USDJPY", "GBPUSD"], "Europe/London", 0, 1260, zrev, g(win=[30, 60, 120], z_in=[2.0, 3.0], hold=[60, 180], a=[420], b=[1000], sgn=[-1, 1])),
    "fx_london_orb": (["EURUSD", "USDJPY", "GBPUSD"], "Europe/London", 420, 1020, orb, g(rng=[30, 60], hold=[120, 300, 600], sgn=[1, -1])),
}


def run_set(name: str, mult: float = 1.0, ecn: bool = False) -> dict:
    syms, tz, a, b, fn, gr = SETS[name]
    res = {}
    for s in syms:
        D = day_matrix(s, tz, a, b)
        cost = (COST_ECN if ecn else COST)[s] * mult
        R, TO = [], []
        for prm in gr:
            r, to = pnl_from_pos(D, fn(D, **prm), cost)
            R.append(r)
            TO.append(to)
        res[s] = (D["days"], np.array(R), np.array(TO))
    return res


def evaluate(name: str, mult: float = 1.0, ecn: bool = False) -> dict:
    """Media equipesata sui simboli per ogni variante, poi walk-forward (2 anni di training, 6 mesi di test)."""
    res = run_set(name, mult, ecn)
    days = np.unique(np.concatenate([d for d, _, _ in res.values()]))
    V = len(SETS[name][5])
    R, TO = np.zeros((V, len(days))), np.zeros((V, len(days)))
    for d, r, to in res.values():
        i = np.searchsorted(days, d)
        R[:, i] += r / len(res)
        TO[:, i] += to / len(res)
    warm = 60
    R, TO, days = R[:, warm:], TO[:, warm:], days[warm:]
    wf = walk_forward(R, days, train=504, test=126, embargo=1)
    return {"R": R, "TO": TO, "days": days, "wf": wf, "per_symbol": res}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sets", nargs="*", default=list(SETS))
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    save, meta = {}, {}
    for n in a.sets:
        e = evaluate(n)
        R, TO, oos = e["R"], e["TO"], e["wf"]["oos"]
        sr = R.mean(1) / R.std(1, ddof=1) * 252**0.5
        gross = (R + TO * np.mean([COST[s] for s in SETS[n][0]]) * 1e-4)
        gs = gross.mean(1) / gross.std(1, ddof=1) * 252**0.5
        line = f"{n:16s} var {len(R):3d} | lordo max {gs.max():5.2f} | netto mediana {np.median(sr):6.2f} max {sr.max():5.2f} | OOS {oos.mean() / oos.std() * 252**0.5:6.2f}"
        if n.startswith("fx"):
            x = evaluate(n, ecn=True)["wf"]["oos"]
            line += f" | OOS con costi ECN {x.mean() / x.std() * 252**0.5:6.2f}"
        print(line, flush=True)
        save[n] = R
        save[n + "|days"] = e["days"]
        save[n + "|to"] = TO
        meta[n] = {"grid": SETS[n][5], "chosen": e["wf"]["chosen"]}
    np.savez_compressed(OUT / "intraday.npz", **save)
    (OUT / "intraday_meta.json").write_text(json.dumps(meta))


if __name__ == "__main__":
    main()
