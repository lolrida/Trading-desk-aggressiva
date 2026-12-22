"""Laboratorio e fabbrica: niente futuro nei pesi, conti uguali al simulatore di riferimento, soglie contro il caso."""
import json
import random

import numpy as np
import pytest

from desk.research import factory as fa
from desk.research.lab import GATES, H, PRIMS, WIN, Cfg, Lab, norm, show, size
from desk.research.panel import Costs, Panel, simulate
from desk.research.stats import psr
from desk.signals.factory import promoted
from desk.signals.hl_panel import HOURS

DAYS = 200


def raw(seed=1, T=24 * DAYS, N=12):
    g = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(g.normal(0, 0.01, (T, N)), 0))
    o = np.vstack([c[:1], c[:-1]]) * (1 + g.normal(0, 1e-4, (T, N)))
    qv = g.lognormal(15, 1, (T, N))
    f = np.zeros((T, N))
    f[::8] = g.normal(1e-4, 1e-4, f[::8].shape)
    hi, lo = np.maximum(o, c) * (1 + abs(g.normal(0, 1e-3, (T, N)))), np.minimum(o, c) * (1 - abs(g.normal(0, 1e-3, (T, N))))
    rk = np.argsort(np.argsort(-qv.cumsum(0), axis=1), axis=1).astype(np.int16)
    return {"ts": 1_600_000_000_000 // (24 * H) * 24 * H + np.arange(T) * H, "sym": np.array(["BTCUSDT"] + [f"A{i}USDT" for i in range(N - 1)]),
            "rk": rk, "o": o, "h": hi, "l": lo, "c": c, "qv": qv, "fund": f}


def cut(d, a, b):
    return {k: (v if k == "sym" else v[a:b]) for k, v in d.items()}


FORMULE = [("p", p, w) for p in PRIMS for w in (WIN[0], WIN[3], WIN[-1])] + [("gate", g, w, 1, ("p", "ret", 72)) for g in GATES for w in (72, 1440)]


@pytest.fixture(scope="module")
def labs():
    d = raw()
    n = 24 * 180
    e = {k: v.copy() for k, v in d.items()}
    g = np.random.default_rng(9)
    for k in ("o", "h", "l", "c", "qv", "fund"):                  # stravolge tutto ciò che viene dopo il giorno 180
        e[k][n:] *= g.uniform(0.2, 5, e[k][n:].shape)
    return Lab(d), Lab(e), Lab(cut(d, 24 * DAYS - HOURS, 24 * DAYS)), n


@pytest.mark.parametrize("mode", ["xs", "ts"])
def test_weights_do_not_see_the_future(labs, mode):
    a, b, _, n = labs
    for e in FORMULE:
        for step in (4, 24):
            c = Cfg(mode, step, 3, 10, 0.3)
            k, wa, _ = a.weights(e, c)
            _, wb, _ = b.weights(e, c)
            past = a.rows[k] < n
            assert past.sum() > 100 and np.allclose(wa[past], wb[past], atol=1e-9), show(e)
            if e[0] == "p" and np.abs(wa).sum() > 0:             # la prova sa accorgersi di una differenza
                assert not np.allclose(wa[~past], wb[~past]), show(e)


@pytest.mark.parametrize("mode", ["xs", "ts"])
def test_live_history_is_long_enough(labs, mode):
    """Dal vivo si caricano 160 giorni: gli ultimi pesi devono essere identici a quelli calcolati su tutta la storia."""
    a, _, live, _ = labs
    for e in FORMULE:
        for step in (4, 24):
            c = Cfg(mode, step, 7, 10, 0.3)
            assert np.allclose(a.weights(e, c)[1][-1], live.weights(e, c)[1][-1], atol=1e-7), show(e)


def test_same_accounting_as_reference_simulator(labs):
    a, d = labs[0], raw()
    p = Panel(d["ts"], list(d["sym"]), d["o"], d["h"], d["l"], d["c"], d["qv"], d["qv"], d["fund"], np.ones(d["c"].shape, bool), d["qv"])
    c = Cfg("xs", 8, 3, 10, 0.3)
    k, W, rk = a.weights(("p", "ret", 72), c)
    for lag, mult in ((1, 1.0), (2, 2.5)):
        x, y = a.simulate(k, W, rk, Costs(mult=mult), lag), simulate(p, a.rows[k], W, rk.astype(int), Costs(mult=mult), lag=lag)
        for q in ("net", "gross", "cost", "turnover"):
            assert np.allclose(x[q], y[q], atol=1e-6), (q, lag)
    r, _ = a.daily(("p", "ret", 72), c)
    assert r.sum() == pytest.approx(a.simulate(k, W, rk, Costs())["net"].sum())


def test_random_formulas_never_break(labs):
    g = random.Random(4)
    pool = [(fa.tree(g, 2), fa.config(g)) for _ in range(40)]
    for _ in range(80):
        e, c = fa.mutate(*g.choice(pool), g)
        e = fa.cross(e, g.choice(pool)[0], g) if g.random() < 0.3 else e
        if size(e) <= 9:
            r, to = labs[0].daily(norm(e), c)
            assert np.isfinite(r).all() and (to >= 0).all(), show(e)
            assert np.abs(labs[0].weights(e, c)[1]).sum(1).max() <= 1 + 1e-9


def test_hurdle_matches_what_chance_really_does():
    g = np.random.default_rng(0)
    for n in (100, 1000):                                         # lo Sharpe di 900 giorni di rumore ha deviazione 1/30
        assert g.normal(0, 1 / 30, (2000, n)).max(1).mean() == pytest.approx(fa.hurdle(n, 900), rel=0.02)
    assert fa.hurdle(10_000, 900) > fa.hurdle(100, 900)
    r = g.normal(0.05, 1, 1500)                                   # Sharpe annuo circa 1: ottimo da solo, normale fra mille
    assert psr(r) > 0.9 > psr(r, fa.hurdle(1000, 1500))


def test_holdout_alpha_spending_is_bounded():
    assert sum(fa.FWER / (k * (k + 1)) for k in range(1, 100_000)) < fa.FWER


def test_a_new_machine_inherits_attempts_and_spent_holdout(labs, tmp_path, monkeypatch):
    """Ricominciare da zero su un altro server regalerebbe alla fabbrica un holdout già consumato e una soglia più bassa."""
    seed = tmp_path / "seme.json"

    def factory(name):
        monkeypatch.setattr(fa, "DB", tmp_path / name)
        monkeypatch.setattr(fa, "OUT", tmp_path / (name + ".json"))
        f = object.__new__(fa.Factory)
        f.lab, f.c, f.days = labs[0], fa.db(), labs[0].days()
        f.isx = np.arange(len(f.days)) >= fa.WARM
        f.val, f.mom = ~f.isx, f.lab.daily(fa.MOM, fa.MOM_CFG)[0]
        return f
    a = factory("a.db")
    cfg = Cfg("xs", 24, 3, 10, 0.3)
    E = [norm(("p", "ret", w)) for w in WIN[:4]] + [norm(("p", "ret", 1440))]
    for e in E:
        a.trial(e, cfg)
    for e, st, h in ((E[1], "PAPER", 2.5), (E[2], "NO_HOLDOUT", -0.3)):
        a.c.execute("UPDATE trials SET stage=?,why='prova',sr_hold=?,p_hold=0.01 WHERE expr=?", (st, h, json.dumps(e)))
    a.c.commit()
    assert fa.save_seed(a.c, seed) == 2 and fa.tries(a.c) == 5

    b = factory("b.db")
    assert b.adopt(seed) == 2 and b.adopt(seed) == 0                       # una volta sola
    assert fa.tries(b.c) == 5                                              # i tentativi restano 5, non 2
    assert b.c.execute("SELECT count(*) FROM trials WHERE daily IS NULL").fetchone()[0] == 0     # servono per riconoscere le copie
    q = dict(b.c.execute("SELECT stage,sr_hold FROM trials"))
    assert q == {"PAPER": 2.5, "NO_HOLDOUT": -0.3}
    b.trial(E[1], cfg)                                                     # riprovarla non le ridà un secondo esame
    assert dict(b.c.execute("SELECT stage,sr_hold FROM trials")) == q
    assert [x["expr"] for x in promoted(tmp_path / "manca.json", seed)] == [json.loads(json.dumps(E[1]))]


def test_a_full_archive_forgets_formulas_but_not_attempts(tmp_path, monkeypatch):
    """Il conto dei tentativi alza la soglia: togliere le bocciate per fare spazio non deve abbassarla."""
    monkeypatch.setattr(fa, "DB", tmp_path / "f.db")
    c = fa.db()
    for i in range(1000):
        st = "PAPER" if i == 0 else "NO_HOLDOUT" if i < 5 else "CANDIDATA" if i < 8 else "NO_VALIDAZIONE" if i % 3 else "RICERCA"
        c.execute("INSERT INTO trials(key,ts,expr,cfg,fit,stage) VALUES(?,?,?,?,?,?)", (str(i), i, "e", "c", -5.0 if i < 8 else i / 1000, st))
    c.commit()
    n, st = fa.tries(c), fa.stages(c)
    assert fa.prune(c, 1000, 400) == 0                                     # sotto il tetto non si tocca niente
    assert fa.prune(c, 900, 400) == 600
    left = dict(c.execute("SELECT stage,count(*) FROM trials GROUP BY stage"))
    assert sum(left.values()) == 400 and (left["PAPER"], left["NO_HOLDOUT"], left["CANDIDATA"]) == (1, 4, 3)      # mai quelle che contano, anche se le peggiori
    assert c.execute("SELECT min(fit) FROM trials WHERE fit>-5").fetchone()[0] >= 0.6                            # restano le migliori
    assert fa.tries(c) == n == 1000 and fa.stages(c) == st
    for i in range(1000, 1600):
        c.execute("INSERT INTO trials(key,ts,expr,cfg,fit,stage) VALUES(?,?,?,?,?,?)", (str(i), i, "e", "c", 0.1, "RICERCA"))
    c.commit()
    assert fa.prune(c, 900, 400) == 600 and fa.tries(c) == 1600 and sum(fa.stages(c).values()) == 1600           # anche la seconda volta
    other = fa.db()
    other.execute("BEGIN IMMEDIATE")
    c.execute("PRAGMA busy_timeout=50")
    assert fa.prune(c, 300, 200) == 0 and not c.in_transaction             # archivio occupato: si riprova dopo, senza rompersi
