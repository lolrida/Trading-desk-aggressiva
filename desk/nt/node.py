"""Nodo paper: dati veri di Hyperliquid e Polymarket, esecuzione simulata sul book vero. Nessun client di ordini reali.

    envs/nautilus/bin/python -m desk.nt.node                 # gira finché non lo si ferma
    envs/nautilus/bin/python -m desk.nt.node --minutes 30 --fresh
"""
from __future__ import annotations

import argparse
import os
import signal
import threading
import time
from decimal import Decimal
from pathlib import Path

import orjson
from nautilus_trader.adapters.hyperliquid import HyperliquidDataClientConfig, HyperliquidDataClientFactory, HyperliquidEnvironment
from nautilus_trader.adapters.sandbox import SandboxExecutionClientConfig, SandboxExecutionClientFactory
from nautilus_trader.common import Environment, LoggerConfig, LogLevel
from nautilus_trader.execution import StaticLatencyModel
from nautilus_trader.live import LiveExecutionEngineConfig, LiveNode
from nautilus_trader.model import AccountId, AccountType, BookType, Money, TraderId, Venue

from ..core import gate
from ..core.brake import Brake
from ..core.desk import Desk
from ..core.journal import Journal, recent
from ..core.killswitch import KillSwitch
from ..core.limits import DESK_LIMITS
from ..core.types import Instrument
from ..data.arrears import Collector
from ..strategies.carry import Carry
from ..strategies.momentum import Factory, Momentum, Rebound, Shadow, Swarm
from ..strategies.xmm import CrossMM
from .host import HL, USDC, Hook, Host, HostConfig, HyperliquidFees, NautilusBroker
from .replay import save_fees
from .universe import classify, coin, config, fee_table, iid, refresh_fees

ROOT = Path(__file__).resolve().parents[2]
VAR = ROOT / "var"
STATE = VAR / "state"


def atomic(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


class StateHook(Hook):
    """Fotografa il desk su disco: status-hl.json ogni 2 secondi per dashboard e watchdog, desk-hl.json ogni 30 per ripartire."""

    def __init__(self, folder: Path = STATE) -> None:
        self.dir = folder
        folder.mkdir(parents=True, exist_ok=True)
        self.a = self.b = self.c = 0.0

    def save(self, h: Host) -> None:
        atomic(self.dir / "desk-hl.json", orjson.dumps(h.desk.dump(), option=orjson.OPT_NON_STR_KEYS | orjson.OPT_SERIALIZE_NUMPY))

    def status(self, h: Host) -> None:
        s = h.desk.status()
        s["name"], s["pid"], s["errors"], s["mode"] = "hyperliquid", os.getpid(), h.errors, "paper"
        s["journal"] = recent(h.desk.j.ring)
        atomic(self.dir / "status-hl.json", orjson.dumps(s, default=str, option=orjson.OPT_NON_STR_KEYS | orjson.OPT_SERIALIZE_NUMPY))

    def on_tick(self, h: Host, now: float) -> None:
        if now - self.c >= 10:                             # stato compatto della microstruttura, per gli agenti in ombra
            self.c = now
            atomic(self.dir / "snaps.json", orjson.dumps({"ts": now, "snaps": {i: x._asdict() for i, x in h.desk.state.snapshot(now).items()}}, option=orjson.OPT_SERIALIZE_NUMPY))
        if now - self.a >= 2:
            self.a = now
            self.status(h)
        if now - self.b >= 30:
            self.b = now
            self.save(h)

    def on_stop(self, h: Host) -> None:
        self.save(h)
        self.status(h)


class DynamicUniverse(Hook):
    """Aggiunge al volo gli strumenti che un segnale chiede e che il nodo non ascolta ancora."""

    def __init__(self, fees: HyperliquidFees) -> None:
        self.fees, self.t = fees, 0.0

    def on_tick(self, h: Host, now: float) -> None:
        if now - self.t < 10:
            return
        self.t = now
        tab = None
        for a in h.desk.alphas.values():
            for i in {*getattr(a, "w", ()), *getattr(a, "watch", ())}:
                if i.endswith(HL) and i not in h.desk.lg.instruments:
                    tab = tab or fee_table()
                    if i not in tab or h.instrument(i) is None:
                        continue
                    self.fees.table[i] = tab[i]
                    add(h.desk, i, tab)
                    h.desk.listen(a, i)
                    h.subscribe_all(i)
                    h.desk.j.log("universe", "strumento aggiunto: lo chiede un segnale", instrument=i, strategy=a.name)


class Arrears(Hook):
    """Paga il funding delle ore in cui il desk era fermo con posizioni aperte."""

    def __init__(self) -> None:
        self.x = Collector()

    def on_tick(self, h: Host, now: float) -> None:
        self.x.tick(h.desk, now)


def add(desk: Desk, i: str, tab: dict) -> None:
    cls, cl = classify(coin(i))
    desk.add_instrument(Instrument(i, cls, *tab[i], cluster=cl))


def alphas() -> list[tuple[object, str]]:
    """Le strategie in campo e lo stadio da cui partono. Chi non ha evidenza parte da un quarto della size."""
    u = config()
    pairs = [(iid(b), iid(a)) for a, b in u["cross_dex_pairs"] if b.startswith("io:") and a.startswith("xyz:")]
    return [(Momentum(), "PROBATION"), (Factory(), "INCUBATION"), (Swarm(), "INCUBATION"), (Shadow(), "INCUBATION"),
            (Rebound(), "INCUBATION"), (Carry(), "PROBATION"),
            (CrossMM(pairs, edge=6.0, hedge=1.0, life=4.0, tol=1.0, storm=0.75), "INCUBATION")]


def build(capital: float, fresh: bool, latency: float) -> tuple[LiveNode, Host]:
    if gate.mode() == "live":
        # Non esiste un client di ordini reali in questo repository: va scritto e collaudato dopo l'autorizzazione.
        raise SystemExit("DESK_MODE=live rifiutato: questo nodo sa operare solo in paper")
    gone = gate.scrub_live_secrets()
    j = Journal(VAR / "journal")
    kill = KillSwitch(VAR)
    br = NautilusBroker()
    desk = Desk(capital, br, j, kill, brake=Brake.from_file(DESK_LIMITS.target_daily_vol, ROOT / "config/freno.json"))
    tab = fee_table()
    fees = HyperliquidFees(dict(tab))
    al = alphas()
    want = [iid(c) for v in config()["hyperliquid"].values() for c in v] + [i for a, _ in al for i in a.instruments]
    for i in dict.fromkeys(want):
        if i in tab:
            add(desk, i, tab)
    for a, st in al:
        desk.add_alpha(a, st)
    f = STATE / "desk-hl.json"
    if f.exists() and not fresh:
        desk.load(orjson.loads(f.read_bytes()))
        j.log("resume", "stato precedente ricaricato: equity, posizioni ed evidenza ripartono da dove erano", equity=round(desk.lg.equity(), 2),
              positions=len(desk.lg.pos))
    for i in {i for _, i in desk.lg.pos}:
        if i not in desk.lg.instruments and i in tab:
            add(desk, i, tab)
    j.log("boot", "nodo paper in avvio: dati reali, ordini simulati", capital=desk.lg.capital, instruments=len(desk.lg.instruments),
          latency=latency, secrets_removed=gone or None, killed=kill.info)
    # il registro del desk scrive già ogni ordine col suo motivo: a Nautilus si chiedono solo gli avvisi, e di dimenticare gli ordini chiusi
    node = (LiveNode.builder("DESK", TraderId.from_str("DESK-001"), Environment.SANDBOX).with_reconciliation(False)
            .with_logging(LoggerConfig(stdout_level=LogLevel.WARNING, is_colored=False))
            .with_exec_engine_config(LiveExecutionEngineConfig(
                reconciliation=False, purge_closed_orders_interval_mins=5, purge_closed_orders_buffer_mins=10, purge_closed_positions_interval_mins=5,
                purge_closed_positions_buffer_mins=10, purge_account_events_interval_mins=5, purge_account_events_lookback_mins=30))
            .add_data_client(None, HyperliquidDataClientFactory(), HyperliquidDataClientConfig(
                environment=HyperliquidEnvironment.MAINNET, book_feed="l2", proxy_url=os.environ.get("HTTPS_PROXY")))
            .add_simulated_exec_client(HL, SandboxExecutionClientFactory(), SandboxExecutionClientConfig(
                venue=Venue.from_str(HL), starting_balances=[Money(desk.lg.capital, USDC)], account_id=AccountId.from_str("HYPERLIQUID-SANDBOX-001"),
                account_type=AccountType.MARGIN, default_leverage=Decimal(10), book_type=BookType.L2_MBP, fee_model=fees,
                latency_model=StaticLatencyModel(base_latency_nanos=int(latency * 1e9)), queue_position=True, liquidity_consumption=True))
            .build())
    host = Host(HostConfig(desk=desk, broker=br, hooks=(StateHook(), DynamicUniverse(fees), Arrears())))
    node.add_strategy(host)
    return node, host


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=0)
    ap.add_argument("--capital", type=float, default=75_000)
    ap.add_argument("--latency", type=float, default=0.5, help="ritardo simulato: feed + invio ordine, in secondi")
    ap.add_argument("--fresh", action="store_true", help="riparte da capo invece di riprendere lo stato salvato")
    a = ap.parse_args()
    refresh_fees(save_fees)
    node, host = build(a.capital, a.fresh, a.latency)
    h = node.handle()
    stopping = threading.Event()

    def stop(*_):
        if not stopping.is_set():
            stopping.set()
            h.stop()
    signal.signal(signal.SIGTERM, stop)
    if a.minutes:
        end = threading.Timer(a.minutes * 60, stop)
        end.daemon = True
        end.start()
    t0 = time.time()
    try:
        node.run()
    finally:
        host.desk.j.log("shutdown", "nodo fermato", secs=round(time.time() - t0), equity=round(host.desk.lg.equity(), 2))
        node.dispose()
        host.desk.j.close()


if __name__ == "__main__":
    main()
