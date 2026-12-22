import asyncio

from desk.data.poly import Book, fee, history, parse_market


class FakeNet:
    def __init__(self, data): self.data = data
    async def json(self, url, **kw): return {"data": self.data, "pagination": {"next_cursor": None}}


def test_history_drops_the_resolution_leak():
    """L'API infila l'esito finale con l'orario di fine finestra: non deve mai arrivare a un backtest."""
    d = [{"timestamp": 100, "price": 0.7, "resolution_seconds": 60}, {"timestamp": 160, "price": 0.0, "resolution_seconds": 0},
         {"timestamp": 999, "price": 0.9, "resolution_seconds": 60}]
    assert asyncio.run(history(FakeNet(d), "t", 100, 160)) == [(100, 0.7)]


def test_fee_matches_exchange_formula():
    assert abs(20 * fee(0.83, 0.01) - 0.02822) < 1e-9 and fee(0.5, 0.05) == 0.0125 and fee(1.0, 0.05) == 0


def test_book_walk_and_changes():
    b = Book()
    b.snapshot({"bids": [{"price": "0.40", "size": "10"}], "asks": [{"price": "0.45", "size": "10"}, {"price": "0.50", "size": "100"}]})
    assert b.top() == (0.40, 10, 0.45, 10)
    q, px = b.cost(30)
    assert q == 30 and abs(px - (10 * .45 + 20 * .5) / 30) < 1e-12
    b.change("SELL", 0.45, 0)
    assert b.top()[2] == 0.50


def test_parse_market_resolution_only_if_final():
    base = {"slug": "a", "conditionId": "0x", "clobTokenIds": '["1","2"]', "endDate": "2026-12-20T00:00:00Z", "closed": True}
    assert parse_market({**base, "outcomePrices": '["1","0"]'}).resolved == 1.0
    assert parse_market({**base, "outcomePrices": '["0.5","0.5"]'}).resolved is None
    assert parse_market({**base, "closed": False, "outcomePrices": '["1","0"]'}).resolved is None
