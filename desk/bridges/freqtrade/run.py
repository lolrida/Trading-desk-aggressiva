"""Avvia Freqtrade in dry-run sui segnali del desk, nel suo ambiente e nella sua cartella.

    envs/desk/bin/python -m desk.bridges.freqtrade.run --minutes 5      # prova breve, poi confronto con il nodo principale
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sqlite3
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HOME = ROOT / "var/bridges/freqtrade"
PASS = ("PATH", "LANG", "LC_ALL", "TZ", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE")


def config(name: str) -> Path:
    w = json.loads((ROOT / f"var/signals/{name}.json").read_text())["weights"]
    pairs = [f"{k.split('-USD-PERP')[0].upper()}/USDC:USDC" for k in w if ":" not in k]
    net = {"enableRateLimit": True, "options": {"fetchMarkets": {"types": ["swap"]}, "hip3TokensByName": {}}} | ({"httpsProxy": p} if (p := os.environ.get("HTTPS_PROXY")) else {})
    c = {"dry_run": True, "dry_run_wallet": 75_000, "stake_currency": "USDC", "stake_amount": "unlimited", "tradable_balance_ratio": 0.99, "max_open_trades": len(pairs),
         "trading_mode": "futures", "margin_mode": "isolated", "timeframe": "1h", "fee": 0.00045, "cancel_open_orders_on_exit": True, "initial_state": "running",
         "unfilledtimeout": {"entry": 5, "exit": 5, "unit": "minutes"}, "entry_pricing": {"price_side": "other", "use_order_book": True, "order_book_top": 1},
         "exit_pricing": {"price_side": "other", "use_order_book": True, "order_book_top": 1}, "order_types": {"entry": "market", "exit": "market", "stoploss": "market", "stoploss_on_exchange": False},
         "exchange": {"name": "hyperliquid", "key": "", "secret": "", "pair_whitelist": pairs, "pair_blacklist": [], "enable_ws": False, "ccxt_config": net, "ccxt_async_config": net},
         "pairlists": [{"method": "StaticPairList"}], "strategy": "DeskSignals", "strategy_path": str(Path(__file__).parent), "user_data_dir": str(HOME), "db_url": f"sqlite:///{HOME}/{name}.sqlite",
         "internals": {"process_throttle_secs": 10}}
    HOME.mkdir(parents=True, exist_ok=True)
    f = HOME / f"{name}.config.json"
    f.write_text(json.dumps(c, indent=1))
    return f


def env(name: str) -> dict[str, str]:
    return {k: os.environ[k] for k in PASS if k in os.environ} | {"HOME": str(HOME), "DESK_ROOT": str(ROOT), "DESK_SIGNAL": name}


def compare(name: str) -> None:
    c = sqlite3.connect(HOME / f"{name}.sqlite")
    ft = {p.split("/")[0]: (-a if s else a) * r for p, a, s, r in c.execute("SELECT pair, amount, is_short, open_rate FROM trades WHERE is_open=1")}
    st = json.loads((ROOT / "var/state/status-hl.json").read_text())
    me = {p["instrument"].split("-USD-PERP")[0].upper(): p["notional"] for p in st["positions"] if p["strategy"] == name}
    print(f"{'moneta':8s} {'freqtrade':>10s} {'desk':>10s}")
    for k in sorted(set(ft) | set(me), key=lambda k: -abs(me.get(k, ft.get(k, 0)))):
        print(f"{k:8s} {ft.get(k, 0):+10,.0f} {me.get(k, 0):+10,.0f}")
    print(f"{len(ft)} posizioni in Freqtrade, {len(me)} nel desk; lordo ${sum(map(abs, ft.values())):,.0f} contro ${sum(map(abs, me.values())):,.0f}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--signal", default="momentum")
    ap.add_argument("--minutes", type=float, default=0)
    a = ap.parse_args()
    f = config(a.signal)
    end = time.time() + a.minutes * 60 if a.minutes else float("inf")
    p, off = None, []
    signal.signal(signal.SIGTERM, lambda *_: off.append(1))
    while time.time() < end and not off:
        if p is None or p.poll() is not None:                       # l'exchange rifiuta le raffiche: si riprova con calma
            if p is not None:
                time.sleep(15)
            p = subprocess.Popen([str(ROOT / "envs/freqtrade/bin/freqtrade"), "trade", "--dry-run", "-c", str(f), "--logfile", str(HOME / f"{a.signal}.log")], cwd=HOME, env=env(a.signal),
                                 stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        time.sleep(1)
    if p.poll() is None:
        p.terminate()
        p.wait(60)
        compare(a.signal)


if __name__ == "__main__":
    main()
