"""Prezzo spot in tempo reale da più exchange: serve come stima del prezzo Chainlink usato da Polymarket."""
from __future__ import annotations

import asyncio
import os
import statistics
import time

import aiohttp
import orjson


class SpotFeed:
    """mid[(fonte, asset)] = (prezzo, ts). `px(asset)` è la mediana delle fonti fresche."""

    def __init__(self, assets: tuple[str, ...]) -> None:
        self.assets = assets
        self.mid: dict[tuple[str, str], tuple[float, float]] = {}
        self.reconnects = 0

    def px(self, asset: str, max_age: float = 5.0) -> float:
        now = time.time()
        v = [p for (_, a), (p, t) in self.mid.items() if a == asset and now - t < max_age]
        return statistics.median(v) if v else float("nan")

    def src(self, name: str, asset: str, max_age: float = 5.0) -> float:
        p, t = self.mid.get((name, asset), (float("nan"), 0.0))
        return p if time.time() - t < max_age else float("nan")

    async def _loop(self, name: str, url: str, sub: list[dict], handler, stop: asyncio.Event, ping: str | None = None) -> None:
        px = os.environ.get("HTTPS_PROXY")
        while not stop.is_set():
            try:
                async with aiohttp.ClientSession() as s, s.ws_connect(url, proxy=px, heartbeat=15, max_msg_size=0) as ws:
                    for x in sub:
                        await ws.send_json(x)
                    tp = time.time()
                    while not stop.is_set():
                        m = await ws.receive(timeout=30)
                        if m.type != aiohttp.WSMsgType.TEXT:
                            break
                        if ping and time.time() - tp > 20:
                            await ws.send_str(ping)
                            tp = time.time()
                        if m.data[:1] in "[{":
                            handler(name, orjson.loads(m.data))
            except (TimeoutError, aiohttp.ClientError, OSError):
                pass
            self.reconnects += 1
            await asyncio.sleep(1)

    def _coinbase(self, name: str, d: dict) -> None:
        if d.get("type") == "ticker" and d.get("best_bid"):
            self.mid[(name, d["product_id"].split("-")[0].lower())] = ((float(d["best_bid"]) + float(d["best_ask"])) / 2, time.time())

    def _bitget(self, name: str, d: dict) -> None:
        for x in d.get("data") or []:
            if x.get("bidPr"):
                self.mid[(name, x["instId"].removesuffix("USDT").lower())] = ((float(x["bidPr"]) + float(x["askPr"])) / 2, time.time())

    def _kraken(self, name: str, d: dict) -> None:
        if d.get("channel") == "ticker":
            for x in d.get("data") or []:
                self.mid[(name, x["symbol"].split("/")[0].lower())] = ((float(x["bid"]) + float(x["ask"])) / 2, time.time())

    async def run(self, stop: asyncio.Event) -> None:
        up = [a.upper() for a in self.assets]
        await asyncio.gather(
            self._loop("coinbase", "wss://ws-feed.exchange.coinbase.com",
                       [{"type": "subscribe", "product_ids": [f"{a}-USD"], "channels": ["ticker"]} for a in up], self._coinbase, stop),
            self._loop("bitget", "wss://ws.bitget.com/v2/ws/public",
                       [{"op": "subscribe", "args": [{"instType": "SPOT", "channel": "ticker", "instId": f"{a}USDT"} for a in up]}],
                       self._bitget, stop, ping="ping"),
            self._loop("kraken", "wss://ws.kraken.com/v2",
                       [{"method": "subscribe", "params": {"channel": "ticker", "symbol": [f"{a}/USD"], "event_trigger": "bbo"}} for a in up],
                       self._kraken, stop),
        )
