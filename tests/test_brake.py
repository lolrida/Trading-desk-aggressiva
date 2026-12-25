"""Il freno sul rischio totale: riduce tutte le taglie quando il desk oscilla troppo, non le alza mai, e usa solo i giorni passati."""
import json
from pathlib import Path

import numpy as np
import pytest

from desk.core.brake import DAYS, Brake
from desk.core.desk import Alpha, Desk
from desk.core.journal import Journal
from desk.core.killswitch import KillSwitch
from desk.core.limits import DESK_LIMITS
from desk.core.types import Instrument
from desk.research.brake import run
from tests.test_desk import BTC, FakeBroker

SEED = Path(__file__).resolve().parents[1] / "config/freno.json"
T = DESK_LIMITS.target_daily_vol


def noise(n=400, sd=0.02, seed=0, first=20_000):
    return {first + i: float(v) for i, v in enumerate(np.random.default_rng(seed).normal(0, sd, n))}


def test_scales_down_in_proportion_and_never_up():
    b = Brake(T, {"a": noise(), "b": noise(seed=1)})
    assert b.scale({"a": 0.1, "b": 0.1}) == 1.0 and b.scale({}) == 1.0
    k = b.scale({"a": 1.0, "b": 1.0})
    assert 0.3 < k < 0.6 and b.vol({"a": k, "b": k}) == pytest.approx(T)
    same = Brake(T, {"a": noise(), "b": noise()})                       # due strategie identiche non si compensano
    assert same.scale({"a": 1.0, "b": 1.0}) < k


def test_a_year_of_memory_and_no_opinion_on_unknown_strategies():
    b = Brake(T, {"a": noise()})
    b.add("nuova", 20_400, 0.5)
    assert b.scale({"nuova": 2.0}) == 1.0 and not b.live
    calm = b.vol({"a": 1.0})
    b.add("a", 20_400, 0.5)
    assert b.vol({"a": 1.0}) > calm and len(b.r["a"]) == DAYS
    c = Brake(T, {"a": noise()})
    c.load(json.loads(json.dumps(b.dump())))
    assert c.vol({"a": 1.0}) == pytest.approx(b.vol({"a": 1.0}))
    b.add("a", 20_401, float("nan"))
    assert 20_401 not in b.r["a"]


def test_the_study_uses_only_the_days_before():
    import pandas as pd
    D = pd.DataFrame({k: list(noise(300, seed=i).values()) for i, k in enumerate("ab")})
    size = {"a": 1.0, "b": 1.0}
    k = run(D, size)[1]
    E = D.copy()
    E.iloc[200:] *= 10
    j = run(E, size)[1]
    assert (k[:201] == j[:201]).all() and j[201] < k[201]


def test_seed_covers_the_strategies_and_today_does_not_brake():
    from desk.strategies.momentum import Rebound
    b = Brake.from_file(T, SEED)
    assert set(b.r) == {"momentum", "fabbrica", "sciame", "rimbalzo"} and all(len(v) == DAYS for v in b.r.values())
    now = {"momentum": 0.4, "fabbrica": 0.2, "sciame": 0.2, "rimbalzo": Rebound.gross * 0.25}
    assert b.scale(now) == 1.0 and b.scale({k: 0.8 for k in now}) < 0.95


@pytest.fixture
def mk(tmp_path):
    def make(sub="a"):
        b = FakeBroker()
        b.t = 20_400 * 86_400 - 5.0
        d = b.desk = Desk(100_000, b, Journal(tmp_path / sub / "j"), KillSwitch(tmp_path / sub), brake=Brake(T, {"t1": noise()}))
        d.add_instrument(Instrument(BTC, "crypto", 0.0, 0.0))
        a = Alpha()
        a.name, a.instruments, a.observe, a.gross = "t1", (BTC,), "daily", 1.0
        d.add_alpha(a, "CONFIRMED")
        d.start()
        return b, d, a
    return make


def step(b, d, px, dt=1.0):
    b.t += dt
    d.on_quote(BTC, px, px, 9, 9, b.t)
    d.tick()


def test_the_desk_brakes_its_budgets_says_why_and_learns_from_its_own_days(mk):
    b, d, a = mk()
    step(b, d, 50_000)
    k = d.braking()
    assert 0.5 < k < 0.7 and a.budget() == pytest.approx(100_000 * k)
    e = [x for x in d.j.ring if x["kind"] == "brake"]
    assert len(e) == 1 and f"{k:.0%}" in e[0]["reason"] and d.status()["brake"] == round(k, 3)
    d.target(a, BTC, 0.5, "entro")
    d._hour_mark["t1"] = (0.0, 0.0)
    for _ in range(6):
        step(b, d, 51_000)                                               # scocca la mezzanotte con 500 dollari di guadagno
    assert d.brake.live["t1"] == {20_399: pytest.approx(d.lg.strategy_pnl("t1") / (d.lg.equity() * k), rel=0.001)}
    _, e, _ = mk("b")
    e.load(json.loads(json.dumps(d.dump())))
    assert e.brake.live == d.brake.live
    d.alloc.ev["t1"].stage = "INCUBATION"                                # più piccola: il freno si toglie da solo, e lo dice
    step(b, d, 51_000)
    assert d.braking() == 1.0 and "normale" in [x for x in d.j.ring if x["kind"] == "brake"][-1]["reason"]
