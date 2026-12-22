"""Test anti look-ahead: se cambio il futuro, le decisioni passate non devono cambiare."""
import numpy as np
import pytest

from desk.research.families import FAMILIES, build_weights, hvol
from desk.research.panel import Costs, Panel, simulate


def fake(T=24 * 160, N=14, seed=1):
    g = np.random.default_rng(seed)
    r = g.normal(0, 0.01, (T, N))
    c = 100 * np.exp(np.cumsum(r, 0))
    o = np.vstack([c[:1], c[:-1]]) * (1 + g.normal(0, 1e-4, (T, N)))
    qv = g.lognormal(15, 1, (T, N))
    cs = np.vstack([np.zeros((1, N)), np.cumsum(qv, 0)])
    adv = np.full((T, N), np.nan)
    adv[719:] = (cs[720:] - cs[:-720]) / 30
    f = np.zeros((T, N))
    f[::8] = g.normal(1e-4, 1e-4, f[::8].shape)
    sym = ["BTCUSDT"] + [f"A{i}USDT" for i in range(N - 1)]
    return Panel(np.arange(T) * 3_600_000, sym, o, np.maximum(o, c), np.minimum(o, c), c, qv, g.random((T, N)), f,
                 np.ones((T, N), bool), adv)


@pytest.mark.parametrize("fam", list(FAMILIES))
def test_signals_do_not_see_the_future(fam):
    fn, mode, gridp = FAMILIES[fam]
    p = fake()
    cut = 24 * 130
    q = fake()
    g = np.random.default_rng(99)
    for name in ("o", "h", "l", "c", "qv", "tb", "fund"):       # stravolge tutto ciò che viene dopo `cut`
        x = getattr(q, name)
        x[cut + 1:] = x[cut + 1:] * g.uniform(0.2, 5, x[cut + 1:].shape)
    for prm in (gridp[0], gridp[-1]):
        k = {a: b for a, b in prm.items() if a not in ("step", "hold", "top")}
        t = np.arange(24 * 70, cut + 1)
        ma, _ = p.universe(t, 10)
        mb, _ = q.universe(t, 10)
        wa = build_weights(fn(p, t, **k), ma, hvol(p, t, 336), mode, prm["hold"])
        wb = build_weights(fn(q, t, **k), mb, hvol(q, t, 336), mode, prm["hold"])
        assert np.allclose(np.nan_to_num(wa), np.nan_to_num(wb), atol=1e-12), (fam, prm)


def test_clairvoyant_signal_is_rewarded_only_with_true_lead():
    """Controllo positivo: un segnale che conosce open[t+1]->open[t+2] deve stravincere, quello ritardato no."""
    p = fake(seed=3)
    t = np.arange(24 * 60, len(p.ts) - 3)
    fut = p.o[t + 2] / p.o[t + 1] - 1
    past = p.o[t] / p.o[t - 1] - 1
    z = Costs(fee=0, slip=((999, 0.0),))
    m, rk = p.universe(t, 14)
    good = simulate(p, t, build_weights(fut, m, np.ones_like(fut), "xs", 1), rk, z)["net"]
    none = simulate(p, t, build_weights(past, m, np.ones_like(past), "xs", 1), rk, z)["net"]
    assert good.mean() / good.std() > 1 and abs(none.mean() / none.std()) < 0.06


def test_costs_and_funding_accounting():
    p = fake(seed=5)
    t = np.arange(24 * 60, 24 * 100, 24)
    W = np.zeros((len(t), 14))
    W[:, 3] = 1.0
    rk = np.zeros((len(t), 14), int)
    s = simulate(p, t, W, rk, Costs(fee=1e-3, slip=((999, 0.0),)))
    e = t + 1
    assert s["cost"][0] == pytest.approx(1e-3) and s["turnover"][5] < 0.2
    # il funding pagato è la somma dei tassi negli istanti in cui si è in posizione
    exp = p.fund[e[0] + 1:e[1] + 1, 3].sum()
    assert -s["funding"][0] == pytest.approx(exp)
    assert s["gross"][0] == pytest.approx(p.o[e[1], 3] / p.o[e[0], 3] - 1)
