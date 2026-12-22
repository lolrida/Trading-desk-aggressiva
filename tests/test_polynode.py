"""Il nodo Polymarket quando qualcosa si rompe: i prezzi di ciò che è aperto devono arrivare comunque, e il kill deve chiudere."""
import asyncio
import time

import orjson
import pytest
from aiohttp import web

from desk.core.types import Fill
from desk.data import poly as P
from desk.data.poly import Book, Market, PolyFeed
from desk.poly import node as N
from desk.poly.paper import Listing

Y = "m1:YES.POLYMARKET"


class Feed(PolyFeed):
    """Collegamento finto: appena si chiede un token, il suo book arriva."""

    async def run(self, stop):
        while not stop.is_set():
            for t in list(self.want):
                b = self.books[t]
                b.bids, b.asks = ({0.40: 900.0}, {0.42: 900.0}) if t == "tokY" else ({0.58: 900.0}, {0.60: 900.0})
                b.ts = self.last = time.time()
                self.on_book(t, b)
            await asyncio.sleep(0.05)


def listing():
    return Listing(Market("m1", "c1", "tokY", "tokN", 0.0, 4e9, 0.05, 0.01, 5.0), rate=100.0, v=0.03, mn=50.0, event="e")


@pytest.fixture
def var(tmp_path, monkeypatch):
    monkeypatch.setattr(N, "VAR", tmp_path)
    monkeypatch.setattr(N, "STATE", tmp_path / "state")
    monkeypatch.setattr(N, "PolyFeed", Feed)
    monkeypatch.setattr(N.Node, "sleep", lambda self, s: asyncio.sleep(min(max(s, 0), 0.02)))
    return tmp_path


def holding(var):
    """Un nodo che si è fermato con 100 quote in mano."""
    n = N.Node(25_000, True, 0.01)
    n.register(listing())
    n.x.hold[Y] = 100.0
    n.x.cash -= 42.0
    n.d.lg.on_mark(Y, 0.40, 0.42, n.d.now())
    n.d.lg.on_fill(Fill("poly_lp", Y, 1, 100.0, 0.42, 0.0, n.d.now(), True, "P1"))
    n.save()
    n.d.j.close()


def boom(*a, **k):
    raise TypeError("riga rotta nel segnale")


def test_restart_with_a_broken_selector_still_closes(var, monkeypatch):
    """È l'incidente del 22/12: il ciclo che sceglie i mercati muore appena ripartiti, con posizioni aperte."""
    holding(var)
    monkeypatch.setattr(N.PolyLP, "choose", boom)
    n = N.Node(25_000, False, 0.01)
    assert n.d.lg.pos[("poly_lp", Y)].qty == 100
    asyncio.run(n.run(0.05))
    assert n.d.kill.tripped and n.d.kill.info["code"] == "NODE_TASK_DEAD"
    assert not n.d.lg.pos.get(("poly_lp", Y)) or n.d.lg.pos[("poly_lp", Y)].qty == 0
    assert not n.x.hold


def test_a_passing_error_does_not_stop_the_desk(var, monkeypatch):
    holding(var)
    calls = []

    def shaky(self, now):
        calls.append(now)
        if len(calls) % 5:                                        # quattro errori di fila, poi un giro buono
            boom()
        return [], None
    monkeypatch.setattr(N.PolyLP, "choose", shaky)
    n = N.Node(25_000, False, 0.01)
    asyncio.run(n.run(0.02))
    assert len(calls) > 10 and n.errors > 8 and not n.d.kill.tripped


def test_feed_survives_an_unreadable_message(monkeypatch):
    """Un messaggio che non si capisce chiude il collegamento e lo riapre: i book tornano da soli."""
    seen = []

    async def ws(r):
        w = web.WebSocketResponse()
        await w.prepare(r)
        await w.receive()
        seen.append(1)
        if len(seen) == 1:
            await w.send_str('[{"event_type":"price_change"}]')
        else:
            await w.send_str(orjson.dumps([{"event_type": "book", "asset_id": "tokY", "bids": [{"price": "0.4", "size": "9"}], "asks": [{"price": "0.5", "size": "9"}]}]).decode())
        await asyncio.sleep(5)
        return w

    async def go():
        app = web.Application()
        app.add_routes([web.get("/", ws)])
        run = web.AppRunner(app)
        await run.setup()
        site = web.TCPSite(run, "127.0.0.1", 0)
        await site.start()
        monkeypatch.setattr(P, "WS", f"ws://127.0.0.1:{site._server.sockets[0].getsockname()[1]}/")
        monkeypatch.delenv("HTTPS_PROXY", raising=False)          # il server finto è su questa macchina
        f = PolyFeed()
        f.want.add("tokY")
        f.books["tokY"] = Book()
        stop = asyncio.Event()
        t = asyncio.create_task(f.run(stop))
        for _ in range(60):
            await asyncio.sleep(0.1)
            if f.books["tokY"].bids:
                break
        assert f.errors == 1 and "price_changes" in f.why and f.books["tokY"].bids == {0.4: 9.0} and f.last > 0
        stop.set()
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
        await run.cleanup()
    asyncio.run(go())


def test_rewards_of_a_day_are_paid_alone_even_if_we_were_off_at_midnight(var, monkeypatch):
    """Il minimo di 1 dollaro vale giorno per giorno: sommare due giorni lo farebbe superare più facilmente del vero."""
    holding(var)
    f = var / "state/desk-poly.json"
    s = orjson.loads(f.read_bytes())
    assert s["day"] == int(time.time()) // 86400
    s["day"] -= 1
    s["paper"]["accrued"] = {"m1": 3.0, "m2": 0.6}
    f.write_bytes(orjson.dumps(s))
    n = N.Node(25_000, False, 0.01)
    monkeypatch.setattr(n.x, "sample", lambda: None)
    asyncio.run(n.rewards())
    assert n.x.paid == 3.0 and n.x.dropped == pytest.approx(0.6) and n.x.accrued == {}
    n.x.accrued = {"m2": 0.6}
    asyncio.run(n.rewards())
    assert n.x.accrued == {"m2": 0.6} and n.day == int(time.time()) // 86400          # oggi si paga stanotte
    n.d.j.close()
