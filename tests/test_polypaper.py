"""Exchange Polymarket simulato: code, stampe sui due token, latenza, premi, fusioni, risoluzione."""
import json

import numpy as np
import pytest

from desk.core.desk import Alpha, Desk
from desk.core.journal import Journal
from desk.core.killswitch import KillSwitch
from desk.core.types import Instrument
from desk.data.poly import Book, Market, fee
from desk.poly.paper import Listing, PolyPaper, crowd, cutoff_mid, points, qmin
from desk.strategies.poly_lp import PolyLP

T0 = 1_800_000_000.0
Y, N = "m1:YES.POLYMARKET", "m1:NO.POLYMARKET"


def book(bids, asks):
    b = Book()
    b.bids, b.asks = dict(bids), dict(asks)
    return b


def mirror(b):
    return book({round(1 - p, 6): s for p, s in b.asks.items()}, {round(1 - p, 6): s for p, s in b.bids.items()})


class Rig:
    def __init__(self, tmp, alpha=None, latency=0.5):
        self.t = T0
        self.x = PolyPaper(25_000, latency=latency, clock=lambda: self.t)
        self.d = Desk(25_000, self.x, Journal(tmp / "j"), KillSwitch(tmp / "v"))
        self.x.desk = self.d
        self.l = Listing(Market("m1", "c1", "tokY", "tokN", 0.0, T0 + 9e6, 0.05, 0.01, 5.0), rate=100.0, v=0.03, mn=50.0, event="e")
        self.x.add(self.l)
        for i in (Y, N):
            self.d.add_instrument(Instrument(i, "prediction", 0.05, 0.0, "e"))
        self.a = alpha or Alpha()
        if alpha is None:
            self.a.name, self.a.observe = "p", "custom"
        self.d.add_alpha(self.a)
        self.d.start()

    def show(self, b, both=True):
        b.ts = self.t
        self.x.on_book("tokY", b)
        if both:
            m = mirror(b)
            m.ts = self.t
            self.x.on_book("tokN", m)

    def go(self, dt=1.0):
        self.t += dt
        self.x.step(self.t)
        self.d.tick()

    def pos(self, i):
        return self.a.pos(i)


@pytest.fixture
def rig(tmp_path):
    r = Rig(tmp_path)
    r.show(book({0.40: 300, 0.39: 500}, {0.42: 300, 0.43: 500}))
    return r


def test_queue_first_then_us(rig):
    rig.d.send(rig.a, Y, 1, 100, "passivo", px=0.40, kind="maker")
    rig.go()
    rig.x.on_trade("tokY", 0.40, 250, -1, rig.t)                # davanti a noi c'erano 300 quote
    assert rig.pos(Y) == 0
    rig.x.on_trade("tokY", 0.40, 90, -1, rig.t)                 # 50 finiscono la coda, 40 toccano a noi
    assert rig.pos(Y) == pytest.approx(40)
    rig.x.on_trade("tokY", 0.39, 1, -1, rig.t)                  # una stampa oltre il nostro prezzo ci esegue per intero
    assert rig.pos(Y) == pytest.approx(100)
    assert rig.x.equity() == pytest.approx(rig.d.lg.equity())


def test_buyer_of_no_hits_our_yes_bid(rig):
    rig.d.send(rig.a, Y, 1, 100, "passivo", px=0.41, kind="maker")
    rig.go()
    rig.x.on_trade("tokN", 0.59, 60, 1, rig.t)                  # compra NO a 0,59 = vende SÌ a 0,41
    assert rig.pos(Y) == pytest.approx(60)
    rig.x.on_trade("tokN", 0.58, 60, 1, rig.t)                  # NO a 0,58 = SÌ a 0,42: non ci tocca
    assert rig.pos(Y) == pytest.approx(60)


def test_latency_and_post_only(rig):
    rig.d.send(rig.a, Y, 1, 100, "passivo", px=0.41, kind="maker")
    rig.go(0.3)
    rig.x.on_trade("tokY", 0.41, 500, -1, rig.t)                # l'ordine non è ancora arrivato
    assert rig.pos(Y) == 0
    rig.show(book({0.38: 300}, {0.41: 300}))                    # nel frattempo il prezzo ci è venuto incontro
    rig.go(0.3)
    assert not rig.d.orders and rig.d.counts["rejects"] == 1 and rig.pos(Y) == 0


def test_cancel_is_not_instant(rig):
    oid = rig.d.send(rig.a, Y, 1, 100, "passivo", px=0.41, kind="maker")
    rig.go()
    rig.d.cancel(oid)
    rig.t += 0.3
    rig.x.step(rig.t)
    rig.x.on_trade("tokY", 0.41, 30, -1, rig.t)                 # la cancellazione è in volo: si viene eseguiti lo stesso
    assert rig.pos(Y) == pytest.approx(30)
    rig.go(0.3)
    assert not rig.d.orders


def test_taker_walks_the_book_once(rig):
    rig.d.send(rig.a, Y, 1, 400, "a mercato", px=0.43, kind="taker", slip=0.01)
    q0 = sum(o.qty for o in rig.d.orders.values())
    rig.go()
    want = min(q0, 300), max(0.0, q0 - 300)
    paid = want[0] * 0.42 + want[1] * 0.43
    f = want[0] * fee(0.42, 0.05) + want[1] * fee(0.43, 0.05)
    assert rig.pos(Y) == pytest.approx(q0) and rig.x.cash == pytest.approx(25_000 - paid - f)
    rig.d.send(rig.a, Y, 1, 200, "ancora", px=0.42, kind="taker")
    rig.go()
    assert rig.pos(Y) == pytest.approx(q0)                      # a 0,42 avevamo già preso tutto


def test_merge_frees_one_dollar_per_pair(rig):
    for i, px in ((Y, 0.40), (N, 0.57)):
        rig.d.send(rig.a, i, 1, 60, "passivo", px=px, kind="maker")
    rig.go()
    rig.x.on_trade("tokY", 0.39, 1, -1, rig.t)
    rig.x.on_trade("tokY", 0.44, 1, 1, rig.t)                   # chi compra SÌ a 0,44 passa oltre il nostro NO a 0,57
    assert rig.pos(Y) == rig.pos(N) == pytest.approx(60)
    rig.x.merge()
    assert rig.pos(Y) == rig.pos(N) == 0 and not rig.x.hold
    assert rig.x.cash == pytest.approx(25_000 + 60 * (1 - 0.40 - 0.57)) == pytest.approx(rig.d.lg.equity())


def test_reward_formula_by_hand():
    assert points(0.03, 0.01) == pytest.approx(4 / 9) and points(0.03, 0.03) == 0 and points(0.03, -0.01) == 0
    assert qmin(90, 30, 0.5) == 30 and qmin(90, 0, 0.5) == 30 and qmin(90, 0, 0.95) == 0
    b = book({0.49: 10, 0.48: 100}, {0.52: 100})                # il livello da 10 è sotto il minimo e non sposta il mid
    assert cutoff_mid(b, 50) == pytest.approx(0.50)
    assert crowd(b, 0.03, 50, 0.50) == pytest.approx(100 / 9)   # ((0,03-0,02)/0,03)^2 * 100 da entrambi i lati


def test_reward_sampling_payout_and_minimum(rig):
    for i, px in ((Y, 0.40), (N, 0.58)):
        rig.d.send(rig.a, i, 1, 60, "passivo", px=px, kind="maker")
    rig.go()
    mine, others = 60 * 4 / 9, (300 * 4 / 9 + 500 / 9)          # mid 0,41: noi a 1c, gli altri a 1c e 2c, simmetrici
    got = rig.x.sample()
    assert got == pytest.approx(100 / 1440 * mine / (mine + others))
    rig.x.accrued = {"m1": 0.99}
    assert rig.x.payout("p") == 0 and rig.x.dropped == pytest.approx(0.99)      # sotto il dollaro non si incassa
    rig.x.accrued = {"m1": 3.0}
    assert rig.x.payout("p") == 3.0
    assert rig.x.cash == pytest.approx(25_003) == pytest.approx(rig.d.lg.equity())
    assert rig.d.lg.stats["p"]["rewards"] == 3.0 and rig.d.lg.strategy_pnl("p") == pytest.approx(3.0)


def test_orders_in_flight_or_too_small_earn_nothing(rig):
    rig.d.send(rig.a, Y, 1, 60, "passivo", px=0.40, kind="maker")
    assert rig.x.sample() == 0                                  # non ancora arrivato
    rig.go()
    one = rig.x.sample()
    assert one > 0                                              # un lato solo vale un terzo
    rig.x.on_trade("tokY", 0.40, 320, -1, rig.t)                # ne restano 40, sotto il minimo di 50
    assert rig.pos(Y) == pytest.approx(20) and rig.x.sample() == 0


@pytest.mark.parametrize("val,pnl", [(1.0, 60 * 0.60), (0.0, -60 * 0.40)])
def test_settlement(rig, val, pnl):
    rig.d.send(rig.a, Y, 1, 60, "passivo", px=0.40, kind="maker")
    rig.d.send(rig.a, N, 1, 60, "passivo", px=0.57, kind="maker")
    rig.go()
    rig.x.on_trade("tokY", 0.39, 1, -1, rig.t)
    rig.x.settle("m1", val)
    assert not rig.d.orders and not rig.x.hold and not rig.x.o
    assert rig.x.cash == pytest.approx(25_000 + pnl) == pytest.approx(rig.d.lg.equity())


def test_restart_keeps_money_and_positions(rig):
    rig.d.send(rig.a, Y, 1, 60, "passivo", px=0.40, kind="maker")
    rig.go()
    rig.x.on_trade("tokY", 0.39, 1, -1, rig.t)
    rig.x.accrued = {"m1": 0.5}
    y = PolyPaper(1.0)
    y.load(json.loads(json.dumps(rig.x.dump())))
    assert (y.cash, y.hold, y.accrued) == (rig.x.cash, rig.x.hold, {"m1": 0.5})


# ---------------------------------------------------------------------- strategia dei premi
def lp(tmp_path):
    f = tmp_path / "s.json"
    f.write_text(json.dumps({"ts": T0, "markets": [{"slug": "m1", "cond": "c1", "up": "tokY", "dn": "tokN", "end": T0 + 9e6, "fee": 0.05, "tick": 0.01, "min_order": 5,
                                                    "neg": False, "rate": 100, "v": 0.03, "min": 50, "event": "e", "reward": 20, "loss": -3, "net": 9, "cap": 200, "q": 50, "d": 0.01}]}))
    a = PolyLP(None, f)
    r = Rig(tmp_path, a)
    a.x = r.x
    a.tg = {"m1": json.loads(f.read_text())["markets"][0]}
    return r


def test_lp_quotes_both_tokens_and_never_crosses(tmp_path):
    r = lp(tmp_path)
    for k in range(60):
        m = 0.41 + 0.01 * ((k // 6) % 2)                        # mid che oscilla di un centesimo
        r.show(book({round(m - 0.01, 2): 300, round(m - 0.02, 2): 500}, {round(m + 0.01, 2): 300, round(m + 0.02, 2): 500}))
        r.go()
    live = {o.iid: o.px for o in r.d.orders.values() if not o.cancelling}
    assert set(live) == {Y, N} and live[Y] + live[N] <= 1 - 0.02 + 1e-9
    assert r.d.counts["rejects"] == 0 and r.x.sample() > 0


def test_lp_pulls_quotes_after_a_jump_and_caps_inventory(tmp_path):
    r = lp(tmp_path)
    b = book({0.40: 300, 0.39: 500}, {0.42: 300, 0.43: 500})
    for _ in range(4):
        r.show(b)
        r.go()
    for _ in range(12):                                         # venditori continui: si accumula solo fino al tetto
        r.x.on_trade("tokY", 0.39, 1, -1, r.t)
        r.show(b)
        r.go()
        r.go()
    assert r.pos(Y) == pytest.approx(100) and not [o for o in r.d.orders.values() if o.iid == Y]
    r.show(book({0.30: 300, 0.29: 500}, {0.32: 300, 0.33: 500}))
    for _ in range(3):
        r.go()
    assert not r.d.orders and r.a.pause["m1"] > r.t


def test_lp_closes_in_an_almost_empty_book_without_being_refused(tmp_path):
    """Se il mercato si svuota, metà spread supera lo scostamento ammesso dal rischio: chi chiude si ferma al limite, invece di farsi rifiutare ogni secondo."""
    r = lp(tmp_path)
    b = book({0.40: 300, 0.39: 500}, {0.42: 300, 0.43: 500})
    for _ in range(4):
        r.show(b)
        r.go()
    for _ in range(12):
        r.x.on_trade("tokY", 0.39, 1, -1, r.t)
        r.show(b)
        r.go()
        r.go()
    assert r.pos(Y) == pytest.approx(100)
    r.a.tg.clear()                                              # il mercato non rende più: si chiude l'inventario, e intanto il book si svuota attorno allo stesso prezzo
    for _ in range(5):
        r.show(book({0.27: 300}, {0.55: 300}))
        r.go()
    o, = [o for o in r.d.orders.values() if not o.cancelling]
    assert "PRICE_COLLAR" not in r.d.risk.denials and r.d.counts["rejects"] == 0
    assert o.iid == N and o.qty == pytest.approx(100) and 0.49 < o.px < 0.59      # sotto il prezzo medio, entro i dieci centesimi


def test_lp_withdraws_when_feed_is_silent(tmp_path):
    r = lp(tmp_path)
    r.show(book({0.40: 300}, {0.42: 300}))
    r.go()
    r.go()
    assert r.d.orders
    r.a.connected = lambda: False
    r.go()
    r.go()
    assert not r.d.orders


def test_lp_waits_for_a_calm_hour(tmp_path):
    r = lp(tmp_path)
    a, b = book({0.40: 300, 0.39: 500}, {0.42: 300, 0.43: 500}), book({0.43: 300, 0.42: 500}, {0.45: 300, 0.46: 500})
    for _ in range(150):
        r.show(a)
        r.go()
    assert r.d.orders
    for k in range(300):                                        # 3 centesimi in cinque minuti, senza un salto secco
        m = 0.41 + 0.03 * min(k / 280, 1)
        r.show(book({round(m - 0.01, 3): 300, round(m - 0.02, 3): 500}, {round(m + 0.01, 3): 300, round(m + 0.02, 3): 500}))
        r.go()
    r.go()
    assert not r.d.orders and "m1" in r.a.nervous
    for _ in range(3600 // 5):
        r.show(b)
        r.go(5)
    r.go()
    assert r.d.orders and "m1" not in r.a.nervous               # passata un'ora ferma, si torna a quotare


def test_calm_rule_uses_only_the_past():
    from desk.research.poly_lp import simulate
    from desk.research.poly_lp_rules import calm, features
    tm = np.arange(0, 6 * 86400, 300.0)
    mid = np.full(len(tm), 0.40)
    x = {"tm": tm, "mid": mid.copy(), "end": tm[-1] + 5 * 86400}
    ok = calm(features(x))
    assert ok.all()
    k = 1000
    x["mid"][k:] = 0.50                                         # il salto arriva dopo: prima non deve cambiare nulla
    after = calm(features(x))
    assert after[:k].all() and not after[k:k + 12].any()
    assert not calm(features({**x, "mid": mid, "end": tm[-1] + 86400}))[-1]        # a un giorno dalla scadenza non si quota
    tr = [(tm[k] + 90, 0.30, 100.0, -1)]
    assert simulate(tm, x["mid"], tr, 0.02, 20, 0.01)["n"] == 1
    assert simulate(tm, x["mid"], tr, 0.02, 20, 0.01, allow=after)["n"] == 0


def test_a_broken_signal_row_is_dropped_not_fatal(tmp_path):
    from desk.strategies.poly_lp import invalid
    r = lp(tmp_path)
    good = r.a.tg.pop("m1")
    assert invalid(good) == ""
    bad = [{**good, "slug": "a", "up": 0.96}, {**good, "slug": "b", "q": float("nan")}, {**good, "slug": "c", "d": None}, {k: v for k, v in good.items() if k != "end"}]
    assert all(invalid(x) for x in bad)
    r.a.path.write_text(json.dumps({"ts": r.t, "markets": [*bad, {**good, "slug": "ok"}]}))
    r.a._mt = 0
    new, _ = r.a.choose(r.t)
    assert [l.m.slug for l in new] == ["ok"] and any(e["kind"] == "error" for e in r.d.j.ring)


def test_theme_groups_the_same_bet():
    from desk.research.poly_lp_rules import theme
    g = lambda *e: len({theme(x) for x in e})
    assert g("french-presidential-election-first-round-1st-place-in-sarthe", "french-presidential-election-first-round-1st-place-in-somme") == 1
    assert g("bank-of-mexico-decision-in-february-2027", "bank-of-mexico-decision-in-march-2027") == 1
    assert g("bank-of-mexico-decision-in-february-2027", "will-andurils-valuation-hit-by-december-31-2027", "will-russia-capture-orikhiv-by") == 3
