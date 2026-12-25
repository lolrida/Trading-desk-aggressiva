import json
import time

import numpy as np
import polars as pl
import pytest

from desk.core.limits import DESK_LIMITS
from desk.research.crash import TOP, VAR, pnl, position, stopped
from desk.research.sweep5m import Coin, grid
from desk.signals import crash as live
from desk.signals import scheduler as sch
from desk.strategies.momentum import Rebound
from tests.test_ops import IDS, folio


def bars(n=6000, seed=0, crash=True):
    g = np.random.default_rng(seed)
    r = g.normal(0, 0.001, n)
    if crash:
        r[4000:4030] -= 0.006                       # una discesa senza respiro
        r[4040:4100] += 0.002
    c = 100 * np.exp(np.cumsum(r))
    o = np.concatenate([[100.0], c[:-1]])
    h, lo = np.maximum(o, c) * (1 + abs(g.normal(0, 3e-4, n))), np.minimum(o, c) * (1 - abs(g.normal(0, 3e-4, n)))
    return pl.DataFrame({"ts": np.arange(n) * 300_000, "open": o, "high": h, "low": lo, "close": c, "quote_volume": np.exp(g.normal(10, 1, n))})


def test_sweep_signals_never_see_the_future():
    d, btc = bars(), Coin(bars(seed=5), None)
    a, b = Coin(d, btc), Coin(d[:5000], Coin(bars(seed=5)[:5000], None))
    fam = {}
    for g in grid():
        fam.setdefault(g[0], []).append(g)
    for f, gs in fam.items():
        for g in gs[:: max(1, len(gs) // 4)]:
            x, y = np.nan_to_num(a.pos(g)), np.nan_to_num(b.pos(g))
            assert np.array_equal(x[:5000], y), g
        assert len(gs) > 5, f


def test_buys_the_crash_and_leaves_when_it_is_over():
    x = Coin(bars(), None)
    P = np.mean([np.maximum(np.nan_to_num(x.pos(g)), 0) for g in VAR], axis=0)
    assert P[2100:4000].max() == 0 and P[4005:4035].max() > 0.5 and P[4400:].max() == 0
    y = Coin(bars(crash=False), None)
    assert max(np.maximum(np.nan_to_num(y.pos(g)), 0)[2016:].max() for g in VAR) == 0      # la prima settimana si scarta: l'RSI si sta assestando


@pytest.mark.parametrize("end", [4010, 4028, 4045, 4300])
def test_live_weight_equals_the_study(end):
    """Dal vivo si tengono dieci giorni di candele: il peso deve essere quello calcolato su tutta la storia."""
    d = bars()
    full = Coin(d, None)
    want = float(np.mean([max(0.0, np.nan_to_num(full.pos(g))[end - 1]) for g in VAR]))
    b = d[max(0, end - live.KEEP):end].rows()
    w, r = live.weight([list(x) for x in b])
    assert w == pytest.approx(want) and 0 <= r <= 100
    assert (w > 0) == (end in (4010, 4028, 4045)) or end == 4010


def test_universe_uses_only_the_month_before(tmp_path):
    H, m0 = 3_600_000, 1_796_083_200_000                                  # 1 dicembre 2026
    d = tmp_path / "c"
    d.mkdir()
    for k in range(20):
        past = [[m0 - (720 - i) * H, 1.0, 100.0 + k] for i in range(720)]
        after = [[m0 + i * H, 1.0, 1e9 if k < 5 else 0.0] for i in range(200)]     # esplose dopo: non devono contare
        (d / f"C{k}.json").write_text(json.dumps(past + after))
    (d / "NUOVA.json").write_text(json.dumps([[m0 - i * H, 1.0, 1e9] for i in range(1, 200)]))      # quotata da otto giorni
    u = live.universe(m0 + 5 * 86_400_000, d, tmp_path / "m.json")
    assert u == [f"C{k}" for k in range(19, 19 - TOP, -1)]
    (d / "C0.json").write_text("[]")
    assert live.universe(m0 + 20 * 86_400_000, d, tmp_path / "m.json") == u            # ferme per tutto il mese
    with pytest.raises(SystemExit):
        live.universe(m0 + 40 * 86_400_000, d, tmp_path / "m.json")                    # nuovo mese senza volumi: non inventa


def test_a_coin_going_to_zero_loses_at_most_what_was_put_in():
    n = 3000
    c = np.concatenate([np.full(2500, 100.0), 100 * np.exp(-np.linspace(0, 12, 500))])       # da 100 a quasi zero
    d = pl.DataFrame({"ts": np.arange(n) * 300_000, "open": np.concatenate([[100.0], c[:-1]]), "high": c, "low": c, "close": c, "quote_volume": np.ones(n)})
    x, _ = position(d)
    P = np.zeros(n)
    P[2510:] = 1.0
    assert -1.0 - 1e-9 <= pnl(x, P, 0.0).sum() < -0.95
    assert pnl(x, P, 0.0, fixed=False).sum() < -5                            # comprando ancora si perde più volte il capitale
    assert pnl(x, P, 0.01).sum() == pytest.approx(pnl(x, P, 0.0).sum() - 0.01 * (1 + c[-1] / x.o[2511]), rel=1e-6)


def test_live_strategy_holds_the_quantity_while_the_price_falls(tmp_path):
    f, a, b, d, go = folio(tmp_path, {IDS[0]: 0.1}, cls=Rebound)
    go()
    go()
    q, n = a.pos(IDS[0]), len(b.sent)
    assert q > 0
    for k in range(1, 9):
        f.write_text(json.dumps({"ts": time.time(), "decision": 1 + k, "weights": {IDS[0]: 0.1}}))       # stesso peso, nuova candela
        go((50_000 * (1 - 0.004 * k), 2_000))
    assert a.pos(IDS[0]) == q and len(b.sent) == n
    f.write_text(json.dumps({"ts": time.time(), "decision": 20, "weights": {IDS[0]: 0.15}}))             # un'altra variante compra
    go((48_400, 2_000))
    go((48_400, 2_000))
    assert a.pos(IDS[0]) * 48_400 == pytest.approx(0.15 * a.budget(), rel=0.02)
    f.write_text(json.dumps({"ts": time.time(), "decision": 21, "weights": {}}))
    go((48_400, 2_000))
    go((48_400, 2_000))
    assert a.pos(IDS[0]) == 0


def test_risk_limits_cannot_turn_a_falling_price_into_more_buying(tmp_path):
    """Il motore di rischio ragiona in dollari: se il prezzo scende libera spazio. La quantità decisa all'inizio resta il tetto."""
    f, a, b, d, go = folio(tmp_path, {IDS[0]: 0.2}, cls=Rebound)
    a.gross, d.alloc.ev["rimbalzo"].max_mult = 2.0, 1.0                      # a taglia dieci volte quella vera, per arrivare ai limiti
    go()
    first = a.pos(IDS[0])
    goal = 0.2 * 200_000 / 50_000
    assert 0 < first < 0.9 * goal                                            # tagliato dal limite di rischio per operazione
    most = first
    for k in range(1, 120):
        go((50_000 * 0.995 ** k, 2_000))
        most = max(most, a.pos(IDS[0]))
    assert most <= goal * 1.001
    assert a.pos(IDS[0]) == 0 and d.lg.equity() > 97_000                     # e la perdita massima di giornata chiude la strategia


def test_five_minute_jobs_run_right_after_the_candle_closes():
    j = sch.Job("x", [], every=300, offset=4)
    j.last = 1_200_005.0                             # già fatto alle 1.200.004
    assert not sch.due(j, 1_200_303.0) and sch.due(j, 1_200_304.5)
    j.last = 1_200_304.9
    assert not sch.due(j, 1_200_600.0) and sch.due(j, 1_200_604.1)


def test_the_daily_loss_limit_turns_a_winning_crash_into_a_loss():
    """Il 10 ottobre 2025 in piccolo: prima giù del 10%, poi su del 40%. A taglia grande il limite chiude sul minimo."""
    r, e = np.zeros((3, 288)), np.zeros((3, 288))
    r[1, 100:110], r[1, 150:200], e[1, 100:] = -0.01, 0.008, 1.0
    e[2, 0] = 1.0
    small, n = stopped(r, e, 0.15)
    assert n == 0 and small[1] == pytest.approx(0.045)
    big, n = stopped(r, e, 0.5)
    assert n == 1 and -0.03 < big[1] <= -0.02 and big[2] < 0                    # e il giorno dopo si paga per rientrare


@pytest.mark.parametrize("stage", ["INCUBATION", "PROBATION", "CONFIRMED", "SCALED"])
def test_the_rebound_never_exceeds_a_fifth_of_equity(tmp_path, stage):
    _, a, _, d, _ = folio(tmp_path, {}, Rebound)
    d.alloc.ev["rimbalzo"].stage = stage
    assert a.budget() == pytest.approx(0.2 * 100_000)
    assert Rebound.max_dd <= 0.03 and DESK_LIMITS.max_strategy_daily_loss == 0.02
