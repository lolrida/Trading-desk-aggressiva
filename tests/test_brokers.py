"""Alpaca e OANDA contro broker finti che parlano il loro protocollo: eseguiti doppi, risposte perse, riavvii, mercato chiuso."""
import asyncio
import json
import re
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from aiohttp import web

from desk.brokers import alpaca, node, oanda
from desk.brokers.venue import Refused
from desk.core.desk import Alpha
from desk.data import net as N

K = {"ALPACA_PAPER_KEY": "PKTEST", "ALPACA_PAPER_SECRET": "s", "OANDA_PRACTICE_TOKEN": "t", "OANDA_PRACTICE_ACCOUNT": "101-1"}
iso = lambda t: datetime.fromtimestamp(t, UTC).isoformat().replace("+00:00", "123Z")


class Probe(Alpha):
    """Strategia di prova: fa quello che le si chiede."""
    name, observe = "prova", "custom"


class FakeAlpaca:
    def __init__(self) -> None:
        self.is_open, self.px, self.orders, self.pos, self.ws, self.lose, self.mute, self.reject = True, (99.99, 100.01), {}, {"IBM": 7.0}, [], False, False, False

    def app(self) -> web.Application:
        a = web.Application()
        a.add_routes([web.get("/v2/account", self.account), web.get("/v2/clock", self.clock), web.get("/v2/assets/{s}", self.asset), web.get("/v2/positions", self.positions), web.post("/v2/orders", self.post),
                      web.get("/v2/orders", self.list), web.get("/v2/orders:by_client_order_id", self.one), web.delete("/v2/orders/{id}", self.delete),
                      web.get("/v2/stocks/quotes/latest", self.latest), web.get("/stream", self.stream), web.get("/v2/iex", self.iex)])
        return a

    async def account(self, r):
        assert r.headers["APCA-API-KEY-ID"] == "PKTEST"
        return web.json_response({"equity": "100000", "currency": "USD", "trading_blocked": False, "account_blocked": False})

    async def clock(self, r):
        t = time.time()
        return web.json_response({"timestamp": iso(t), "is_open": self.is_open, "next_open": iso(t + 0.7), "next_close": iso(t + 9000)})

    async def asset(self, r):
        s = r.match_info["s"]
        return web.json_response({"message": "asset not found"}, status=404) if s == "SKHY" else web.json_response({"symbol": s, "status": "active", "tradable": s != "DRAM"})

    async def positions(self, r):
        return web.json_response([{"symbol": s, "qty": f"{q:g}", "side": "long" if q > 0 else "short"} for s, q in self.pos.items() if q])

    async def latest(self, r):
        return web.json_response({"quotes": {s: {"bp": self.px[0], "ap": self.px[1], "bs": 1, "as": 1, "t": iso(time.time())} for s in r.query["symbols"].split(",")}})

    async def post(self, r):
        b = await r.json()
        if self.reject:
            return web.json_response({"code": 40310000, "message": "insufficient buying power"}, status=403)
        assert b["client_order_id"] not in {o["client_order_id"] for o in self.orders.values()}
        o = {"id": f"id{len(self.orders)}", "symbol": b["symbol"], "side": b["side"], "qty": b["qty"], "client_order_id": b["client_order_id"], "filled_qty": "0", "filled_avg_price": None,
             "status": "accepted", "type": b["type"], "time_in_force": b["time_in_force"], "submitted_at": time.time()}
        self.orders[o["id"]] = o
        if self.is_open and b["time_in_force"] == "ioc":
            asyncio.get_running_loop().call_later(0.05, lambda: asyncio.ensure_future(self.fill(o)))
        if self.lose:
            self.lose, self.mute = False, True
            return web.Response(status=500)
        return web.json_response(o)

    async def fill(self, o, parts=(0.4, 1.0)):
        q, s = float(o["qty"]), 1 if o["side"] == "buy" else -1
        p = self.px[1] if s > 0 else self.px[0]
        for x in parts:
            f = round(q * x)
            self.pos[o["symbol"]] = self.pos.get(o["symbol"], 0.0) + s * (f - float(o["filled_qty"]))
            o.update(filled_qty=f"{f}", filled_avg_price=f"{p + 0.01 * x:.4f}", status="filled" if f == q else "partially_filled")
            for _ in range(2):                                     # lo stesso messaggio può arrivare due volte
                await self.tell("fill" if f == q else "partial_fill", o)

    async def tell(self, ev, o):
        for w in () if self.mute else self.ws:
            await w.send_bytes(json.dumps({"stream": "trade_updates", "data": {"event": ev, "order": o}}).encode())      # il conto di prova usa frame binari

    async def list(self, r):
        t = datetime.fromisoformat(r.query["after"]).timestamp()
        return web.json_response([o for o in self.orders.values() if o["submitted_at"] > t])

    async def one(self, r):
        o = next((o for o in self.orders.values() if o["client_order_id"] == r.query["client_order_id"]), None)
        return web.json_response(o) if o else web.json_response({"message": "order not found"}, status=404)

    async def delete(self, r):
        o = self.orders[r.match_info["id"]]
        if o["status"] in ("filled", "canceled"):
            return web.json_response({"message": "not cancelable"}, status=422)
        o["status"] = "canceled"
        await self.tell("canceled", o)
        return web.Response(status=204)

    async def stream(self, r):
        w = web.WebSocketResponse()
        await w.prepare(r)
        assert (await w.receive_json())["data"]["key_id"] == "PKTEST"
        await w.send_bytes(b'{"stream":"authorization","data":{"action":"authenticate","status":"authorized"}}')
        assert (await w.receive_json())["data"]["streams"] == ["trade_updates"]
        await w.send_bytes(b'{"stream":"listening","data":{"streams":["trade_updates"]}}')
        self.ws.append(w)
        async for _ in w:
            pass
        self.ws.remove(w)
        return w

    async def iex(self, r):
        w = web.WebSocketResponse()
        await w.prepare(r)
        await w.send_str('[{"T":"success","msg":"connected"}]')
        assert (await w.receive_json())["action"] == "auth"
        await w.send_str('[{"T":"success","msg":"authenticated"}]')
        syms = (await w.receive_json())["quotes"]
        assert len(syms) <= 30                                     # limite del piano gratuito
        while not w.closed:
            await w.send_str(json.dumps([{"T": "q", "S": s, "bp": self.px[0], "ap": self.px[1], "bs": 1, "as": 1, "t": iso(time.time())} for s in syms]))
            await asyncio.sleep(0.1)
        return w


class FakeOanda:
    def __init__(self) -> None:
        self.live, self.px, self.tx, self.pos, self.lose = True, (1.1000, 1.1001), [], {}, False

    def app(self) -> web.Application:
        a, p = web.Application(), "/v3/accounts/101-1"
        a.add_routes([web.get(p + "/summary", self.summary), web.get(p + "/instruments", self.instruments), web.get(p + "/openPositions", self.positions), web.post(p + "/orders", self.post),
                      web.get(p + "/transactions/sinceid", self.since), web.get(p + "/pricing/stream", self.stream)])
        return a

    async def summary(self, r):
        assert r.headers["Authorization"] == "Bearer t"
        return web.json_response({"account": {"currency": "EUR", "balance": "100000", "lastTransactionID": str(len(self.tx))}})

    async def instruments(self, r):
        return web.json_response({"instruments": [{"name": n, "tradeUnitsPrecision": 0, "displayPrecision": 5, "minimumTradeSize": "1"} for n in ("EUR_USD", "GBP_USD", "USD_JPY")]})

    async def positions(self, r):
        return web.json_response({"positions": [{"instrument": s, "long": {"units": str(max(q, 0))}, "short": {"units": str(min(q, 0))}} for s, q in self.pos.items() if q]})

    async def post(self, r):
        o = (await r.json())["order"]
        u, cid = float(o["units"]), o["clientExtensions"]["id"]
        if not self.live:
            return web.json_response({"orderCancelTransaction": {"reason": "MARKET_HALTED"}}, status=201)
        if o["positionFill"] == "REDUCE_ONLY":
            assert u * self.pos.get(o["instrument"], 0) < 0
        self.pos[o["instrument"]] = self.pos.get(o["instrument"], 0) + u
        t = {"type": "ORDER_FILL", "clientOrderID": cid, "instrument": o["instrument"], "units": o["units"], "price": str(self.px[u > 0]), "fullVWAP": str(self.px[u > 0])}
        self.tx.append(t)
        if self.lose:
            self.lose = False
            return web.Response(status=502)
        return web.json_response({"orderFillTransaction": t, "lastTransactionID": str(len(self.tx))}, status=201)

    async def since(self, r):
        return web.json_response({"transactions": self.tx[int(r.query["id"]):], "lastTransactionID": str(len(self.tx))})

    async def stream(self, r):
        w = web.StreamResponse()
        await w.prepare(r)
        while True:
            for s in r.query["instruments"].split(","):
                await w.write(json.dumps({"type": "PRICE", "instrument": s, "time": f"{time.time():.9f}", "tradeable": self.live, "bids": [{"price": str(self.px[0])}], "asks": [{"price": str(self.px[1])}]}).encode() + b"\n")
            await w.write(b'{"type":"HEARTBEAT","time":"1"}\n')
            await asyncio.sleep(0.1)


@pytest.fixture
def lab(monkeypatch, tmp_path):
    """Avvia il broker finto e un nodo vero che gli parla; il copione della prova gira accanto."""
    monkeypatch.setattr(N, "PROXY", None)
    monkeypatch.setattr(node, "STATE", tmp_path)
    monkeypatch.setattr(node, "VAR", tmp_path)
    monkeypatch.setattr(node.Node, "AUDIT", 0.4)

    def play(fake, name, script):
        async def main():
            run = web.AppRunner(fake.app(), shutdown_timeout=0.1)
            await run.setup()
            site = web.TCPSite(run, "127.0.0.1", 0)
            await site.start()
            u = f"127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
            mod = {"alpaca": alpaca, "oanda": oanda}[name]
            for c, v in ({"REST": f"http://{u}", "DATA": f"http://{u}", "ORDERS": f"ws://{u}/stream", "QUOTES": f"ws://{u}/v2/iex"} if name == "alpaca" else {"REST": f"http://{u}", "STREAM": f"http://{u}"}).items():
                monkeypatch.setattr(mod, c, v)
            async with N.Net(4, timeout=5) as net:
                p = Probe()
                n = node.Node(node.VENUES[name](net, K), 25_000, [(p, "CONFIRMED")])
                t = asyncio.create_task(n.run())
                try:
                    async with asyncio.timeout(20):
                        await until(lambda: n.v.link or t.done())
                        assert not t.done(), t.exception()
                        await script(n, p)
                finally:
                    n.stop.set()
                    await asyncio.wait([t], timeout=8)
                    await run.cleanup()
        asyncio.run(main())
    return play


async def until(f, secs=6.0):
    async with asyncio.timeout(secs):
        while not f():  # noqa: ASYNC110
            await asyncio.sleep(0.02)


def net_qty(n, i):
    return n.d.lg.net.get(i, 0.0)


def net_price(n, i):
    m = n.d.lg.marks.get(i)
    return m is not None and m.mid > 0 and time.time() - m.ts < 5


def test_only_test_accounts():
    src = "".join(p.read_text() for p in Path(alpaca.__file__).parent.glob("*.py"))
    hosts = set(re.findall(r"(?:https|wss)://([a-z0-9.-]+)", src))
    assert hosts == {"paper-api.alpaca.markets", "data.alpaca.markets", "stream.data.alpaca.markets", "api-fxpractice.oanda.com", "stream-fxpractice.oanda.com"}
    with pytest.raises(Refused, match="PK"):                       # chiave di un conto reale: rifiutata prima di qualsiasi chiamata
        asyncio.run(alpaca.Alpaca(None, {**K, "ALPACA_PAPER_KEY": "AKREALE"}).login())


def test_alpaca_books_every_share_once(lab):
    f, i = FakeAlpaca(), "NVDA.ALPACA"

    async def script(n, p):
        d = n.d
        await until(lambda: d.lg.marks[i].mid)
        assert n.v.base == {"IBM.ALPACA": 7.0} and not d.lg.pos    # una posizione che c'era già non diventa nostra
        d.send(p, i, 1, 10.7, "prova di acquisto")
        await until(lambda: net_qty(n, i) == 10 and not d.orders)  # azioni intere, eseguite in due volte con messaggi doppi
        assert d.lg.pos["prova", i].avg == pytest.approx(100.02)
        assert f.orders["id0"]["type"] == "limit" and f.orders["id0"]["time_in_force"] == "ioc"
        f.lose = True                                              # ordine accettato ed eseguito, ma si perdono sia la risposta sia l'avviso
        d.send(p, i, -1, 4, "prova di riduzione", reduce_only=True)
        await until(lambda: net_qty(n, i) == 6 and not d.orders)
        assert len(f.orders) == 2 and d.counts["rejects"] == 0
        f.mute = False
        assert d.lg.stats["prova"]["fees"] > 0                     # tasse di borsa sulle vendite
        assert await n.v.audit() == {}
        f.reject = True
        d.send(p, i, 1, 5, "prova senza fondi")
        await until(lambda: d.counts["rejects"] == 1)
        assert not d.orders and not d.kill.tripped
    lab(f, "alpaca", script)


def test_alpaca_kill_switch_waits_for_the_open(lab):
    f, i = FakeAlpaca(), "NVDA.ALPACA"

    async def script(n, p):
        d = n.d
        await until(lambda: d.lg.marks[i].mid)
        d.send(p, i, 1, 10, "prova di acquisto")
        await until(lambda: net_qty(n, i) == 10)
        f.is_open = n.v.open = False
        assert d.send(p, i, 1, 5, "a mercato chiuso non si apre")
        await until(lambda: not d.orders)
        assert len(f.orders) == 1 and d.counts["rejects"] == 0
        d.kill.trip("MANUAL", "prova")
        await until(lambda: len(f.orders) == 2)
        await asyncio.sleep(0.6)
        o = f.orders["id1"]
        assert len(f.orders) == 2 and (o["type"], o["time_in_force"], o["side"]) == ("market", "day", "sell")   # uno solo, in coda per l'apertura
        await f.fill(o)
        await until(lambda: net_qty(n, i) == 0 and not d.orders)
    lab(f, "alpaca", script)


def test_alpaca_recovers_what_happened_while_off(lab):
    f, i = FakeAlpaca(), "NVDA.ALPACA"

    async def first(n, p):
        await until(lambda: n.d.lg.marks[i].mid)
        n.d.send(p, i, 1, 10, "prova di acquisto")
        await until(lambda: net_qty(n, i) == 10)
    lab(f, "alpaca", first)
    now = time.time()                                              # il processo muore: un ordine eseguito e uno rimasto aperto che i nostri libri non conoscono
    for k, (st, q) in enumerate((("filled", "3"), ("accepted", "0"))):
        f.orders[f"x{k}"] = {"id": f"x{k}", "symbol": "NVDA", "side": "buy", "qty": "3", "client_order_id": f"desk-1f-A{90 + k}-prova", "filled_qty": q, "filled_avg_price": "101", "status": st, "submitted_at": now}
    f.pos["NVDA"] += 3

    async def second(n, p):
        await until(lambda: net_qty(n, i) == 13)
        assert f.orders["x1"]["status"] == "canceled"
        assert await n.v.audit() == {} and n.v.base == {"IBM.ALPACA": 7.0}
        f.pos["NVDA"] = 1.0                                        # qualcuno opera a mano sullo stesso conto
        await until(lambda: n.d.kill.tripped)
        assert n.d.kill.info["code"] == "LEDGER_MISMATCH"
    lab(f, "alpaca", second)


def test_held_shares_get_prices_even_if_dropped_from_the_list(lab, monkeypatch):
    """Un titolo in portafoglio poi sospeso o tolto dalla lista: senza prezzi non si potrebbe più vendere."""
    f = FakeAlpaca()

    async def buy(n, p):
        await until(lambda: net_price(n, "NVDA.ALPACA"))
        n.d.target(p, "NVDA.ALPACA", 10, "prova", stop=0.02)
        await until(lambda: net_qty(n, "NVDA.ALPACA") == 10 and not n.d.orders)
        n.save()
    lab(f, "alpaca", buy)
    monkeypatch.setattr(alpaca, "UNIVERSE", tuple(s for s in alpaca.UNIVERSE if s != "NVDA"))

    async def sell(n, p):
        assert list(n.d.lg.instruments)[0] == "NVDA.ALPACA"            # prima degli altri: i posti per i prezzi sono 30
        await until(lambda: net_price(n, "NVDA.ALPACA"))
        n.d.risk.trip("MANUAL", "prova")
        await until(lambda: net_qty(n, "NVDA.ALPACA") == 0)
    lab(f, "alpaca", sell)
    assert not f.pos.get("NVDA")


def test_oanda_orders_weekend_and_financing(lab):
    f, i = FakeOanda(), "EUR_USD.OANDA"

    async def script(n, p):
        d = n.d
        assert set(d.lg.instruments) == {i, "GBP_USD.OANDA"}       # niente strumenti che non rendono in dollari
        await until(lambda: d.lg.marks[i].mid and n.v.open)
        d.send(p, i, 1, 5000.9, "prova di acquisto")
        await until(lambda: net_qty(n, i) == 5000 and not d.orders)
        f.lose = True                                              # eseguito, ma la risposta non arriva
        d.send(p, i, 1, 1000, "prova di acquisto")
        await until(lambda: net_qty(n, i) == 6000 and not d.orders)
        assert d.counts["rejects"] == 0 and await n.v.audit() == {}
        f.tx.append({"type": "DAILY_FINANCING", "positionFinancings": [{"instrument": "EUR_USD", "financing": "-0.50"}]})
        before = d.lg.strategy_pnl("prova")
        await n.v.ledger()
        await n.v.ledger()                                         # la stessa operazione non si conta due volte
        assert d.lg.strategy_pnl("prova") - before == pytest.approx(-0.50 * 1.10005, rel=1e-6)      # il conto è in euro, i nostri libri in dollari
        f.live = False
        await until(lambda: not n.v.open)
        d.kill.trip("MANUAL", "prova")
        await asyncio.sleep(0.6)
        assert len(n.v.queue) == 1 and net_qty(n, i) == 6000 and len(d.orders) == 1
        f.live = True
        await until(lambda: net_qty(n, i) == 0 and not d.orders)
        assert f.pos["EUR_USD"] == 0
    lab(f, "oanda", script)
