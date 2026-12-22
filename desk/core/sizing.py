"""Dimensionamento: Kelly frazionario sull'estremo inferiore dell'edge, oppure volatility targeting.

Kelly sulla media stimata sovrastima sempre la size, perché la stima è rumorosa e selezionata.
Qui si usa la media meno un multiplo dell'errore standard: se l'edge non è chiaro la size va a zero.
"""
from __future__ import annotations

import math


def kelly_lcb(mean: float, std: float, n: int, *, z: float = 1.0, frac: float = 0.5, cap: float = 3.0) -> float:
    """Leva di Kelly frazionaria per rendimenti per-trade (frazioni del nozionale)."""
    if n < 2 or std <= 0 or not math.isfinite(mean + std):
        return 0.0
    lcb = mean - z * std / math.sqrt(n)
    return min(cap, max(0.0, frac * lcb / (std * std)))


def kelly_binary(q: float, cost: float, *, frac: float = 0.35, cap: float = 0.03) -> float:
    """Frazione di equity da spendere in un contratto binario.

    q    = probabilità stimata di incassare 1
    cost = prezzo pagato, fee comprese
    """
    if not (0 < cost < 1) or not (0 <= q <= 1) or q <= cost:
        return 0.0
    return min(cap, frac * (q - cost) / (1 - cost))


def vol_target_notional(equity: float, vol_ann: float, target_ann: float, *, max_lev: float) -> float:
    if vol_ann <= 0 or not math.isfinite(vol_ann):
        return 0.0
    return equity * min(max_lev, target_ann / vol_ann)


def risk_notional(equity: float, stop: float, risk_frac: float) -> float:
    """Nozionale tale che, colpito lo stop, si perda `risk_frac` dell'equity."""
    return equity * risk_frac / stop if stop > 0 else 0.0
