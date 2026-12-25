"""LIMITI DI RISCHIO HARD-CODED.

Questi numeri sono costanti Python, non configurazione: nessun file YAML, variabile d'ambiente,
agente LLM o strategia può allargarli. `tighten()` accetta solo valori più stretti.
Per cambiarli bisogna modificare questo file e riavviare il desk.

Tutte le percentuali sono frazioni dell'equity del desk (0.04 = 4%).
"""
from __future__ import annotations

from dataclasses import dataclass, fields, replace
from types import MappingProxyType
from collections.abc import Mapping


@dataclass(frozen=True, slots=True)
class ClassLimits:
    """Limiti per classe di mercato."""
    max_leverage: float      # nozionale lordo della classe / equity
    max_position: float      # nozionale di un singolo strumento / equity
    max_order: float         # nozionale di un singolo ordine / equity
    default_stop: float      # perdita assunta se la strategia non dichiara uno stop (frazione del nozionale)
    collar: float            # scostamento massimo del prezzo ordine dal mid
    stale_sec: float         # età massima della quota per aprire rischio


@dataclass(frozen=True, slots=True)
class DeskLimits:
    """Limiti dell'intero desk."""
    max_daily_loss: float = 0.04          # kill-switch: chiude tutto e blocca
    soft_daily_loss: float = 0.02         # oltre questa soglia le nuove size si dimezzano
    max_drawdown: float = 0.15            # dal massimo storico: kill-switch, riarmo solo manuale
    target_daily_vol: float = 0.012       # oscillazione giornaliera stimata: oltre, tutte le taglie scendono in proporzione (desk.core.brake)
    max_heat: float = 0.10                # somma delle perdite agli stop di tutto ciò che è aperto o in coda
    max_gross_leverage: float = 6.0       # nozionale lordo totale / equity
    max_cluster_net: float = 3.0          # esposizione netta per cluster correlato / equity
    # 2%: simulazione oraria 2020-2026 del momentum. All'1,2% lo stop scattava un giorno su cinque e
    # abbassava lo Sharpe da 1,16 a 0,81; al 2% lo lascia intatto. Resta metà del kill di desk.
    max_strategy_daily_loss: float = 0.02   # la singola strategia si ferma fino al giorno dopo
    max_strategy_gross: float = 2.5       # nozionale lordo per strategia / equity
    max_trade_risk: float = 0.01          # perdita allo stop di un singolo trade / equity
    max_orders_per_sec: int = 20          # oltre: ordine negato
    max_orders_per_min: int = 400         # oltre: negato
    runaway_orders_per_min: int = 900     # oltre: kill-switch (loop impazzito)
    max_consecutive_rejects: int = 25     # rifiuti di fila dall'exchange: kill-switch
    max_feed_silence_sec: float = 45.0    # nessun dato con posizioni aperte: kill-switch
    max_ledger_mismatch: float = 0.005    # ledger interno contro conto simulato/exchange: kill-switch
    min_order_usd: float = 10.0


CLASS_LIMITS: Mapping[str, ClassLimits] = MappingProxyType({
    "crypto":     ClassLimits(max_leverage=4.0, max_position=1.5, max_order=0.50, default_stop=0.030, collar=0.010, stale_sec=8.0),
    "fx":         ClassLimits(max_leverage=6.0, max_position=3.0, max_order=1.00, default_stop=0.008, collar=0.004, stale_sec=30.0),
    "index":      ClassLimits(max_leverage=5.0, max_position=2.5, max_order=0.80, default_stop=0.015, collar=0.005, stale_sec=20.0),
    "equity":     ClassLimits(max_leverage=3.0, max_position=1.0, max_order=0.40, default_stop=0.030, collar=0.010, stale_sec=20.0),
    "commodity":  ClassLimits(max_leverage=3.0, max_position=1.0, max_order=0.40, default_stop=0.025, collar=0.008, stale_sec=20.0),
    # contratti binari interamente collateralizzati: la perdita massima è il prezzo pagato
    "prediction": ClassLimits(max_leverage=0.30, max_position=0.03, max_order=0.02, default_stop=1.0, collar=0.10, stale_sec=30.0),
})
DESK_LIMITS = DeskLimits()

# Cluster per il limite di esposizione netta correlata. Ciò che non è elencato fa cluster con la sua classe.
CLUSTERS: Mapping[str, str] = MappingProxyType({
    "index": "us_equity_beta", "equity": "us_equity_beta", "crypto": "crypto_beta",
    "fx": "usd", "commodity": "commodity", "prediction": "prediction",
})

# campi in cui "più stretto" significa un numero più grande
_HIGHER_IS_TIGHTER = {"default_stop", "min_order_usd"}


def tighten(base, **over: float):
    """Copia dei limiti con valori più stretti; un valore più largo solleva ValueError."""
    names = {f.name for f in fields(base)}
    for k, v in over.items():
        if k not in names:
            raise ValueError(f"limite sconosciuto: {k}")
        cur = getattr(base, k)
        looser = v < cur if k in _HIGHER_IS_TIGHTER else v > cur
        if looser or v != v or v < 0:
            raise ValueError(f"{k}={v} allargherebbe il limite hard-coded {cur}")
    return replace(base, **over)
