"""Polymarket: metadati (Gamma), storico prezzi (CLOB) e book in tempo reale. Nessuna chiave richiesta."""
from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass, field

import aiohttp
import orjson

from .net import Net

GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"
DATA = "https://data-api.polymarket.com/v2"
WS = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
HDR = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
SECS = {"5m": 300, "15m": 900, "1h": 3600, "4h": 14400}


def fee(p: float, rate: float, exponent: float = 1.0) -> float:
    """Fee taker per quota, in dollari: rate * (p * (1 - p)) ^ esponente. I maker non pagano."""
    return rate * (p * (1 - p)) ** exponent


@dataclass
class Market:
    slug: str
    cond: str
    up: str                        # token del primo esito ("Up" o "Yes")
    dn: str
    start: float
    end: float
    rate: float
    tick: float = 0.01
    min_size: float = 5.0
    question: str = ""
    neg_risk: bool = False
    resolved: float | None = None  # valore finale del token `up`
    extra: dict = field(default_factory=dict)


def iso(s: str | None) -> float:
    from datetime import datetime
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() if s else 0.0


def parse_market(m: dict) -> Market | None:
    try:
        t = orjson.loads(m["clobTokenIds"])
        px = orjson.loads(m.get("outcomePrices") or "[]")
        done = None
        if m.get("closed") and len(px) == 2 and {float(px[0]), float(px[1])} == {0.0, 1.0}:
            done = float(px[0])
        fs = m.get("feeSchedule") or {}
        return Market(m["slug"], m["conditionId"], t[0], t[1], iso(m.get("eventStartTime") or m.get("startDate")), iso(m.get("endDate")),
                      float(fs.get("rate") or 0.0) if m.get("feesEnabled", True) else 0.0, float(m.get("orderPriceMinTickSize") or 0.01),
                      float(m.get("orderMinSize") or 5), m.get("question", ""), bool(m.get("negRisk")), done)
    except (KeyError, IndexError, ValueError, TypeError):
        return None


async def event(net: Net, slug: str) -> dict | None:
    r = await net.json(f"{GAMMA}/events?slug={slug}", headers=HDR)
    return r[0] if r else None


async def updown(net: Net, asset: str, tf: str, start: int) -> Market | None:
    e = await event(net, f"{asset}-updown-{tf}-{start}")
    return parse_market(e["markets"][0]) if e and e.get("markets") else None


async def history(net: Net, token: str, start: int, end: int, bucket: int = 60) -> list[tuple[int, float]]:
    """Prezzo (mid) a intervalli regolari. L'API v2 non scende sotto i 60 secondi.

    Attenzione: se il mercato è risolto, l'API aggiunge in coda l'esito finale con l'orario schiacciato su
    `end` e `resolution_seconds` = 0. Qui si scarta, altrimenti un backtest vedrebbe il futuro.
    """
    out, cur = [], ""
    while True:
        r = await net.json(f"{DATA}/prices-history?token_id={token}&start={start}&end={end}&bucket_seconds={bucket}&limit=1000{cur}", headers=HDR)
        out += [(x["timestamp"], x["price"]) for x in r.get("data", []) if x.get("resolution_seconds") != 0 and start <= x["timestamp"] <= end]
        nxt = (r.get("pagination") or {}).get("next_cursor")
        if not nxt or not r.get("data"):
            return out
        cur = f"&cursor={nxt}"


class Book:
    """Book L2 di un token, ricostruito da snapshot e variazioni."""
    __slots__ = ("bids", "asks", "ts")

    def __init__(self) -> None:
        self.bids: dict[float, float] = {}
        self.asks: dict[float, float] = {}
        self.ts = 0.0

    def snapshot(self, d: dict) -> None:
        self.bids = {float(x["price"]): float(x["size"]) for x in d["bids"]}
        self.asks = {float(x["price"]): float(x["size"]) for x in d["asks"]}

    def change(self, side: str, px: float, sz: float) -> None:
        b = self.bids if side == "BUY" else self.asks
        if sz <= 0:
            b.pop(px, None)
        else:
            b[px] = sz

    def top(self) -> tuple[float, float, float, float]:
        """bid, quantità, ask, quantità (nan se il lato è vuoto)."""
        nan = float("nan")
        b, a = max(self.bids, default=nan), min(self.asks, default=nan)
        return b, self.bids.get(b, 0.0), a, self.asks.get(a, 0.0)

    def cost(self, qty: float, buy: bool = True) -> tuple[float, float]:
        """(quantità eseguibile, prezzo medio) camminando il book."""
        lv = sorted(self.asks.items()) if buy else sorted(self.bids.items(), reverse=True)
        got = paid = 0.0
        for px, sz in lv:
            q = min(sz, qty - got)
            got += q
            paid += q * px
            if got >= qty - 1e-9:
                break
        return got, paid / got if got else float("nan")


class PolyFeed:
    """Mantiene i book dei token richiesti, con riconnessione automatica."""

    def __init__(self, on_trade=None, on_book=None) -> None:
        self.books: dict[str, Book] = {}
        self.want: set[str] = set()
        self.on_trade, self.on_book = on_trade, on_book
        self.last = 0.0
        self.reconnects = self.errors = 0
        self.why = ""                                 # ultimo messaggio che non si è riusciti a leggere
        self._ws = None

    async def subscribe(self, tokens: list[str]) -> None:
        new = [t for t in tokens if t not in self.want]
        self.want.update(new)
        for t in new:
            self.books[t] = Book()
        if new and self._ws is not None and not self._ws.closed:
            await self._ws.send_json({"assets_ids": new, "operation": "subscribe"})

    async def unsubscribe(self, tokens: list[str]) -> None:
        old = [t for t in tokens if t in self.want]
        for t in old:
            self.want.discard(t)
            self.books.pop(t, None)
        if old and self._ws is not None and not self._ws.closed:
            await self._ws.send_json({"assets_ids": old, "operation": "unsubscribe"})

    def _handle(self, x: dict, now: float) -> None:
        k = x.get("event_type")
        if k == "price_change":
            for c in x["price_changes"]:
                b = self.books.get(c["asset_id"])
                if b is not None:
                    b.change(c["side"], float(c["price"]), float(c["size"]))
                    b.ts = now
                    if self.on_book:
                        self.on_book(c["asset_id"], b)
        elif k == "book":
            b = self.books.get(x["asset_id"])
            if b is not None:
                b.snapshot(x)
                b.ts = now
                if self.on_book:
                    self.on_book(x["asset_id"], b)
        elif k == "last_trade_price" and self.on_trade:
            self.on_trade(x["asset_id"], float(x["price"]), float(x["size"]), 1 if x["side"] == "BUY" else -1, now)

    async def run(self, stop: asyncio.Event) -> None:
        px = os.environ.get("HTTPS_PROXY")
        while not stop.is_set():
            try:
                async with aiohttp.ClientSession(headers=HDR) as s, s.ws_connect(WS, proxy=px, heartbeat=10, max_msg_size=0) as ws:
                    self._ws = ws
                    for b in self.books.values():
                        b.bids.clear()
                        b.asks.clear()
                    await ws.send_json({"assets_ids": sorted(self.want), "type": "market"})
                    while not stop.is_set():
                        m = await ws.receive(timeout=30)
                        if m.type != aiohttp.WSMsgType.TEXT:
                            break
                        if m.data[:1] not in "[{":
                            continue
                        now = time.time()
                        d = orjson.loads(m.data)
                        for x in d if isinstance(d, list) else (d,):
                            self._handle(x, now)
                        self.last = now               # vale come segno di vita solo se il messaggio si è capito
            except (TimeoutError, aiohttp.ClientError, OSError):
                pass
            except Exception as e:                    # un messaggio illeggibile non deve lasciare le posizioni senza prezzi
                self.errors += 1
                self.why = repr(e)[:200]
            self._ws = None
            self.reconnects += 1
            await asyncio.sleep(1)
