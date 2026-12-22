"""Strategia Freqtrade che segue i pesi scritti dal desk. Serve da seconda opinione sull'esecuzione, solo in dry-run."""
import json
import os
import time
from datetime import datetime
from pathlib import Path

from pandas import DataFrame

from freqtrade.persistence import Trade
from freqtrade.strategy import IStrategy

ROOT = Path(os.environ["DESK_ROOT"])
FILE = ROOT / "var/signals" / f"{os.environ.get('DESK_SIGNAL', 'momentum')}.json"
GROSS = 0.8 * 0.5                       # stessa leva di base e stesso stadio del desk
MAX_AGE = 36 * 3600


def weights() -> dict[str, float]:
    """{"BTC": 0.05, ...}; vuoto se il segnale è vecchio: meglio fermi che ciechi."""
    try:
        x = json.loads(FILE.read_text())
    except (OSError, ValueError):
        return {}
    return {k.split("-USD-PERP")[0].upper(): v for k, v in x["weights"].items()} if time.time() - x["ts"] < MAX_AGE else {}


class DeskSignals(IStrategy):
    INTERFACE_VERSION = 3
    timeframe = "1h"
    can_short = True
    process_only_new_candles = False
    startup_candle_count = 1
    minimal_roi = {"0": 100.0}
    stoploss = -0.25                     # rete di sicurezza: il rischio vero lo controlla il desk
    position_adjustment_enable = True
    use_exit_signal = True

    def bot_start(self, **kwargs) -> None:
        if not self.config["dry_run"]:
            raise SystemExit("questa strategia gira solo in dry-run")

    def w(self, pair: str) -> float:
        return weights().get(pair.split("/")[0], 0.0)

    def populate_indicators(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        return dataframe

    def populate_entry_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        w = self.w(metadata["pair"])
        dataframe["enter_long"], dataframe["enter_short"] = int(w > 0.002), int(w < -0.002)
        dataframe["enter_tag"] = f"peso {w:+.3f}"
        return dataframe

    def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        w = self.w(metadata["pair"])
        dataframe["exit_long"], dataframe["exit_short"] = int(w <= 0.002), int(w >= -0.002)
        return dataframe

    def capital(self) -> float:
        return self.wallets.get_total_stake_amount() if self.wallets else self.config["dry_run_wallet"]

    def custom_stake_amount(self, pair: str, current_time: datetime, current_rate: float, proposed_stake: float, min_stake: float | None, max_stake: float,
                            leverage: float, entry_tag: str | None, side: str, **kwargs) -> float:
        s = abs(self.w(pair)) * GROSS * self.capital()
        return 0.0 if min_stake and s < min_stake else min(s, max_stake)

    def adjust_trade_position(self, trade: Trade, current_time: datetime, current_rate: float, current_profit: float, min_stake: float | None, max_stake: float,
                              current_entry_rate: float, current_exit_rate: float, current_entry_profit: float, current_exit_profit: float, **kwargs):
        w = self.w(trade.pair)
        if w == 0 or (w < 0) != trade.is_short or (current_time - trade.date_last_filled_utc).total_seconds() < 3600:
            return None
        gap = abs(w) * GROSS * self.capital() - trade.stake_amount
        return gap if abs(gap) > max(min_stake or 10, 0.10 * trade.stake_amount) else None

    def leverage(self, pair: str, current_time: datetime, current_rate: float, proposed_leverage: float, max_leverage: float, entry_tag: str | None, side: str, **kwargs) -> float:
        return 1.0
