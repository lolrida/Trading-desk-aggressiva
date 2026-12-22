"""Registratore L2: quotes, trade, profondità a 10 livelli, mark/index/funding su catalogo Parquet.

Il catalogo prodotto è rigiocabile tal quale nel BacktestNode di Nautilus, quindi il layer
intraday viene testato con lo stesso motore con cui gira in paper.

    envs/nautilus/bin/python -m desk.nt.recorder --minutes 600
"""
from __future__ import annotations

import argparse
import os
import threading
import time
from pathlib import Path

import yaml
from nautilus_trader.adapters.hyperliquid import (HyperliquidDataClientConfig, HyperliquidDataClientFactory,
                                                  HyperliquidEnvironment)
from nautilus_trader.common import Environment
from nautilus_trader.config import StrategyConfig
from nautilus_trader.live import LiveNodeBuilder, LiveNodeConfig
from nautilus_trader.model import BookType, InstrumentId, TraderId
from nautilus_trader.persistence import DataCatalogConfig, RotationConfig, StreamingConfig
from nautilus_trader.trading import Strategy

ROOT = Path(__file__).resolve().parents[2]


def hl_instrument(coin: str) -> InstrumentId:
    return InstrumentId.from_str(f"{coin}-USD-PERP.HYPERLIQUID")


def universe() -> list[str]:
    u = yaml.safe_load((ROOT / "config/universe.yaml").read_text())
    coins = [c for group in u["hyperliquid"].values() for c in group]
    for a, b in u.get("cross_dex_pairs", []):
        coins += [c for c in (a, b) if c not in coins]
    return coins


class RecorderConfig(StrategyConfig):
    """Le classi config v2 passano da __new__ in Rust: i campi custom vanno solo per keyword."""

    def __init__(self, *, coins: list[str], stats: Path, **_kwargs):
        super().__init__()
        self.coins, self.stats = coins, stats


class Recorder(Strategy):
    """Si limita a sottoscrivere: la persistenza la fa lo StreamingConfig del nodo."""

    def __init__(self, config: RecorderConfig):
        super().__init__()
        self.coins, self.stats, self.n, self.t0 = config.coins, config.stats, {}, time.time()

    def on_start(self) -> None:
        for c in self.coins:
            i = hl_instrument(c)
            if self.cache.instrument(i) is None:
                print("strumento assente:", c, flush=True)
                continue
            self.subscribe_quotes(i)
            self.subscribe_trades(i)
            self.subscribe_book_depth(i, BookType.L2_MBP)
            self.subscribe_mark_prices(i)
            self.subscribe_index_prices(i)
            self.subscribe_funding_rates(i)

    def _hit(self, kind: str) -> None:
        self.n[kind] = self.n.get(kind, 0) + 1
        tot = sum(self.n.values())
        if tot % 2000 == 0:
            self.stats.write_text(f"{int(time.time() - self.t0)}s {self.n}\n")

    def on_quote(self, q) -> None: self._hit("quote")
    def on_trade(self, t) -> None: self._hit("trade")
    def on_book_depth(self, d) -> None: self._hit("depth")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=600)
    ap.add_argument("--out", default=str(ROOT / "var/tape"))
    ap.add_argument("--coins", nargs="*")
    a = ap.parse_args()
    out = Path(a.out)
    (out / "stream").mkdir(parents=True, exist_ok=True)
    (out / "catalog").mkdir(parents=True, exist_ok=True)
    cfg = LiveNodeConfig(
        environment=Environment.SANDBOX,
        trader_id=TraderId.from_str("RECORDER-001"),
        streaming=StreamingConfig(
            writer_path=str(out / "stream"),
            catalog=DataCatalogConfig(path=str(out / "catalog")),
            rotation_config=RotationConfig.interval(600 * 10**9),
            promotion_interval_ms=300_000,
            delete_feather_after_promotion=True,
        ),
    )
    node = (
        LiveNodeBuilder.from_config("RECORDER", cfg)
        .with_reconciliation(False)
        .add_data_client(None, HyperliquidDataClientFactory(), HyperliquidDataClientConfig(
            environment=HyperliquidEnvironment.MAINNET, book_feed="l2", proxy_url=os.environ.get("HTTPS_PROXY")))
        .build()
    )
    node.add_strategy(Recorder(RecorderConfig(coins=a.coins or universe(), stats=out / "stats.txt")))
    handle = node.handle()
    end = threading.Timer(a.minutes * 60, handle.stop)
    end.daemon = True                                        # altrimenti dopo uno stop il processo resta in vita fino all'ora prevista
    end.start()
    try:
        node.run()
    finally:
        node.dispose()  # la promozione finale Feather -> catalogo avviene alla chiusura


if __name__ == "__main__":
    main()
