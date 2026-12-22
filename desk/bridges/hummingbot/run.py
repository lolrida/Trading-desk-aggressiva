"""Hummingbot in paper trading, senza interfaccia, nella sua cartella. Serve da banco di prova per il market making spot.

    envs/hummingbot/bin/python -m desk.bridges.hummingbot.run --exchange kraken --pair ETH-USDT --minutes 10

Usa lo script simple_pmm della distribuzione: un ordine per lato intorno al prezzo medio, rinnovato ogni 15 secondi.
Senza chiavi: esistono solo i conti simulati di Hummingbot.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HOME = ROOT / "var/bridges/hummingbot"


def isolate() -> None:
    """Configurazione, log e dati nella cartella del ponte invece che dentro il pacchetto installato."""
    import aiohttp
    import hummingbot
    pkg = Path(hummingbot.__file__).parent
    for d in ("conf/connectors", "conf/strategies", "conf/controllers", "conf/scripts", "logs", "data", "scripts", "controllers"):
        (HOME / d).mkdir(parents=True, exist_ok=True)
    (HOME / "scripts/__init__.py").touch()
    if not (HOME / "hummingbot").exists():
        (HOME / "hummingbot").symlink_to(pkg)
    hummingbot.root_path = lambda: HOME
    hummingbot.set_prefix_path(str(HOME))
    sys.path.insert(0, str(HOME))
    os.chdir(HOME)
    old = aiohttp.ClientSession.__init__

    def init(self, *a, **k):                      # dove la rete passa da un proxy, aiohttp lo usa solo se glielo si dice
        k.setdefault("trust_env", True)
        old(self, *a, **k)
    aiohttp.ClientSession.__init__ = init


async def run(a: argparse.Namespace) -> None:
    from hummingbot.client.config.client_config_map import AnonymizedMetricsDisabledMode
    from hummingbot.client.config.config_crypt import ETHKeyFileSecretManger, store_password_verification
    from hummingbot.client.config.config_helpers import load_client_config_map_from_file
    from hummingbot.client.config.security import Security
    from hummingbot.client.runner import bootstrap_application, load_and_start_strategy
    shutil.copy(ROOT / "vendor/hummingbot/scripts/simple_pmm.py", HOME / "scripts/simple_pmm.py")
    (HOME / "conf/scripts/desk_pmm.yml").write_text(
        f"script_file_name: simple_pmm.py\ncontrollers_config: []\nexchange: {a.exchange}_paper_trade\ntrading_pair: {a.pair}\n"
        f"order_amount: {a.size}\nbid_spread: {a.spread}\nask_spread: {a.spread}\norder_refresh_time: 15\nprice_type: mid\n")
    sm = ETHKeyFileSecretManger("solo-paper")      # protegge un archivio di chiavi che resta vuoto
    if Security.new_password_required():
        store_password_verification(sm)
    cfg = load_client_config_map_from_file()
    cfg.paper_trade.paper_trade_exchanges = [a.exchange]
    cfg.anonymized_metrics_mode = AnonymizedMetricsDisabledMode()          # nessun dato d'uso esce dal desk
    hb = await bootstrap_application(cfg, sm, headless=True, mqtt_autostart=False)
    if hb is None or not await load_and_start_strategy(hb, v2_conf="desk_pmm.yml", headless=True):
        raise SystemExit("Hummingbot non è partito: vedi var/bridges/hummingbot/logs")
    await asyncio.sleep(a.minutes * 60)
    c = next(iter(hb.trading_core.connector_manager.connectors.values()))
    print(f"connesso: {c.ready}; ordini attivi {len(c.limit_orders)}; prezzo medio {c.get_mid_price(a.pair)}")
    await hb.trading_core.stop_strategy()


def report() -> None:
    f = max((HOME / "data").glob("*.sqlite"), key=lambda p: p.stat().st_mtime, default=None)
    if f is None:
        print("nessun archivio di operazioni")
        return
    c = sqlite3.connect(f)
    n = c.execute('SELECT COUNT(*) FROM "Order"').fetchone()[0]
    t = c.execute("SELECT trade_type, COUNT(*), SUM(amount), SUM(price*amount) FROM TradeFill GROUP BY 1").fetchall()
    print(f"{n} ordini simulati; scambi: {t or 'nessuno'} (importi in unità di Hummingbot, 1e6 = 1)")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--exchange", default="kraken")
    ap.add_argument("--pair", default="ETH-USDT")
    ap.add_argument("--size", type=float, default=0.05)
    ap.add_argument("--spread", type=float, default=0.0005)
    ap.add_argument("--minutes", type=float, default=10)
    a = ap.parse_args()
    isolate()
    try:
        asyncio.run(asyncio.wait_for(run(a), a.minutes * 60 + 120))
    finally:
        report()
    os._exit(0)                                    # alcuni thread di Hummingbot non finiscono da soli


if __name__ == "__main__":
    main()
