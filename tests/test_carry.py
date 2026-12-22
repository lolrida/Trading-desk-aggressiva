"""Le due gambe del funding azionario, in due desk separati: mai scoperte, mai un falso allarme, mai in oscillazione."""
import json

import numpy as np
import orjson
import pytest

from desk.core.desk import Desk
from desk.core.journal import Journal
from desk.core.killswitch import KillSwitch
from desk.core.types import Instrument
from desk.monitor.server import merged
from desk.research.equity_carry import pick
from desk.strategies.carry import Carry, Shares

P, S = "xyz:NVDA-USD-PERP.HYPERLIQUID", "NVDA.ALPACA"


class Broker:
    """Esegue subito al prezzo in vista, oppure mai (`miss`), come un ordine immediato che non trova nessuno."""
    def __init__(self):
        self.t, self.n, self.miss, self.open, self.link = 1_800_000_000.0, 0, False, True, True

    def now(self): return self.t
    def quantize(self, iid, side, qty, px, kind): return float(int(qty + 1e-9)), px
    def cancel(self, oid): self.desk.on_cancel(oid)

    def submit(self, oid, iid, side, qty, px, kind, reduce_only):
        self.n += 1
        m = self.desk.lg.marks[iid]
        if not self.miss:
            self.desk.on_fill(oid, qty, m.ask if side > 0 else m.bid, 0.0, False)
        self.desk.on_cancel(oid)


class World:
    def __init__(self, tmp):
        self.tmp, self.kill = tmp, KillSwitch(tmp)
        self.px, self.sh, self.sh_ts, self.mute, self.dark = 200.0, 200.0, 0.0, False, False
        self.hl, self.al = self.make(75_000, P, Carry(tmp / "carry.json", tmp / "al.json")), self.make(25_000, S, Shares(tmp / "carry.json", tmp / "hl.json"))
        self.run(100)

    def make(self, cap, iid, a):
        b = Broker()
        b.t = getattr(self, "hl", None).b.t if hasattr(self, "hl") else b.t
        d = b.desk = Desk(cap, b, Journal(self.tmp / f"j{cap}"), self.kill)
        d.add_instrument(Instrument(iid, "equity", 0.0, 0.0))
        d.add_alpha(a, "PROBATION")
        d.start()
        return d

    def decide(self, w):
        t = self.hl.b.t
        (self.tmp / "carry.json").write_text(json.dumps({"decision": int(t), "ts": t, "weights": {P: w} if w else {}}))

    def run(self, secs, step=1.0):
        for _ in range(int(secs / step)):
            t = self.hl.b.t = self.al.b.t = self.hl.b.t + step
            if not self.dark:
                self.hl.on_quote(P, self.px - 0.01, self.px + 0.01, 1, 1, t)
            if self.al.b.open and self.al.b.link:
                self.al.on_quote(S, self.sh - 0.01, self.sh + 0.01, 1, 1, t)
                self.sh_ts = t
            self.al.risk.on_feed(t)
            self.hl.tick()
            self.al.tick()
            (self.tmp / "hl.json").write_bytes(orjson.dumps(self.hl.status()))
            if not self.mute:
                (self.tmp / "al.json").write_bytes(orjson.dumps(self.al.status() | {"venue": {"open": self.al.b.open, "link": self.al.b.link, "px": {S: [self.al.lg.marks[S].mid, self.sh_ts]}}}))

    @property
    def legs(self):
        return self.hl.lg.net.get(P, 0.0), self.al.lg.net.get(S, 0.0)


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


def test_rule_enters_high_keeps_until_low():
    f, sane = np.array([0.30, 0.13, 0.11, np.nan, 0.04]), np.ones(5, bool)
    assert pick(f, np.zeros(5, bool), sane).tolist() == [True, True, False, False, False]
    assert pick(f, np.array([0, 0, 1, 1, 1], bool), sane).tolist() == [True, True, True, False, False]      # l'11% non basta per entrare, basta per restare
    assert pick(f, np.zeros(5, bool), sane, top=1).tolist() == [True, False, False, False, False]
    assert not pick(f, np.zeros(5, bool), ~sane).any()


def test_nothing_happens_without_the_other_node(tmp_path):
    x = World(tmp_path)
    x.mute = True
    (tmp_path / "al.json").unlink()
    x.hl.alphas["carry"].seen = None
    x.decide(-0.65)
    x.run(60)
    assert x.legs == (0, 0) and x.hl.b.n == 0


def test_pair_opens_survives_the_night_and_closes(w):
    w.decide(-0.65)
    w.run(20)
    assert w.legs == (-40, 40)
    n = w.hl.b.n, w.al.b.n
    w.run(3000)
    assert (w.hl.b.n, w.al.b.n) == n == (1, 1)                    # pari, e nessuno muove più nulla

    w.al.b.open = False
    w.run(10)
    w.px = 260.0                                                  # di notte il perpetual sale del 30%: la gamba corta perde 2.400 $, il limite di strategia è 1.500
    w.run(4000)
    assert w.hl.lg.strategy_pnl("carry") < -2300 and w.legs == (-40, 40)
    assert not w.kill.tripped and not w.hl.risk.disabled and w.hl.risk.covered() == pytest.approx(75_000, abs=5)

    w.al.b.open = True                                            # all'apertura il prezzo dell'azione è ancora quello di ieri, poi salta
    w.run(5)
    w.sh = 260.0
    w.run(300)
    assert not w.kill.tripped and not w.hl.risk.disabled and not w.al.risk.disabled and w.legs == (-40, 40)
    assert w.al.lg.strategy_pnl("carry") > 2300 and w.al.risk.covered() == pytest.approx(25_000, abs=5)

    w.px = w.sh = 180.0                                           # crollo: ora è l'azione a perdere più del limite del suo nodo
    w.run(300)
    assert not w.kill.tripped and w.al.lg.equity() < 25_000 - 700
    w.decide(0)
    w.run(30)
    assert w.legs == (0, 0)
    e = w.hl.alloc.ev["carry"]
    assert e.n == 1 and abs(e.pnl) < 5                            # l'osservazione vale per la coppia, non per la gamba che perde
    row = [r for r in merged([w.hl.status() | {"name": "hyperliquid"}, w.al.status() | {"name": "alpaca"}]) if r["name"] == "carry"]
    assert len(row) == 1 and abs(row[0]["pnl"]) < 5


@pytest.mark.parametrize("close", [True, False])
def test_a_jump_seen_first_by_one_leg_is_not_an_alarm(w, close):
    w.decide(-0.65)
    w.run(3000)
    w.px = 260.0                                                  # il perpetual salta; l'azione chiude in quell'istante, oppure arriva quattro secondi dopo
    if close:
        w.al.b.open = False
    w.run(4)
    w.sh = 260.0
    w.run(600)
    assert w.legs == (-40, 40) and not w.kill.tripped and not w.hl.risk.disabled and not w.al.risk.disabled


def test_shares_that_never_fill_do_not_leave_a_naked_short(w):
    w.al.b.miss = True
    w.decide(-0.65)
    w.run(1700)
    assert w.legs == (-40, 0) and w.al.b.n < 12                   # si riprova, ma sempre più di rado
    w.run(200)
    assert w.legs == (0, 0) and not w.kill.tripped


def test_perpetual_node_restarts_from_zero_and_catches_up(w):
    w.decide(-0.65)
    w.run(3000)
    n = w.al.b.n
    w.al.b.open = False
    w.hl = w.make(75_000, P, Carry(w.tmp / "carry.json", w.tmp / "al.json"))
    w.run(300)
    assert w.legs == (-40, 40) and w.al.b.n == n                  # le azioni non si sono mosse, il perpetual è tornato pari di notte


def test_restart_during_the_trading_window_sells_nothing(w):
    w.decide(-0.65)
    w.run(200)
    n = w.al.b.n
    w.hl, w.dark = w.make(75_000, P, Carry(w.tmp / "carry.json", w.tmp / "al.json")), True
    w.run(20)                                                     # riparte senza posizioni e ancora senza prezzi
    w.dark = False
    w.run(300)
    assert w.legs == (-40, 40) and w.al.b.n == n


def test_blind_means_hands_off(w):
    w.decide(-0.65)
    w.run(3000)
    w.mute = True
    w.run(60)
    w.decide(0)
    w.run(600)
    assert w.legs == (-40, 40)


def test_stopped_short_leg_takes_the_shares_with_it(w):
    w.decide(-0.65)
    w.run(3000)
    w.hl.risk.disabled["carry"] = "prova"
    w.run(200)
    assert w.legs == (0, 40)
    w.sh = w.px = 190.0
    w.run(20)
    assert w.al.risk.covered() == pytest.approx(25_000 - 400, abs=10)      # gamba scoperta: adesso la perdita conta
    w.run(300)
    assert w.legs == (0, 0)


def test_no_entry_when_prices_disagree(w):
    w.sh = 20.0                                                   # frazionamento 10 a 1 non ancora recepito
    w.run(5)
    w.decide(-0.65)
    w.run(600)
    assert w.legs == (0, 0)


def test_hedge_survives_a_restart(w):
    w.hl.risk.hedge["carry"] = 2_000.0
    d = w.hl.dump()
    w.hl.risk.hedge = {}
    w.hl.load(d)
    assert w.hl.risk.hedge == {"carry": 2_000.0} and w.hl.risk.covered() == pytest.approx(w.hl.lg.equity() + 2_000)
