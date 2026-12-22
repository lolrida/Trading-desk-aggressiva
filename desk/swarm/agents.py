"""Agenti specializzati. Ognuno guarda una cosa sola, ha un'ipotesi scritta prima dei test e parla con un numero fra -1 e +1.

Il codice qui sotto è lo stesso nella verifica storica (desk/swarm/study.py) e dal vivo (desk/swarm/run.py).
"""
from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Callable

import numpy as np

from .sources import LAG


@dataclass(slots=True)
class View:
    """Parere tipizzato di un agente: è tutto ciò che il resto del desk vede di lui."""
    agent: str
    asset: str
    score: float          # -1 ribassista .. +1 rialzista
    horizon_h: float
    why: str
    ts: float = 0.0
    px: float = 0.0       # prezzo quando il parere è stato dato, per dargli il voto dopo


class Ctx:
    """Ciò che si sa alla mezzanotte UTC che apre il giorno d. Le serie sono ritardate secondo LAG, più `extra` nelle prove di tenuta."""

    def __init__(self, days: np.ndarray, raw: dict[str, dict], extra: int = 0) -> None:
        self.days, self.raw, self.extra = days, raw, extra

    def series(self, name: str, stale: int = 7) -> np.ndarray:
        """Ultimo valore noto a ogni giorno; nan se più vecchio di `stale` giorni oltre il ritardo normale."""
        m, lag = self.raw.get(name, {}), LAG[name] + self.extra
        out, last, at = np.full(len(self.days), np.nan), np.nan, -10**9
        first = min(m, default=0)
        for i, d in enumerate(self.days):
            for k in (range(first, d - lag + 1) if i == 0 else (d - lag,)):
                if k in m:
                    last, at = m[k], k
            if d - lag - at <= stale:
                out[i] = last
        return out


def z(x: np.ndarray, w: int) -> np.ndarray:
    """Punteggio z contro gli ultimi w giorni, solo passato e oggi."""
    out = np.full(len(x), np.nan)
    for i in range(w // 2, len(x)):
        y = x[max(0, i - w):i + 1]
        y = y[np.isfinite(y)]
        if len(y) >= w // 3 and np.isfinite(x[i]) and (s := y.std()) > 0:
            out[i] = (x[i] - y.mean()) / s
    return out


def mean(x: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(x), np.nan)
    for i in range(n - 1, len(x)):
        y = x[i - n + 1:i + 1]
        if np.isfinite(y).sum() >= 0.7 * n:
            out[i] = np.nanmean(y)
    return out


def diff(x: np.ndarray, n: int, log: bool = False) -> np.ndarray:
    out = np.full(len(x), np.nan)
    out[n:] = np.log(x[n:] / x[:-n]) if log else x[n:] - x[:-n]
    return out


def score(x: np.ndarray) -> np.ndarray:
    return np.clip(x / 1.5, -1, 1)


def stablecoin(c: Ctx, a: str) -> np.ndarray:
    return score(z(diff(c.series("stable"), 7, log=True), 365))


def exchange_flow(c: Ctx, a: str) -> np.ndarray:
    return score(z(mean(c.series(f"exflow_{a.lower()}"), 7), 365))


def crowding(c: Ctx, a: str) -> np.ndarray:
    return score(-z(mean(c.series(f"fund_{a.lower()}"), 3), 180))


def vol_premium(c: Ctx, a: str) -> np.ndarray:
    p = c.series(f"px_{a.lower()}")
    r = np.append(np.nan, np.diff(np.log(p)))
    rv = np.array([np.nanstd(r[max(0, i - 29):i + 1]) if i >= 20 else np.nan for i in range(len(r))]) * 365**0.5 * 100
    return score(z(c.series(f"dvol_{a.lower()}") - rv, 365))


def us_demand(c: Ctx, a: str) -> np.ndarray:
    return score(z(mean(c.series(f"prem_{a.lower()}"), 3), 180))


def dollar_liquidity(c: Ctx, a: str) -> np.ndarray:
    return score(z(-diff(c.series("tga") + c.series("rrp"), 28), 365))


@dataclass(frozen=True, slots=True)
class Agent:
    name: str
    role: str
    fn: Callable[[Ctx, str], np.ndarray]
    hypothesis: str


AGENTS = [
    Agent("stablecoin", "flussi on-chain", stablecoin, "se l'offerta di stablecoin cresce più del solito in una settimana, denaro nuovo è pronto a comprare"),
    Agent("exchange_flow", "flussi on-chain", exchange_flow, "monete che escono dalle borse sono monete che non si vogliono vendere"),
    Agent("crowding", "funding", crowding, "funding molto sopra la norma: troppi compratori a leva, conviene stare dall'altra parte"),
    Agent("vol_premium", "regime di volatilità", vol_premium, "quando l'assicurazione costa molto più dei movimenti reali, chi si prende il rischio viene pagato"),
    Agent("us_demand", "flusso di ordini", us_demand, "Coinbase sopra Binance: compratori americani in contanti, di solito persistenti"),
    Agent("dollar_liquidity", "notizie macro", dollar_liquidity, "Tesoro e Fed rilasciano dollari: gli attivi rischiosi ne beneficiano"),
]
MIN_AGENTS = 4


def committee(c: Ctx, assets=("BTC", "ETH"), agents=None) -> tuple[dict[str, dict[str, np.ndarray]], dict[str, np.ndarray]]:
    """(pareri per agente e moneta, posizione del comitato). Il comitato è la media semplice, raddoppiata e tagliata a ±1."""
    ag = agents or AGENTS
    S = {g.name: {a: g.fn(c, a) for a in assets} for g in ag}
    out = {}
    for a in assets:
        M = np.stack([S[g.name][a] for g in ag])
        n = np.isfinite(M).sum(0)
        out[a] = np.where(n >= MIN_AGENTS, np.clip(2 * np.nansum(M, 0) / np.maximum(n, 1), -1, 1), np.nan)
    return S, out
