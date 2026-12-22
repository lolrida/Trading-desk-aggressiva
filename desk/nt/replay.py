"""Rigioca il nastro registrato nel motore di backtest di Nautilus, con lo stesso desk e le stesse alpha del paper.

Latenza, coda al livello di prezzo, consumo di liquidità e fee sono quelli del nodo dal vivo. Il nastro porta l'ora di
arrivo del dato: la strategia vede il book quando l'avrebbe visto davvero.
"""
from __future__ import annotations

import asyncio
import json
import tempfile
import time
from decimal import Decimal
from pathlib import Path

from nautilus_trader.adapters.hyperliquid import HyperliquidEnvironment, HyperliquidHttpClient
from nautilus_trader.backtest import BacktestEngine, BacktestEngineConfig
from nautilus_trader.execution import StaticLatencyModel
from nautilus_trader.model import AccountType, BookType, Money, OmsType, Venue
from nautilus_trader.persistence import ParquetDataCatalog

from ..core.desk import Alpha, Desk
from ..core.journal import Journal
from ..core.killswitch import KillSwitch
from ..core.types import Instrument
from .host import HL, USDC, Host, HostConfig, HyperliquidFees, NautilusBroker
from .universe import classify, fee_table, iid

ROOT = Path(__file__).resolve().parents[2]
TAPES = [ROOT / "var/tape", ROOT / "var/tape2"]
DEFS = ROOT / "data/hl/instruments"


def definitions(coins: list[str]) -> list:
    """Definizioni degli strumenti (tick, lotto): dal catalogo locale, o dall'API la prima volta."""
    DEFS.mkdir(parents=True, exist_ok=True)
    cat = ParquetDataCatalog(str(DEFS))
    have = {i.id.value: i for i in cat.instruments()}
    if any(iid(c) not in have for c in coins):
        async def go():
            return await HyperliquidHttpClient(environment=HyperliquidEnvironment.MAINNET).load_instrument_definitions(
                include_spot=False, include_perps=True, include_perps_hip3=True)
        ins = asyncio.run(go())
        cat.write_instruments(ins)
        have = {i.id.value: i for i in ins}
    return [have[iid(c)] for c in coins if iid(c) in have]


def load(coins: list[str], start: float = 0, end: float = 0) -> list:
    """Quote, trade e profondità di tutti i nastri, in ordine di arrivo."""
    ids = [iid(c) for c in coins]
    kw = {"start": int(start * 1e9) if start else None, "end": int(end * 1e9) if end else None}
    out = []
    for t in TAPES:
        c = t / "catalog"
        have = [i for i in ids if (c / "data/quotes" / i).exists()]
        if not have:
            continue
        cat = ParquetDataCatalog(str(c))
        out += cat.query_quotes(have, **kw)
        tr = [i for i in have if (c / "data/trades" / i).exists()]
        out += cat.query_trades(tr, **kw) if tr else []
        out += cat.query_order_book_depths(have, **kw)
    out.sort(key=lambda x: x.ts_init)
    return out


def replay(alphas: list[Alpha], coins: list[str], *, data: list | None = None, capital: float = 100_000.0, latency: float = 0.5,
           stage: str = "CONFIRMED", queue: bool = True, fee_mult: float = 1.0, start: float = 0, end: float = 0, quiet: bool = True) -> Desk:
    tab = {k: (t * fee_mult, m * fee_mult) for k, (t, m) in fee_table().items()}
    tmp = Path(tempfile.mkdtemp(prefix="replay_"))
    br = NautilusBroker()
    desk = Desk(capital, br, Journal(tmp / "journal", ring=20000), KillSwitch(tmp), prefix="R")
    defs = definitions(coins)
    for i in defs:
        c = i.id.value.split("-USD-PERP")[0]
        cls, cl = classify(c)
        desk.add_instrument(Instrument(i.id.value, cls, *tab[i.id.value], cluster=cl))
    for a in alphas:
        desk.add_alpha(a, stage)
    e = BacktestEngine(BacktestEngineConfig(bypass_logging=quiet, run_analysis=False))
    e.add_venue(Venue.from_str(HL), OmsType.NETTING, AccountType.MARGIN, [Money(capital, USDC)], default_leverage=Decimal(10),
                fee_model=HyperliquidFees(tab), latency_model=StaticLatencyModel(base_latency_nanos=int(latency * 1e9)),
                book_type=BookType.L2_MBP, queue_position=queue, liquidity_consumption=True, bar_execution=False)
    for i in defs:
        e.add_instrument(i)
    d = data if data is not None else load(coins, start, end)
    if not d:
        raise ValueError("nastro vuoto per questi strumenti")
    e.add_data(d, sort=True, validate=False)
    host = Host(HostConfig(desk=desk, broker=br, live=False))
    e.add_strategy(host)
    e.run()
    desk.host_errors = host.errors
    desk.span = (d[-1].ts_init - d[0].ts_init) / 1e9
    try:
        desk.engine_equity = host.external_equity()
    except Exception:
        desk.engine_equity = None
    e.dispose()
    return desk


def report(d: Desk, label: str = "") -> str:
    out = []
    h = d.span / 3600
    for n in d.alphas:
        s = d.lg.stats.get(n, {})
        pnl, to = d.lg.strategy_pnl(n), s.get("turnover", 0.0)
        out.append(f"{label}{n}: netto ${pnl:+.2f} in {h:.1f}h, scambiati ${to:,.0f} ({1e4 * pnl / to if to else 0:+.2f} bps), fill {s.get('fills', 0)} "
                   f"(maker {s.get('maker', 0)}), fee ${s.get('fees', 0):.2f}, ordini {d.counts['orders']}, errori {d.host_errors}, kill {d.kill.info['code'] if d.kill.tripped else 'no'}")
    return "\n".join(out)


def save_fees() -> None:
    from ..data.hyperliquid import markets
    from ..data.net import Net

    async def go():
        async with Net(4) as n:
            return await markets(n, ("", "xyz", "io", "para"))
    m = asyncio.run(go())
    f = ROOT / "var/signals/fees.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({k: [v["taker"], v["maker"]] for k, v in m.items()}))


if __name__ == "__main__":
    t0 = time.time()
    x = load(["BTC"])
    print(len(x), "eventi BTC", f"{time.time() - t0:.1f}s")
