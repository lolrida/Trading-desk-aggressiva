"""Tipi condivisi tra strategie, risk engine ed esecuzione."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class Instrument:
    id: str                       # es. "BTC-USD-PERP.HYPERLIQUID"
    cls: str                      # crypto | fx | index | equity | commodity | prediction
    taker: float                  # fee taker sul nozionale (per prediction: coefficiente k di k*p*(1-p))
    maker: float
    cluster: str = ""
    expiry_ns: int = 0            # solo contratti a scadenza


@dataclass(slots=True)
class Intent:
    """Richiesta di ordine di una strategia. Senza `reason` il risk engine la rifiuta."""
    strategy: str
    instrument: str
    side: int                     # +1 compra, -1 vende
    qty: float
    px: float                     # limite, o prezzo atteso se a mercato
    reason: str
    kind: str = "taker"           # taker | maker
    stop: float = 0.0             # distanza dello stop come frazione del prezzo; 0 = default della classe
    reduce_only: bool = False


@dataclass(slots=True)
class Verdict:
    ok: bool
    qty: float
    code: str                     # OK | RESIZED | codice di rifiuto
    detail: str = ""


@dataclass(slots=True)
class Fill:
    strategy: str
    instrument: str
    side: int
    qty: float
    px: float
    fee: float                    # positivo = costo
    ts: float
    maker: bool = False
    order_id: str = ""


@dataclass(slots=True)
class Pos:
    qty: float = 0.0
    avg: float = 0.0
    stop: float = 0.0
    realized: float = 0.0         # al netto di fee e funding
    fees: float = 0.0
    funding: float = 0.0
    opened: float = 0.0
    n_fills: int = 0
    turnover: float = 0.0


@dataclass(slots=True)
class Mark:
    bid: float = 0.0
    ask: float = 0.0
    ts: float = 0.0

    @property
    def mid(self) -> float:
        return 0.5 * (self.bid + self.ask) if self.bid > 0 and self.ask > 0 else max(self.bid, self.ask)


@dataclass(slots=True)
class Signal:
    """Output standard di ogni agente dello swarm."""
    agent: str
    instrument: str
    score: float                  # -1 .. +1
    confidence: float             # 0 .. 1
    horizon_sec: float
    reason: str
    ts: float
    meta: dict = field(default_factory=dict)
