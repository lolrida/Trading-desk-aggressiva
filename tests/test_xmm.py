"""Market making fra due mercati dello stesso titolo: quota attorno al prezzo equo, si copre, e in panchina non lascia nulla aperto."""
import pytest

from desk.core.desk import Desk
from desk.core.journal import Journal
from desk.core.killswitch import KillSwitch
from desk.core.types import Instrument
from desk.strategies.xmm import CrossMM

from .test_desk import FakeBroker

M, H = "io:NVDA-USD-PERP.HYPERLIQUID", "xyz:NVDA-USD-PERP.HYPERLIQUID"


@pytest.fixture
def mk(tmp_path):
    def make(sub="a", **kw):
        b = FakeBroker()
        d = b.desk = Desk(100_000, b, Journal(tmp_path / sub / "j"), KillSwitch(tmp_path / sub))
        for i in (M, H):
            d.add_instrument(Instrument(i, "equity", 9e-5, 3e-5))
        a = CrossMM([(M, H)], **({"edge": 6.0, "hedge": 1.0} | kw))
        d.add_alpha(a, "CONFIRMED")
        d.start()
        return b, d, a
    return make


def run(b, d, secs, px=200.0, half=1e-3):
    for _ in range(secs):
        b.t += 1
        d.on_quote(H, px * 0.99998, px * 1.00002, 9, 9, b.t)
        d.on_quote(M, px * (1 - half), px * (1 + half), 9, 9, b.t)
        d.tick()


def test_quotes_stay_outside_the_edge_and_inventory_is_hedged(mk):
    b, d, a = mk()
    run(b, d, 50)
    assert not d.orders                                           # il prezzo equo non è ancora affidabile
    run(b, d, 30)
    q = {o.side: o for o in d.orders.values()}
    assert set(q) == {1, -1} and q[1].px <= 200 * (1 - 6e-4) + 1e-6 and q[-1].px >= 200 * (1 + 6e-4) - 1e-6
    o = q[1]
    d.on_fill(o.oid, o.qty, o.px, 0.0, True)
    run(b, d, 3)
    assert a.pos(M) > 0 and a.pos(H) == pytest.approx(-a.pos(M), rel=0.01)      # comprato di qua, venduto di là


def test_never_quotes_closer_than_the_edge_even_in_a_tight_market(mk):
    b, d, _ = mk()
    run(b, d, 90, half=5e-4)                                      # il mercato è a 5 punti base, il margine chiesto è 6
    q = {o.side: o.px for o in d.orders.values()}
    assert set(q) == {1, -1} and q[1] <= 200 * (1 - 6e-4) + 1e-6 and q[-1] >= 200 * (1 + 6e-4) - 1e-6
    b, d, _ = mk("tight")
    run(b, d, 90, half=1e-4)                                      # a un punto base non c'è spazio: non si quota
    assert not d.orders


def test_benched_strategy_closes_its_inventory(mk):
    b, d, a = mk()
    run(b, d, 80)
    o = next(o for o in d.orders.values() if o.side > 0)
    d.on_fill(o.oid, o.qty, o.px, 0.0, True)
    run(b, d, 3)
    assert a.pos(M) and a.pos(H)
    d.alloc.ev["xmm"].stage = "BENCHED"
    run(b, d, 10)
    assert not a.pos(M) and not a.pos(H) and not d.orders


def test_the_closing_quote_takes_the_whole_position(mk):
    """Venduto a 200 e ricomprato un po' più caro, la stessa cifra in dollari lasciava aperto un resto di un dollaro e mezzo."""
    b, d, a = mk()
    run(b, d, 80)
    o = next(o for o in d.orders.values() if o.side < 0)
    d.on_fill(o.oid, o.qty, o.px, 0.0, True)
    run(b, d, 10, px=200.6)
    o = next(o for o in d.orders.values() if o.side > 0 and o.iid == M)
    assert o.qty == pytest.approx(-a.pos(M), abs=1e-9)


def test_new_parameters_start_with_no_evidence(mk):
    _, d, a = mk()
    d.alloc.ev["xmm"].n, d.alloc.ev["xmm"].mean, d.alloc.ev["xmm"].stage = 300, 9.0, "SCALED"
    s = d.dump()
    s["alloc"]["xmm"] |= {"max_mult": 50.0, "max_dd": 0.9}
    _, same, _ = mk("b")
    same.load(s)
    e = same.alloc.ev["xmm"]
    assert e.n == 300 and (e.max_mult, e.max_dd) == (a.max_mult, a.max_dd)              # i tetti sono quelli del codice, non quelli salvati
    _, other, _ = mk("c", edge=4.0)
    other.load(s)
    assert other.alloc.ev["xmm"].n == 0 and other.alloc.ev["xmm"].stage == "CONFIRMED"


def test_quotes_step_back_when_the_price_runs_and_return_when_it_calms(mk):
    b, d, a = mk(storm=0.75)
    p = a.by[M]
    run(b, d, 300)
    assert p.edge == 6.0
    for k in range(10):                                           # venti punti base al minuto: la distanza va verso quindici
        run(b, d, 60, px=200 * (1 + 2e-3 * (k % 2)), half=2.5e-3)
    assert 13 < p.edge < 15.2
    h, q = d.lg.marks[H].mid, {o.side: o.px for o in d.orders.values()}
    assert q and all(abs(x / h - 1) * 1e4 > 12 for x in q.values())
    run(b, d, 700)
    assert p.edge == 6.0
    assert a.params.endswith("/0.75") and not mk("fermo")[2].params.endswith("/0.75")      # chi cambia distanza riparte senza prove
