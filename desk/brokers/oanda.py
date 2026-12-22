"""Forex sul conto di prova OANDA (practice): prezzi in streaming, ordini eseguiti dal loro simulatore.

Gli indirizzi sono scritti qui e sono solo quelli di prova: un token di un conto reale lì non funziona.
Si usano solo strumenti quotati in dollari, così quantità per prezzo è già un importo in dollari.
Il costo è lo spread; il finanziamento notturno si contabilizza quando OANDA lo addebita.
"""
from __future__ import annotations

import asyncio
import math

import aiohttp
import orjson

from ..data import net as N
from .venue import CID, Refused, Venue

REST, STREAM = "https://api-fxpractice.oanda.com", "https://stream-fxpractice.oanda.com"
UNIVERSE = {"EUR_USD": "fx", "GBP_USD": "fx", "AUD_USD": "fx", "NZD_USD": "fx", "XAU_USD": "commodity", "SPX500_USD": "index", "NAS100_USD": "index"}


class Oanda(Venue):
    name, cls, suffix = "oanda", "fx", ".OANDA"
    KEYS = ("OANDA_PRACTICE_TOKEN", "OANDA_PRACTICE_ACCOUNT")

    def __init__(self, net, k) -> None:
        super().__init__(net, k)
        self.head = {"Authorization": f"Bearer {k['OANDA_PRACTICE_TOKEN']}", "Accept-Datetime-Format": "UNIX", "Content-Type": "application/json"}
        self.acc = f"/v3/accounts/{k['OANDA_PRACTICE_ACCOUNT']}"
        self.tx, self.ccy = "", "USD"
        self.meta: dict[str, dict] = {}
        self.live: dict[str, bool] = {}
        self.queue: list[dict] = []                       # chiusure chieste a mercato fermo: partono alla riapertura

    async def call(self, method: str, path: str, body: dict | None = None, **q):
        b = await self.net.raw(REST + self.acc + path, method=method, tries=1 if method == "POST" else 4, params=q, headers=self.head, data=orjson.dumps(body) if body else None)
        return orjson.loads(b)

    # ------------------------------------------------------------------ conto
    async def login(self) -> str:
        try:
            a = (await self.call("GET", "/summary"))["account"]
        except aiohttp.ClientResponseError as e:
            if e.status in (400, 401, 403, 404):
                raise Refused("OANDA non riconosce il token o il numero di conto: devono essere quelli del conto di prova (practice)") from e
            raise
        self.ccy, self.tx = a["currency"], self.tx or a["lastTransactionID"]
        self.meta = {x["name"]: x for x in (await self.call("GET", "/instruments"))["instruments"]}
        return f"conto di prova OANDA, {float(a['balance']):,.0f} {self.ccy}, {len(self.universe())} strumenti"

    def universe(self) -> dict[str, str]:
        return {k: v for k, v in UNIVERSE.items() if k in self.meta}

    async def positions(self) -> dict[str, float]:
        return {p["instrument"] + self.suffix: float(p["long"]["units"]) + float(p["short"]["units"]) for p in (await self.call("GET", "/openPositions"))["positions"]}

    # ------------------------------------------------------------------ ordini
    def quantize(self, iid: str, side: int, qty: float, px: float, kind: str) -> tuple[float, float]:
        m = self.meta[iid[:-len(self.suffix)]]
        u, t = 10.0 ** m["tradeUnitsPrecision"], 10.0 ** m["displayPrecision"]
        q = math.floor(qty * u + 1e-6) / u
        k = math.floor(px * t + 1e-6) if side > 0 else math.ceil(px * t - 1e-6)
        return (q if q >= float(m["minimumTradeSize"]) else 0.0), round(k / t, 6)

    def submit(self, oid: str, iid: str, side: int, qty: float, px: float, kind: str, reduce_only: bool) -> None:
        s = iid[:-len(self.suffix)]
        if kind == "maker" or not self.live.get(s) and not reduce_only:
            self.desk.j.log("cancel", "OANDA non premia chi aspetta: solo ordini a mercato" if kind == "maker" else "mercato fermo: non apro posizioni", oid=oid, instrument=iid)
            self.later(self.desk.on_cancel, oid)
            return
        m = self.meta[s]
        o = {"type": "MARKET", "instrument": s, "units": f"{side * qty:.{m['tradeUnitsPrecision']}f}", "timeInForce": "IOC", "priceBound": f"{px:.{m['displayPrecision']}f}",
             "positionFill": "REDUCE_ONLY" if reduce_only else "DEFAULT", "clientExtensions": {"id": self.label(oid), "tag": "desk"}}
        if self.live.get(s):
            self.go(self._submit(o))
        else:
            o.pop("priceBound")                           # alla riapertura il prezzo di ora non vale più
            self.queue.append(o)

    async def _submit(self, o: dict) -> None:
        cid = o["clientExtensions"]["id"]
        try:
            r = await self.call("POST", "/orders", {"order": o})
        except aiohttp.ClientResponseError as e:
            return self.done(cid, rejected=True, why=e.message[:200] or f"errore {e.status}")
        except (RuntimeError, OSError, TimeoutError, aiohttp.ClientError) as e:         # non si sa se è arrivato: lo dicono le operazioni del conto
            why = repr(e)
            for _ in range(3):
                await asyncio.sleep(2)
                try:
                    await self.ledger()
                    break
                except (RuntimeError, OSError, TimeoutError, aiohttp.ClientError) as x:
                    why = repr(x)
            return self.done(cid, rejected=not self.sent[cid]["q"], why=f"nessuna conferma: {why}"[:200])
        if t := r.get("orderFillTransaction"):
            self.fill(t)
        x = r.get("orderCancelTransaction") or {}
        self.done(cid, rejected=x.get("reason") not in (None, "MARKET_HALTED", "BOUNDS_VIOLATION", "TIME_IN_FORCE_EXPIRED"), why=x.get("reason", ""))

    def cancel(self, oid: str) -> None:
        """Gli ordini a mercato si concludono da soli: si può togliere solo ciò che è ancora in coda."""
        cid = self.cid.get(oid)
        if any(o["clientExtensions"]["id"] == cid for o in self.queue):
            self.queue = [o for o in self.queue if o["clientExtensions"]["id"] != cid]
            self.done(cid)

    def fill(self, t: dict) -> None:
        cid = t.get("clientOrderID") or ""
        u = float(t["units"])
        if u:
            self.book(cid, t["instrument"] + self.suffix, 1 if u > 0 else -1, abs(u), float(t.get("fullVWAP") or t["price"]))

    async def ledger(self) -> None:
        """Operazioni del conto dall'ultima vista: esecuzioni sfuggite e finanziamento notturno."""
        r = await self.call("GET", "/transactions/sinceid", id=self.tx)
        for t in r["transactions"]:
            if t["type"] == "ORDER_FILL" and CID.match(t.get("clientOrderID") or ""):
                self.fill(t)
            elif t["type"] == "DAILY_FINANCING":
                for p in t.get("positionFinancings", []):
                    self.financing(p["instrument"] + self.suffix, float(p["financing"]))
        self.tx = r["lastTransactionID"]

    def financing(self, iid: str, amount: float) -> None:
        d = self.desk
        own = {s: p.qty for (s, i), p in d.lg.pos.items() if i == iid and p.qty}
        tot = sum(map(abs, own.values())) + abs(self.base.get(iid, 0.0))
        m = d.lg.marks.get(f"{self.ccy}_USD{self.suffix}")
        fx = 1.0 if self.ccy == "USD" else m.mid if m and m.mid > 0 else 0.0
        if own and not fx:
            d.j.log("error", f"finanziamento di {amount} {self.ccy} non convertibile in dollari", instrument=iid)
        for s, q in own.items() if fx else ():
            d.income(s, amount * fx * abs(q) / tot, f"finanziamento notturno OANDA su {iid}")

    async def recover(self, since: float) -> None:
        await self.ledger()

    def dump(self) -> dict:
        return {**super().dump(), "tx": self.tx}

    def load(self, d: dict) -> None:
        super().load(d)
        self.tx = d["tx"]

    # ------------------------------------------------------------------ flussi
    async def run(self, stop: asyncio.Event) -> None:
        async with asyncio.TaskGroup() as g:
            g.create_task(self.keep(self.prices, stop))
            g.create_task(self.keep(self.poll, stop))

    async def poll(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            await asyncio.sleep(30)
            await self.ledger()

    async def prices(self, stop: asyncio.Event) -> None:
        syms = [i[:-len(self.suffix)] for i in self.desk.lg.instruments][:self.MAX]
        try:
            async with self.net.s.get(STREAM + self.acc + "/pricing/stream", params={"instruments": ",".join(syms)}, headers=self.head, proxy=N.PROXY,
                                      timeout=aiohttp.ClientTimeout(total=None, sock_read=12)) as r:          # un segnale di vita ogni 5 secondi
                r.raise_for_status()
                async for line in r.content:
                    if stop.is_set():
                        break
                    if not line.strip():
                        continue
                    x = orjson.loads(line)
                    self.link = True
                    if x["type"] == "PRICE":
                        s = x["instrument"]
                        self.live[s] = bool(x.get("tradeable", True))
                        if x.get("bids") and x.get("asks"):
                            self.quote(s + self.suffix, float(x["bids"][0]["price"]), float(x["asks"][0]["price"]), float(x["time"]))
                        self.open = any(self.live.values())
                        for o in [o for o in self.queue if self.live.get(o["instrument"])]:
                            self.queue.remove(o)
                            self.go(self._submit(o))
        finally:
            self.link = False
