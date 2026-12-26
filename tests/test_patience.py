"""Ordini pazienti: in coda al miglior prezzo, a mercato solo dopo dieci minuti. Chi deve uscire non aspetta."""
import json
import math
import os

import pytest

from desk.core.allocator import MULT
from desk.strategies.momentum import Factory, Momentum, Rebound, Shadow, Swarm
from tests.test_ops import IDS, folio

BTC = IDS[0]


@pytest.fixture
def mk(tmp_path):
    def make(w=0.3, cls=Momentum):
        f, a, b, d, _ = folio(tmp_path, {BTC: w}, cls=cls)
        b.cancel = lambda oid: b.cancelled.append(oid)             # come una borsa vera: la conferma arriva dopo

        def go(px=50_000.0, n=1, dt=1.0):
            for _ in range(n):
                b.t += dt
                for oid in b.cancelled:
                    if oid in d.orders:
                        d.on_cancel(oid)
                b.cancelled.clear()
                d.on_quote(BTC, px - 5, px + 5, 1, 1, b.t)
                d.tick()
        return f, a, b, d, go
    return make


def kinds(b):
    return [s[5] for s in b.sent]


def fill(d, part=1.0):
    o = next(iter(d.orders.values()))
    q = (o.qty - o.filled) * part
    d.on_fill(o.oid, q, o.px, q * o.px * 1.5e-4, True)


def weights(f, w, k=2):
    x = json.loads(f.read_text())
    f.write_text(json.dumps({**x, "decision": k, "weights": w}))
    os.utime(f, (k, k))


def test_only_the_slow_strategies_wait():
    assert Momentum.patience == Factory.patience == Swarm.patience == 600
    assert Rebound.patience == Shadow.patience == 0                 # in un crollo non si aspetta


def test_queues_at_the_best_price_and_then_rests(mk):
    f, a, b, d, go = mk()
    go(n=8)
    assert kinds(b) == ["maker"] and b.sent[0][4] == 49_995
    fill(d, 0.5)
    go(n=20)
    assert len(b.sent) == 1                                         # metà eseguita: l'altra resta in coda, non se ne aggiunge
    fill(d)
    go(n=60)
    assert len(b.sent) == 1 and not a.wait and not d.orders and a.done == a.decision
    assert a.pos(BTC) * 50_000 == pytest.approx(0.3 * a.budget(), rel=0.01)


def test_follows_the_price_away_but_slowly_and_never_doubles(mk):
    f, a, b, d, go = mk()
    go(n=8)
    for k in range(120):
        go(50_000 + 10 * k)
        assert len(d.orders) <= 1
    assert 5 <= len(b.sent) <= 9 and set(kinds(b)) == {"maker"}
    go(49_000, n=20)                                                # il prezzo torna indietro: l'ordine resta dov'è, il primo della fila
    assert len(d.orders) == 1


def test_after_ten_minutes_the_rest_goes_to_market(mk):
    f, a, b, d, go = mk()
    go(n=8)
    fill(d, 0.25)
    go(n=560)
    assert kinds(b) == ["maker"]
    go(n=60)
    assert kinds(b) == ["maker", "taker"] and "a mercato" in d.fills_ring[-1]["reason"]
    assert a.pos(BTC) * 50_000 == pytest.approx(0.3 * a.budget(), rel=0.01) and not a.wait


def test_a_new_decision_replaces_the_order_in_the_queue(mk):
    f, a, b, d, go = mk()
    go(n=8)
    fill(d)
    go(n=10)
    weights(f, {BTC: -0.3})
    go(n=8)
    assert b.sent[-1][2] == -1 and b.sent[-1][6]                    # prima chiude quello che ha
    weights(f, {BTC: 0.3}, 3)
    go(n=20)
    assert not d.orders and a.pos(BTC) > 0 and not a.wait
    weights(f, {BTC: -0.3}, 4)
    go(n=8)
    fill(d)
    go(n=20)
    assert a.pos(BTC) == 0 and b.sent[-1][2] == -1 and not b.sent[-1][6]        # poi apre dall'altra parte
    weights(f, {}, 5)
    go(n=10)
    assert not d.orders and not a.wait                              # segnale sparito: non resta niente in coda


def test_whoever_must_leave_does_not_wait(mk):
    f, a, b, d, go = mk()
    go(n=8)
    fill(d, 0.5)
    d.alloc.ev["momentum"].stage = "BENCHED"
    assert MULT["BENCHED"] == 0
    go(n=15)
    assert a.pos(BTC) == 0 and kinds(b)[-1] == "taker" and not d.orders


@pytest.mark.parametrize("how", ["kill", "limit", "stale"])
def test_emergencies_clear_the_queue_and_close_at_market(mk, how):
    f, a, b, d, go = mk()
    go(n=8)
    fill(d, 0.5)
    if how == "kill":
        d.risk.trip("MANUAL", "prova")
    elif how == "limit":
        d.risk.disabled["momentum"] = "prova"
    else:
        a.max_age = -1
    go(n=15)
    assert a.pos(BTC) == 0 and not d.orders and b.sent[-1][5] == "taker"
    n = len(b.sent)
    go(n=30)
    assert len(b.sent) == n


def test_waiting_never_uses_up_the_order_allowance(mk):
    f, a, b, d, go = mk()
    d.risk.order_ts.extend([b.t + 3] * 201)
    go(n=20)
    assert not b.sent
    go(n=60)
    assert kinds(b) == ["maker"]


def test_leaving_does_not_forget_a_crumb(mk):
    """Uscendo piano può restare meno del minimo accettato: si chiude a mercato, dove l'ultimo pezzetto è ammesso. Altrimenti resterebbe lì."""
    f, a, b, d, go = mk()
    b.quantize = lambda iid, side, qty, px, kind: (round(math.floor(qty * 1e5 + 1e-6) / 1e5, 5), px)       # arrotonda come il broker vero
    go(n=8)
    fill(d)
    weights(f, {})
    go(n=8)
    fill(d, 1 - 1e-4 / a.pos(BTC))
    assert a.pos(BTC) * 50_000 == pytest.approx(5)
    go(n=20)
    assert a.pos(BTC) == 0 and b.sent[-1][5] == "taker" and b.sent[-1][6]
    n = len(b.sent)
    go(n=30)
    assert len(b.sent) == n and not a.wait and a.done == a.decision
