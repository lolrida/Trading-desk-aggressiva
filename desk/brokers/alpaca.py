"""Azioni americane sul conto di prova Alpaca: prezzi veri della borsa IEX, ordini eseguiti dal loro simulatore.

Gli indirizzi sono scritti qui e sono solo quelli di prova; una chiave di un conto reale viene rifiutata prima di usarla.
Il piano gratuito dà 30 titoli in tempo reale e un collegamento solo.
A mercato chiuso non si apre nulla; una chiusura urgente resta in coda e parte all'apertura.
"""
from __future__ import annotations

import asyncio
import math
import time
from datetime import UTC, datetime

import aiohttp
import orjson

from ..data import net as N
from .venue import Refused, Venue

REST, ORDERS = "https://paper-api.alpaca.markets", "wss://paper-api.alpaca.markets/stream"
DATA, QUOTES = "https://data.alpaca.markets", "wss://stream.data.alpaca.markets/v2/iex"
UNIVERSE = ("NVDA", "MU", "GOOGL", "SNDK", "SKHY", "DRAM", "AAPL", "EWY", "PLTR", "NBIS", "META", "TSLA", "CRCL", "INTC", "AMZN", "MSTR", "AMD", "IREN", "CRWV", "MSFT",
            "COIN", "TSM", "CBRS", "ORCL", "MRNA", "AVGO", "MRVL", "RKLB", "NET", "HOOD")      # i 30 dello studio sul funding: hanno anche un perpetual liquido
OVER = {"canceled", "expired", "rejected", "done_for_day", "replaced", "suspended"}


def ts(s: str) -> float:
    return datetime.fromisoformat(s).timestamp()


class Alpaca(Venue):
    name, cls, suffix = "alpaca", "equity", ".ALPACA"
    KEYS = ("ALPACA_PAPER_KEY", "ALPACA_PAPER_SECRET")

    def __init__(self, net, k) -> None:
        super().__init__(net, k)
        self.next_open = self.next_close = 0.0
        self.syms: list[str] = []
        self.head = {"APCA-API-KEY-ID": k["ALPACA_PAPER_KEY"], "APCA-API-SECRET-KEY": k["ALPACA_PAPER_SECRET"]}

    async def call(self, method: str, path: str, body: dict | None = None, host: str = "", **q):
        b = await self.net.raw((host or REST) + path, method=method, tries=1 if method == "POST" else 4, params={k: str(v) for k, v in q.items()},
                               headers={**self.head, "Content-Type": "application/json"}, data=orjson.dumps(body) if body else None)
        return orjson.loads(b) if b else None

    # ------------------------------------------------------------------ conto
    async def login(self) -> str:
        if not self.k["ALPACA_PAPER_KEY"].startswith("PK"):
            raise Refused("la chiave Alpaca non è di un conto di prova: quelle di prova cominciano con PK")
        try:
            a = await self.call("GET", "/v2/account")
        except aiohttp.ClientResponseError as e:
            if e.status in (401, 403):
                raise Refused("Alpaca non riconosce le chiavi: rigenerale dal conto di prova") from e
            raise
        if a.get("trading_blocked") or a.get("account_blocked"):
            raise Refused("Alpaca ha bloccato il conto di prova")
        await self.clock()
        self.syms = [s for s, ok in zip(UNIVERSE, await asyncio.gather(*map(self.tradable, UNIVERSE))) if ok]
        return f"conto di prova Alpaca, {float(a['equity']):,.0f} {a.get('currency', 'USD')}, {len(self.syms)} titoli su {len(UNIVERSE)}, mercato {'aperto' if self.open else 'chiuso'}"

    async def tradable(self, s: str) -> bool:
        """Un simbolo sconosciuto farebbe rifiutare tutta la richiesta dei prezzi: meglio saperlo prima."""
        try:
            a = await self.call("GET", f"/v2/assets/{s}")
        except aiohttp.ClientResponseError as e:
            if e.status == 404:
                return False
            raise
        return a["status"] == "active" and a["tradable"]

    async def clock(self) -> None:
        c = await self.call("GET", "/v2/clock")
        self.open, self.next_open, self.next_close = bool(c["is_open"]), ts(c["next_open"]), ts(c["next_close"])

    async def positions(self) -> dict[str, float]:
        return {p["symbol"] + self.suffix: float(p["qty"]) for p in await self.call("GET", "/v2/positions")}

    def universe(self) -> dict[str, str]:
        return dict.fromkeys(self.syms, "equity")

    def fee(self, side: int, qty: float, px: float) -> float:
        """Nessuna commissione; sulle vendite SEC (20,60 dollari per milione da aprile 2026) e FINRA, arrotondate per eccesso."""
        return 3e-5 * qty * px + min(10.0, 2e-4 * qty) if side < 0 else 0.0

    # ------------------------------------------------------------------ ordini
    def quantize(self, iid: str, side: int, qty: float, px: float, kind: str) -> tuple[float, float]:
        t = 0.01 if px >= 1 else 0.0001
        k = math.floor(px / t + 1e-6) if side > 0 else math.ceil(px / t - 1e-6)
        return float(math.floor(qty + 1e-9)), round(k * t, 4)

    def submit(self, oid: str, iid: str, side: int, qty: float, px: float, kind: str, reduce_only: bool) -> None:
        if not self.open and not reduce_only:
            self.desk.j.log("cancel", "mercato chiuso: non apro posizioni", oid=oid, instrument=iid)
            self.later(self.desk.on_cancel, oid)
            return
        b = {"symbol": iid[:-len(self.suffix)], "qty": f"{qty:g}", "side": "buy" if side > 0 else "sell", "client_order_id": self.label(oid)}
        if not self.open:
            b |= {"type": "market", "time_in_force": "day"}                       # in coda per la prossima apertura
        else:
            b |= {"type": "limit", "limit_price": f"{px:g}", "time_in_force": "day" if kind == "maker" else "ioc"}
        self.go(self._submit(b))

    async def _submit(self, b: dict) -> None:
        cid = b["client_order_id"]
        try:
            self.order(await self.call("POST", "/v2/orders", b))
        except aiohttp.ClientResponseError as e:
            if e.status in (400, 401, 403, 404) or e.status == 422 and "unique" not in e.message:
                self.done(cid, rejected=True, why=e.message[:200] or f"errore {e.status}")
            else:
                await self.find(cid, repr(e))
        except (RuntimeError, OSError, TimeoutError, aiohttp.ClientError) as e:     # non si sa se è arrivato: si chiede, non si rimanda
            await self.find(cid, repr(e))

    async def find(self, cid: str, why: str) -> None:
        for k in range(5):
            try:
                return self.order(await self.call("GET", "/v2/orders:by_client_order_id", client_order_id=cid))
            except aiohttp.ClientResponseError as e:
                if e.status == 404 and k:
                    break
            except Exception as e:
                why = repr(e)
            await asyncio.sleep(1 + k)
        self.done(cid, rejected=True, why=f"ordine mai arrivato: {why[:150]}")

    def cancel(self, oid: str) -> None:
        if oid in self.cid:
            self.go(self._cancel(self.cid[oid]))

    async def _cancel(self, cid: str) -> None:
        for _ in range(50):                                                         # la conferma dell'invio può essere ancora in viaggio
            if cid in self.ref:
                break
            await asyncio.sleep(0.1)
        try:
            await self.call("DELETE", f"/v2/orders/{self.ref[cid]}")
        except (KeyError, aiohttp.ClientResponseError):
            pass                                                                    # già concluso: sotto si guarda come
        await asyncio.sleep(0.3)
        await self.find(cid, "annullamento senza conferma")

    def order(self, o: dict) -> None:
        """Un ordine come lo descrive Alpaca, da qualunque strada arrivi."""
        cid = o["client_order_id"]
        if not cid.startswith("desk-"):
            return
        self.ref[cid] = o["id"]
        q = float(o.get("filled_qty") or 0)
        if q:
            self.book(cid, o["symbol"] + self.suffix, 1 if o["side"] == "buy" else -1, q, float(o["filled_avg_price"]))
        if o["status"] in OVER:
            self.done(cid, rejected=o["status"] == "rejected", why="rifiutato da Alpaca")
        if o["status"] in OVER | {"filled"}:
            self.ref.pop(cid, None)
            if cid in self.sent:
                self.sent[cid]["end"] = True

    async def recover(self, since: float) -> None:
        """Ordini mandati prima di un riavvio: si contabilizza ciò che è stato eseguito e si annulla ciò che è rimasto."""
        first = min([since, *(e["ts"] for e in self.sent.values() if not e["end"])])    # un ordine in coda può essere molto più vecchio
        t = datetime.fromtimestamp(first - 300, UTC).isoformat()
        for o in await self.call("GET", "/v2/orders", status="all", after=t, limit=500, direction="asc"):
            self.order(o)
            cid = o["client_order_id"]
            if cid.startswith("desk-") and o["status"] not in OVER | {"filled"} and not any(c == cid for c in self.cid.values()):
                await self._cancel(cid)

    # ------------------------------------------------------------------ flussi
    async def run(self, stop: asyncio.Event) -> None:
        async with asyncio.TaskGroup() as g:
            for f in (self.quotes, self.updates, self.hours):
                g.create_task(self.keep(f, stop))

    async def hours(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            await self.clock()
            now = time.time()
            edge = min(t for t in (self.next_open, self.next_close, now + 60) if t > now)     # subito dopo l'apertura e la chiusura si ricontrolla
            await asyncio.sleep(min(60, edge - now + 0.5))

    def listed(self) -> list[str]:
        return [i[:-len(self.suffix)] for i in self.desk.lg.instruments][:self.MAX]

    async def quotes(self, stop: asyncio.Event) -> None:
        syms = self.listed()
        if not syms:
            self.link = True
            await stop.wait()
            return
        r = await self.call("GET", "/v2/stocks/quotes/latest", host=DATA, symbols=",".join(syms), feed="iex")
        for s, q in r["quotes"].items():
            self.quote(s + self.suffix, float(q["bp"]), float(q["ap"]), ts(q["t"]))
        try:
            async with self.net.s.ws_connect(QUOTES, proxy=N.PROXY, heartbeat=10, headers=N.UA) as w:
                await self.say(w, None, "connected")
                await self.say(w, {"action": "auth", "key": self.head["APCA-API-KEY-ID"], "secret": self.head["APCA-API-SECRET-KEY"]}, "authenticated")
                await w.send_str(orjson.dumps({"action": "subscribe", "quotes": syms}).decode())
                self.link = True
                async for m in w:
                    if stop.is_set() or m.type not in (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY):
                        break
                    for x in orjson.loads(m.data):
                        if x["T"] == "q":
                            self.quote(x["S"] + self.suffix, float(x["bp"]), float(x["ap"]), ts(x["t"]))
                        elif x["T"] == "error":
                            raise RuntimeError(f"{x.get('code')} {x.get('msg')}")
        finally:
            self.link = False

    @staticmethod
    async def say(w, msg: dict | None, want: str) -> None:
        if msg:
            await w.send_str(orjson.dumps(msg).decode())
        x = orjson.loads((await w.receive(timeout=10)).data)[0]
        if x["T"] != "success" or x["msg"] != want:
            raise RuntimeError(f"atteso {want}, arrivato {x}")

    async def updates(self, stop: asyncio.Event) -> None:
        async with self.net.s.ws_connect(ORDERS, proxy=N.PROXY, heartbeat=10, headers=N.UA) as w:
            await w.send_str(orjson.dumps({"action": "authenticate", "data": {"key_id": self.head["APCA-API-KEY-ID"], "secret_key": self.head["APCA-API-SECRET-KEY"]}}).decode())
            x = orjson.loads((await w.receive(timeout=10)).data)
            if x.get("data", {}).get("status") != "authorized":
                raise RuntimeError("accesso agli ordini rifiutato")
            await w.send_str(orjson.dumps({"action": "listen", "data": {"streams": ["trade_updates"]}}).decode())
            for oid in list(self.desk.orders):                                      # ciò che è successo mentre il collegamento era giù
                if oid in self.cid:
                    await self.find(self.cid[oid], "")
            async for m in w:
                if stop.is_set() or m.type not in (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY):
                    break
                x = orjson.loads(m.data)
                if x.get("stream") == "trade_updates":
                    self.order(x["data"]["order"])
