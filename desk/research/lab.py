"""Laboratorio della fabbrica di alpha: dati compatti, primitive e valutazione delle formule.

Una formula è una tupla annidata, per esempio
    ("sub", ("p", "ret", 336), ("p", "fund", 72))
e si valuta allo stesso modo sullo storico Binance e sui dati Hyperliquid di oggi. Tutto ciò che si legge al tempo t
viene da barre già chiuse a t; l'esecuzione è all'apertura successiva (vedi panel.simulate).
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .families import TRADFI
from .panel import Costs, Panel
from .walkforward import DAY, to_daily

ROOT = Path(__file__).resolve().parents[2]
H = 3_600_000
WIN = (4, 8, 24, 72, 168, 336, 720, 1440)
PRIMS = ("ret", "vol", "range", "volu", "fund", "pos", "skew", "maxr", "illiq", "resid", "pvcorr", "auto", "volchg", "accel")
GATES = ("btc_trend", "mkt_vol", "mkt_fund", "breadth", "dispersion")
BIN = ("add", "sub", "mul", "min", "max")
UN = ("neg", "abs", "sq")


def reduce(p: Panel, top: int, path: Path | None = None) -> dict:
    """Tiene solo i simboli entrati almeno una volta fra i `top` per volume, e salva tutto in formato compatto."""
    T, N = p.c.shape
    ca = np.vstack([np.zeros((1, N), np.int32), np.cumsum(p.alive, axis=0, dtype=np.int32)])
    a = np.maximum(np.arange(T) - 23, 0)
    live = (ca[1:] - ca[a]) == 24
    first = np.where(p.alive.any(0), p.alive.argmax(0), 10**9)
    ok = live & (np.arange(T)[:, None] - first[None] >= 24 * 45) & np.isfinite(p.adv)
    adv = np.where(ok, p.adv, -1.0)
    rk = np.argsort(np.argsort(-adv, axis=1), axis=1)
    rk = np.where(ok, rk, 9999).astype(np.int16)
    keep = (rk < top).any(0)
    keep[p.sym.index("BTCUSDT")] = True
    d = {"ts": p.ts, "sym": np.array(p.sym)[keep], "rk": rk[:, keep], **{k: getattr(p, k)[:, keep].astype(np.float32) for k in ("o", "h", "l", "c", "qv", "fund")}}
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez(path, **d)
    return d


def load_binance(folder: str, name: str, top: int = 40) -> dict:
    f = ROOT / f"data/lab/{name}.npz"
    if f.exists():
        z = np.load(f, allow_pickle=False)
        return {k: z[k] for k in z.files}
    return reduce(Panel.load(ROOT / folder, exclude=TRADFI), top, f)


@dataclass(frozen=True)
class Cfg:
    mode: str = "xs"              # xs: long/short neutrale sui ranghi. ts: direzionale per moneta
    step: int = 24                # ore fra una decisione e l'altra
    hold: int = 3                 # tranche sovrapposte
    top: int = 20
    q: float = 0.2


class Lab:
    """Tutto sta su un reticolo di 4 ore: decisioni e finestre sono multiple di 4, così bastano 1,5 GB invece di 5."""

    def __init__(self, d: dict, cache_mb: int = 500) -> None:
        self.ts, self.sym = d["ts"], [str(s) for s in d["sym"]]
        self.h, self.l = d["h"], d["l"]
        T, N = d["c"].shape
        self.T, self.N = T, N
        self.btc = next(i for i, s in enumerate(self.sym) if s in ("BTCUSDT", "BTC"))
        self.off = int(-(self.ts[0] // H + 1) % 4)
        self.rows = np.arange(self.off, T, 4)
        self.rk = d["rk"][self.rows]
        c = d["c"].astype(np.float64)
        self.c4, self.last = c[self.rows], c[-1].copy()
        lr = np.zeros((T, N))
        with np.errstate(all="ignore"):
            lr[1:] = np.log(c[1:] / c[:-1])
        lr = np.clip(np.nan_to_num(lr), -0.5, 0.5)
        del c
        v = np.nan_to_num(d["qv"]).astype(np.float64)
        lv = np.log1p(v)
        self.P: dict[str, np.ndarray] = {}
        r1 = np.zeros_like(lr)
        r1[1:] = lr[1:] * lr[:-1]
        fu = np.nan_to_num(d["fund"]).astype(np.float64)
        for k, x in (("r", lambda: lr), ("r2", lambda: lr**2), ("r3", lambda: lr**3), ("v", lambda: v), ("f", lambda: fu), ("lv", lambda: lv), ("lv2", lambda: lv**2),
                     ("rlv", lambda: lr * lv), ("rr1", lambda: r1), ("ill", lambda: np.abs(lr) / np.maximum(v, 1e4) * 1e6),
                     ("hl", lambda: np.nan_to_num((d["h"] - d["l"]) / d["c"]).astype(np.float64))):
            self.P[k] = np.cumsum(x(), axis=0)[self.rows]
        cf = np.vstack([np.zeros((1, N)), np.cumsum(fu, axis=0)])
        o = d["o"].astype(np.float64)
        # prezzi e funding alle sole barre di esecuzione: t+1 (normale) e t+2 (stress: un'ora di ritardo)
        self.ex = {g: (o[np.minimum(self.rows + g, T - 1)], cf[np.minimum(self.rows + g + 1, T)]) for g in (1, 2)}
        self.cfT = cf[T].copy()
        self._mm: dict = {}
        self.cache: OrderedDict = OrderedDict()
        self.bytes, self.max_bytes = 0, cache_mb * 1_000_000
        self.grids: dict[int, np.ndarray] = {}

    # ------------------------------------------------------------------ griglia delle decisioni
    def grid(self, step: int) -> np.ndarray:
        """Indici sul reticolo in cui si decide: la barra che chiude a un multiplo di `step` ore UTC."""
        if step not in self.grids:
            k = np.arange(len(self.rows))
            t = self.rows
            self.grids[step] = k[(t >= 1440 + 24) & (t < self.T - 2) & ((self.ts[t] // H + 1) % step == 0)]
        return self.grids[step]

    def mean(self, name: str, k: np.ndarray, L: int) -> np.ndarray:
        x = self.P[name]
        return (x[k] - x[np.maximum(k - L // 4, 0)]) / L

    def extreme(self, L: int, hi: bool) -> np.ndarray:
        """Massimo dei massimi (o minimo dei minimi) su L ore, sulle righe del reticolo."""
        k = (L, hi)
        if k not in self._mm:
            import bottleneck as bn
            self._mm[k] = (bn.move_max if hi else bn.move_min)(self.h if hi else self.l, min(L, self.T), min_count=1, axis=0)[self.rows]
        return self._mm[k]

    # ------------------------------------------------------------------ primitive
    def raw(self, name: str, L: int, k: np.ndarray) -> np.ndarray:
        c, M = self.c4, self.mean
        a = np.maximum(k - L // 4, 0)
        vol = np.sqrt(np.maximum(M("r2", k, max(L, 168)) - M("r", k, max(L, 168)) ** 2, 1e-10))
        if name == "ret":
            return (M("r", k, L) * L) / (vol * np.sqrt(L))
        if name == "vol":
            return -np.sqrt(np.maximum(M("r2", k, L), 1e-12)) / np.sqrt(np.maximum(M("r2", k, 1440), 1e-12)) + 1
        if name == "range":
            return M("hl", k, L) / np.maximum(M("hl", k, 1440), 1e-9) - 1
        if name == "volu":
            return np.log(np.maximum(M("v", k, L), 1) / np.maximum(M("v", k, 1440), 1))
        if name == "fund":
            return M("f", k, L) * 8e4 / 3                              # in unità di 3 bps ogni 8 ore
        if name == "pos":
            h, lo = self.extreme(L, True)[k], self.extreme(L, False)[k]
            return 2 * (c[k] - lo) / np.maximum(h - lo, 1e-12) - 1
        if name == "skew":
            LL = max(L, 72)
            m, s2, m3 = M("r", k, LL), M("r2", k, LL), M("r3", k, LL)
            sd = np.sqrt(np.maximum(s2 - m * m, 1e-12))
            return (m3 - 3 * m * s2 + 2 * m**3) / sd**3 / 3
        if name == "maxr":
            LL = max(L, 24)
            h = self.extreme(LL, True)[k]
            return (h / np.maximum(c[a], 1e-12) - 1) / (vol * np.sqrt(LL))
        if name == "illiq":
            return np.log(np.maximum(M("ill", k, L), 1e-12) / np.maximum(M("ill", k, 1440), 1e-12))
        if name == "resid":
            rb = M("r", k, L)[:, [self.btc]] * L
            vb = np.sqrt(np.maximum(M("r2", k, 336)[:, [self.btc]], 1e-12))
            va = np.sqrt(np.maximum(M("r2", k, 336), 1e-12))
            return (M("r", k, L) * L - np.clip(0.7 * va / vb, 0.3, 2.5) * rb) / (va * np.sqrt(L))
        if name == "pvcorr":
            LL = max(L, 72)
            cv = M("rlv", k, LL) - M("r", k, LL) * M("lv", k, LL)
            return cv / np.sqrt(np.maximum(M("r2", k, LL) - M("r", k, LL) ** 2, 1e-12) * np.maximum(M("lv2", k, LL) - M("lv", k, LL) ** 2, 1e-9)) * 5
        if name == "auto":
            LL = max(L, 72)
            return M("rr1", k, LL) / np.maximum(M("r2", k, LL), 1e-12) * np.sqrt(LL) / 2
        if name == "volchg":
            return np.log(np.maximum(M("r2", k, L), 1e-12) / np.maximum(M("r2", k, min(L * 4, 1440)), 1e-12)) / 2
        if name == "accel":
            h = max(L // 2, 4)
            return (M("r", k, h) * h - (M("r", k, 2 * h) * 2 * h - M("r", k, h) * h)) / (vol * np.sqrt(2 * h))
        raise KeyError(name)

    def _keep(self, k, x: np.ndarray) -> np.ndarray:
        self.cache[k] = x
        self.bytes += x.nbytes
        while self.bytes > self.max_bytes and len(self.cache) > 1:
            _, y = self.cache.popitem(last=False)
            self.bytes -= y.nbytes
        return x

    def leaf(self, name: str, L: int, cfg: Cfg) -> np.ndarray:
        """xs: rango centrato fra -1 e 1 dentro l'universo del momento. ts: valore naturale saturo a ±1."""
        k = (name, L, cfg.step, cfg.top, cfg.mode)
        if k in self.cache:
            self.cache.move_to_end(k)
            return self.cache[k]
        t = self.grid(cfg.step)
        with np.errstate(all="ignore"):
            x = self.raw(name, L, t)
        m = self.rk[t] < cfg.top
        if cfg.mode == "xs":
            v = np.where(m & np.isfinite(x), x, np.inf)
            n = np.isfinite(v).sum(1, keepdims=True)
            r = np.argsort(np.argsort(v, axis=1), axis=1)
            x = np.where(np.isfinite(v), 2 * r / np.maximum(n - 1, 1) - 1, np.nan)
        else:
            x = np.where(m, np.clip(x / 2, -1, 1), np.nan)
        return self._keep(k, x.astype(np.float32))

    def gate(self, name: str, L: int, cfg: Cfg) -> np.ndarray:
        """Stato del mercato, positivo o negativo, uno per decisione."""
        k = ("gate", name, L, cfg.step, cfg.top)
        if k in self.cache:
            return self.cache[k]
        t = self.grid(cfg.step)
        m = np.where(self.rk[t] < cfg.top, 1.0, np.nan)
        with np.errstate(all="ignore"):
            if name == "btc_trend":
                x = self.raw("ret", L, t)[:, self.btc]
            elif name == "mkt_vol":
                x = np.nanmean(self.raw("volchg", min(L, 336), t) * m, axis=1)
            elif name == "mkt_fund":
                y = np.nanmean(self.raw("fund", L, t) * m, axis=1)
                x = y - 0.9                                              # sopra o sotto il funding "normale"
            elif name == "breadth":
                x = np.nanmean(np.sign(self.raw("ret", L, t)) * m, axis=1)
            else:
                y = np.nanstd(self.raw("ret", L, t) * m, axis=1)
                w = max(1, 90 * 24 // cfg.step)                          # rispetto alla propria media di 90 giorni, solo passato
                cs = np.concatenate([[0.0], np.cumsum(np.nan_to_num(y))])
                i = np.arange(1, len(y) + 1)
                j = np.maximum(i - w, 0)
                x = y - (cs[i] - cs[j]) / (i - j)
        return self._keep(k, np.nan_to_num(x).astype(np.float32))

    def value(self, e: tuple, cfg: Cfg) -> np.ndarray:
        op = e[0]
        if op == "p":
            return self.leaf(e[1], e[2], cfg)
        if op == "gate":
            g = self.gate(e[1], e[2], cfg)
            return self.value(e[4], cfg) * ((g > 0) if e[3] > 0 else (g <= 0))[:, None]
        if op in UN:
            x = self.value(e[1], cfg)
            return -x if op == "neg" else np.abs(x) if op == "abs" else x * np.abs(x)
        a, b = self.value(e[1], cfg), self.value(e[2], cfg)
        return a + b if op == "add" else a - b if op == "sub" else a * b if op == "mul" else np.minimum(a, b) if op == "min" else np.maximum(a, b)

    # ------------------------------------------------------------------ dal punteggio ai pesi e al conto
    def weights(self, e: tuple, cfg: Cfg) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        t = self.grid(cfg.step)
        m = self.rk[t] < cfg.top
        s = np.where(m, self.value(e, cfg), np.nan)
        iv = 1 / np.sqrt(np.maximum(self.mean("r2", t, 336), 1e-8))
        if cfg.mode == "xs":
            # a parità di punteggio (formule con soglie) decide la liquidità, non l'ordine alfabetico
            s = s - 1e-5 * np.minimum(self.rk[t], 999)
            n = np.isfinite(s).sum(1)
            k = np.maximum(2, np.round(n * cfg.q)).astype(int)
            r = np.argsort(np.argsort(np.where(np.isfinite(s), s, np.inf), axis=1), axis=1)
            flat = (np.nanmax(np.where(m, s, -np.inf), axis=1) - np.nanmin(np.where(m, s, np.inf), axis=1)) < 0.05
            ok = ((n >= 8) & ~flat)[:, None] & np.isfinite(s)
            hi, lo = np.where(ok & (r >= (n - k)[:, None]), iv, 0.0), np.where(ok & (r < k[:, None]), iv, 0.0)
            W = 0.5 * hi / np.maximum(hi.sum(1, keepdims=True), 1e-12) - 0.5 * lo / np.maximum(lo.sum(1, keepdims=True), 1e-12)
        else:
            w = np.clip(np.nan_to_num(s), -1, 1) * iv
            W = w / np.maximum((m * iv).sum(1, keepdims=True), 1e-12)
        if cfg.hold > 1:
            c = np.vstack([np.zeros((1, self.N)), np.cumsum(W, 0)])
            i = np.arange(1, len(W) + 1)
            j = np.maximum(i - cfg.hold, 0)
            W = (c[i] - c[j]) / cfg.hold
        return t, W, self.rk[t]

    def days(self) -> np.ndarray:
        return np.arange(self.ts[0] // DAY, self.ts[-1] // DAY + 1)

    def simulate(self, k: np.ndarray, W: np.ndarray, rk: np.ndarray, cost: Costs, lag: int = 1) -> dict:
        """Come panel.simulate: si esegue all'apertura di t+lag, si paga funding, fee e slippage per fascia di liquidità."""
        o, cf = self.ex[lag]
        W = np.nan_to_num(W)
        px, f0 = o[k], cf[k]
        r = np.nan_to_num(np.vstack([px[1:], self.last]) / px - 1)
        fund = np.vstack([f0[1:], self.cfT]) - f0
        gross, fpay = (W * r).sum(1), (W * fund).sum(1)
        drift = W * (1 + r) / (1 + gross - fpay)[:, None]
        tr = np.abs(W - np.vstack([np.zeros((1, self.N)), drift[:-1]]))
        ps = cost.per_side(rk.astype(int))
        c = (tr * ps).sum(1)
        c[-1] += (np.abs(drift[-1]) * ps[-1]).sum()
        # il giorno è quello in cui la posizione rende, non quello della decisione: altrimenti strategie con passi
        # diversi finiscono sfasate e la correlazione fra loro sembra zero
        return {"t": self.ts[self.rows[k]] + lag * H, "net": gross - fpay - c, "gross": gross, "cost": c, "turnover": tr.sum(1)}

    def daily(self, e: tuple, cfg: Cfg, mult: float = 1.0, lag: int = 1) -> tuple[np.ndarray, np.ndarray]:
        """(rendimenti netti giornalieri, turnover giornaliero). lag=2: esecuzione un'ora dopo, per gli stress."""
        k, W, rk = self.weights(e, cfg)
        x = self.simulate(k, W, rk, Costs(mult=mult), lag)
        d = self.days()
        return to_daily(x["t"], x["net"], d), to_daily(x["t"], x["turnover"], d)


def show(e: tuple) -> str:
    op = e[0]
    if op == "p":
        return f"{e[1]}[{e[2]}h]"
    if op == "gate":
        return f"({show(e[4])} se {e[1]}[{e[2]}h] {'>' if e[3] > 0 else '<='} 0)"
    if op in UN:
        return {"neg": "-", "abs": "abs", "sq": "sq"}[op] + f"({show(e[1])})"
    return f"({show(e[1])} {dict(add='+', sub='-', mul='*', min='min', max='max')[op]} {show(e[2])})"


def size(e: tuple) -> int:
    return 1 + sum(size(x) for x in e[1:] if isinstance(x, tuple))


def norm(e) -> tuple:
    """Da lista JSON a tupla."""
    return tuple(norm(x) if isinstance(x, (list, tuple)) else x for x in e)
