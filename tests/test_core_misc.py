import math
import os
import random
import time

import numpy as np
import pytest

from desk.core import gate
from desk.core.allocator import Allocator
from desk.core.journal import Journal
from desk.core.ledger import Ledger
from desk.core.sizing import kelly_binary, kelly_lcb, vol_target_notional
from desk.core.state import MicroState
from desk.core.types import Fill, Instrument


# ------------------------------------------------------------------ ledger
def test_ledger_roundtrip_flip_and_fees():
    lg = Ledger(1000)
    lg.add_instrument(Instrument("X", "crypto", 0, 0))
    lg.on_mark("X", 99, 101, 1)
    assert lg.on_fill(Fill("s", "X", 1, 2, 100, 0.2, 1)) is None
    assert lg.equity() == pytest.approx(1000 - 0.2 - 2)            # valutato al bid
    lg.on_fill(Fill("s", "X", -1, 3, 110, 0.3, 2))                 # chiude 2, apre -1
    p = lg.pos[("s", "X")]
    assert p.qty == -1 and p.avg == 110 and p.realized == pytest.approx(20 - 0.5)
    ep = lg.on_fill(Fill("s", "X", 1, 1, 105, 0.1, 3))
    assert ep["net"] == pytest.approx(20 + 5 - 0.6) and lg.equity() == pytest.approx(1024.4)


def test_ledger_matches_bruteforce():
    rnd = random.Random(7)
    lg = Ledger(0)
    lg.add_instrument(Instrument("X", "crypto", 0, 0))
    cash = q = 0.0
    px = 100.0
    for k in range(3000):
        px *= 1 + rnd.gauss(0, 0.01)
        side, qty, fee = rnd.choice([1, -1]), rnd.random() * 5, rnd.random() * 0.01
        lg.on_fill(Fill(rnd.choice("ab"), "X", side, qty, px, fee, k))
        cash -= side * qty * px + fee
        q += side * qty
        if k % 8 == 0:
            r = rnd.gauss(0, 1e-4)
            lg.on_funding("X", r, px)
            cash -= q * px * r
        lg.on_mark("X", px, px, k)
        assert lg.equity() == pytest.approx(cash + q * px, abs=1e-6)
    d = lg.dump()
    l2 = Ledger(0)
    l2.add_instrument(Instrument("X", "crypto", 0, 0))
    l2.load(d)
    assert l2.equity() == pytest.approx(lg.equity())


def test_funding_sign_and_settlement():
    lg = Ledger(0)
    lg.add_instrument(Instrument("P", "prediction", 0, 0))
    lg.on_mark("P", 0.4, 0.41, 1)
    lg.on_fill(Fill("s", "P", 1, 100, 0.41, 0.24, 1))
    ep = lg.settle("P", 1.0, 2)[0]
    assert ep["net"] == pytest.approx(59 - 0.24) and lg.equity() == pytest.approx(58.76)
    lg.add_instrument(Instrument("B", "crypto", 0, 0))
    lg.on_mark("B", 100, 100, 1)
    lg.on_fill(Fill("s", "B", -1, 1, 100, 0, 1))
    assert lg.on_funding("B", 0.001, 100) == pytest.approx(-0.1)   # short incassa col tasso positivo


# ------------------------------------------------------------------ sizing
def test_kelly_is_zero_without_clear_edge():
    assert kelly_lcb(0.001, 0.02, 10) == 0.0                       # errore standard più grande dell'edge
    assert 0 < kelly_lcb(0.001, 0.01, 5000) <= 3.0
    assert kelly_binary(0.50, 0.50) == 0 and kelly_binary(0.55, 0.50) > 0 and kelly_binary(0.9, 0.1) == 0.03
    assert vol_target_notional(100, 0.0, 0.2, max_lev=3) == 0 and vol_target_notional(100, 0.01, 0.2, max_lev=3) == 300


# ------------------------------------------------------------------ allocatore
def test_allocator_false_positive_rate_under_peeking(tmp_path):
    """Strategie SENZA edge, controllate a ogni trade: poche devono essere confermate."""
    j, rng, bad = Journal(tmp_path), np.random.default_rng(3), 0
    for k in range(300):
        a = Allocator(j)
        a.register("n")
        hit = False
        for x in rng.standard_t(4, 600) * 10:
            if a.observe("n", x, 0.0, 1e5) in ("CONFIRMED", "SCALED"):
                hit = True
        bad += hit
    j.close()
    assert bad / 300 < 0.08, bad


def test_allocator_confirms_real_edge_and_benches_losers(tmp_path):
    j, rng = Journal(tmp_path), np.random.default_rng(5)
    a = Allocator(j)
    for x in rng.normal(4, 10, 400):
        a.observe("good", x, x, 1e5)
    for x in rng.normal(-4, 10, 400):
        a.observe("bad", x, 0, 1e5)
    assert a.ev["good"].stage == "SCALED" and a.multiplier("good") == 2.0
    assert a.multiplier("bad") == 0.0 and a.multiplier("mai vista") == 0.0
    a.observe("dd", 1, 5000, 1e5)
    a.observe("dd", -1, -2100, 1e5)
    assert a.ev["dd"].stage == "BENCHED" and a.ev["dd"].pinned
    j.close()


# ------------------------------------------------------------------ state engine
def test_state_no_future_and_returns():
    m = MicroState()
    for s in range(100):
        m.quote(100 + s, 100 + s, 1, 1, 1000.5 + s)
    assert m.ret(10) == pytest.approx((199 / 189 - 1) * 1e4)
    assert m.ret(5000) == 0.0 and not m.warm(1000)
    v = m.v
    m.quote(50, 50, 1, 1, 1010)                                    # fuori ordine
    m.quote(300, 200, 1, 1, 2000)                                  # incrociata
    assert m.v == v


def test_state_gap_fill():
    m = MicroState()
    m.quote(100, 100, 1, 1, 1000)
    m.quote(110, 110, 1, 1, 1060)
    assert m.ret(30) == pytest.approx(1000) and m.ret(60) == pytest.approx(1000)


# ------------------------------------------------------------------ gate e journal
def test_gate_closed_by_default(monkeypatch, tmp_path):
    monkeypatch.delenv("DESK_MODE", raising=False)
    monkeypatch.setattr(gate, "TOKEN", tmp_path / "t.json")
    with pytest.raises(gate.LiveNotAuthorized):
        gate.require_live(False, ["x"])
    with pytest.raises(gate.LiveNotAuthorized):                    # senza terminale interattivo non si autorizza
        gate.authorize_interactive()
    monkeypatch.setenv("DESK_MODE", "live")
    with pytest.raises(gate.LiveNotAuthorized, match="manca l'autorizzazione"):
        gate.require_live(False, ["x"])


def test_gate_expiry_and_conditions(monkeypatch, tmp_path):
    import platform

    import orjson
    monkeypatch.setenv("DESK_MODE", "live")
    monkeypatch.setattr(gate, "TOKEN", tmp_path / "t.json")
    ok = {"ts": time.time(), "host": platform.node(), "phrase": gate.PHRASE}

    def put(**k):
        gate.TOKEN.write_bytes(orjson.dumps({**ok, **k}))
    put()
    gate.require_live(False, ["x"])
    for bad in (dict(ts=time.time() - 90_000), dict(phrase="Autorizzo go live"), dict(host="altra"), dict(ts=time.time() + 999)):
        put(**bad)
        with pytest.raises(gate.LiveNotAuthorized):
            gate.require_live(False, ["x"])
    put()
    with pytest.raises(gate.LiveNotAuthorized):
        gate.require_live(True, ["x"])
    with pytest.raises(gate.LiveNotAuthorized):
        gate.require_live(False, [])


def test_scrub(monkeypatch):
    monkeypatch.setenv("HYPERLIQUID_PK", "0xabc")
    assert "HYPERLIQUID_PK" in gate.scrub_live_secrets() and "HYPERLIQUID_PK" not in os.environ


def test_journal_requires_reason(tmp_path):
    j = Journal(tmp_path)
    with pytest.raises(ValueError):
        j.log("x", "")
    j.log("x", "perché sì", a=np.float64(1.5))
    j.close()
    assert b'"a":1.5' in next(tmp_path.glob("*.jsonl")).read_bytes()
    assert math.isfinite(j.ring[0]["ts"])
