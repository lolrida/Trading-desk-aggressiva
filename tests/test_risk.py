import math

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from desk.core.killswitch import KillSwitch
from desk.core.limits import CLASS_LIMITS, DESK_LIMITS, tighten
from desk.core.risk import RiskEngine
from desk.core.types import Fill, Intent

T0 = 1_800_000_000.0


def intent(**k):
    d = dict(strategy="s", instrument="BTC", side=1, qty=0.1, px=50_000, reason="test")
    return Intent(**{**d, **k})


def fill(r, it, qty, px=None, fee=0.0, ts=T0):
    ep = r.lg.on_fill(Fill(it.strategy, it.instrument, it.side, qty, px or it.px, fee, ts))
    r.lg.pos.get((it.strategy, it.instrument)) and setattr(r.lg.pos[(it.strategy, it.instrument)], "stop", it.stop)
    r.invalidate()
    return ep


def test_limits_cannot_be_loosened(desk):
    with pytest.raises(ValueError):
        tighten(DESK_LIMITS, max_daily_loss=0.10)
    with pytest.raises(ValueError):
        tighten(CLASS_LIMITS["crypto"], default_stop=0.001)
    assert tighten(DESK_LIMITS, max_daily_loss=0.01).max_daily_loss == 0.01
    from dataclasses import FrozenInstanceError, replace
    with pytest.raises(ValueError):   # nemmeno aggirando tighten()
        RiskEngine(desk.lg, desk.kill, desk.j, desk=replace(DESK_LIMITS, max_gross_leverage=50))
    with pytest.raises(ValueError):
        RiskEngine(desk.lg, desk.kill, desk.j, classes={**CLASS_LIMITS, "crypto": replace(CLASS_LIMITS["crypto"], max_leverage=20)})
    with pytest.raises(FrozenInstanceError):
        DESK_LIMITS.max_daily_loss = 1
    with pytest.raises(TypeError):
        CLASS_LIMITS["crypto"] = None


def test_agreed_ceilings():
    """I tetti concordati. Stringere un limite non tocca questa prova; per allargarlo bisogna cambiare anche questi numeri, e lo decide solo chi possiede il desk."""
    from dataclasses import asdict

    from desk.core.limits import ClassLimits, DeskLimits
    agreed = DeskLimits(max_daily_loss=0.04, soft_daily_loss=0.02, max_drawdown=0.15, max_heat=0.10, max_gross_leverage=6.0, max_cluster_net=3.0, max_strategy_daily_loss=0.02,
                        max_strategy_gross=2.5, max_trade_risk=0.01, max_orders_per_sec=20, max_orders_per_min=400, runaway_orders_per_min=900, max_consecutive_rejects=25,
                        max_feed_silence_sec=45.0, max_ledger_mismatch=0.005, min_order_usd=10.0, target_daily_vol=0.012)
    tighten(agreed, **asdict(DESK_LIMITS))                       # solleva se un limite di oggi è più largo
    # leva, posizione, ordine, stop di default, distanza dal prezzo, età della quota
    top = {"crypto": (4.0, 1.5, 0.50, 0.030, 0.010, 8.0), "fx": (6.0, 3.0, 1.00, 0.008, 0.004, 30.0), "index": (5.0, 2.5, 0.80, 0.015, 0.005, 20.0),
           "equity": (3.0, 1.0, 0.40, 0.030, 0.010, 20.0), "commodity": (3.0, 1.0, 0.40, 0.025, 0.008, 20.0), "prediction": (0.30, 0.03, 0.02, 1.0, 0.10, 30.0)}
    assert set(CLASS_LIMITS) == set(top)
    for k, v in top.items():
        tighten(ClassLimits(*v), **asdict(CLASS_LIMITS[k]))


@pytest.mark.parametrize("bad", [dict(qty=float("nan")), dict(px=float("inf")), dict(qty=0), dict(qty=-1), dict(side=0),
                                 dict(side=2), dict(stop=float("nan")), dict(stop=-0.1), dict(px=0)])
def test_malformed_orders_denied(desk, bad):
    assert desk.check(intent(**bad), T0).code == "BAD_ORDER"


def test_reason_is_mandatory(desk):
    assert desk.check(intent(reason="  "), T0).code == "NO_REASON"


def test_oversize_is_shrunk_not_passed(desk):
    v = desk.check(intent(qty=100), T0)            # 5 milioni su 100k di equity
    assert v.ok and v.code == "RESIZED"
    # con lo stop di default al 3% vince il rischio per trade: 1% / 3% = 33% dell'equity
    assert v.detail == "TRADE_RISK" and v.qty * 50_000 == pytest.approx(33_333, rel=0.01)


def test_tight_stop_cannot_unlock_infinite_size(desk):
    v = desk.check(intent(qty=100, stop=1e-9), T0)
    assert v.qty * 50_000 <= CLASS_LIMITS["crypto"].max_order * 100_000 + 1


def test_stale_quote_and_collar(desk):
    assert desk.check(intent(), T0 + 9).code == "STALE_QUOTE"
    assert desk.check(intent(px=51_000), T0).code == "PRICE_COLLAR"


def test_pending_orders_count(desk):
    tot = 0.0
    for k in range(60):
        it = intent(strategy=f"s{k}", qty=1, stop=0.01)
        v = desk.check(it, T0 + k * 0.1)
        if v.ok:
            desk.reserve(f"o{k}", it, v.qty)
            tot += v.qty * 50_000
    assert tot <= CLASS_LIMITS["crypto"].max_position * 100_000 * 1.001     # 1.5x sul singolo strumento
    assert desk.exposure()["heat"] <= DESK_LIMITS.max_heat * 100_000 * 1.001


def test_daily_loss_trips_kill_and_only_reduction_passes(desk):
    it = intent(qty=1.0, stop=0.03)
    fill(desk, it, 1.0)
    desk.lg.on_mark("BTC", 45_900, 45_910, T0 + 1)          # -4100 = -4.1%
    out = desk.tick(T0 + 1)
    assert out["kill"] and desk.kill.info["code"] == "DAILY_LOSS"
    assert desk.check(intent(px=45_900), T0 + 1).code == "KILLED"
    v = desk.check(intent(side=-1, qty=5, px=45_900, reduce_only=True), T0 + 1)
    assert v.ok and v.qty == pytest.approx(1.0)            # mai oltre la posizione


def test_kill_survives_restart_and_needs_reason_to_rearm(desk):
    desk.trip("TEST", "prova")
    k2 = KillSwitch(desk.kill.root)
    assert k2.tripped and k2.info["code"] == "TEST"
    with pytest.raises(ValueError):
        k2.rearm("ok")
    k2.rearm("controllato a mano, tutto regolare")
    assert not KillSwitch(desk.kill.root).tripped


def test_manual_kill_file_and_corrupt_state(desk):
    desk.kill.manual_file.write_text("panico")
    assert desk.tick(T0 + 1)["kill"] and desk.kill.info["code"] == "MANUAL"
    desk.kill.state_file.write_text("{rotto")
    assert KillSwitch(desk.kill.root).tripped      # stato illeggibile = fermo


def test_kill_from_other_process(desk):
    """Un kill deciso da un altro processo si adotta col suo motivo: non lo si perde e non lo si riscrive."""
    seen = []
    desk.kill.callbacks.append(lambda code, why: seen.append((code, why)))
    KillSwitch(desk.kill.root).trip("WATCHDOG", "processo principale muto")
    before = desk.kill.state_file.read_bytes()
    assert desk.tick(T0 + 1)["kill"] and desk.kill.info["code"] == "WATCHDOG"
    assert seen == [("WATCHDOG", "processo principale muto")] and desk.kill.state_file.read_bytes() == before
    desk.tick(T0 + 2)
    assert len(seen) == 1                          # l'avviso parte una volta sola


def test_corrupt_kill_file_from_other_process_still_stops(desk):
    desk.kill.state_file.write_text("{rotto")
    assert desk.tick(T0 + 1)["kill"] and desk.kill.info["code"] == "EXTERNAL"


def test_soft_loss_halves_size(desk):
    a = desk.check(intent(qty=100, stop=0.03), T0).qty
    desk.lg.closed_pnl["x"] = -2_100
    desk.invalidate()
    b = desk.check(intent(qty=100, stop=0.03), T0 + 1).qty
    assert b == pytest.approx(a * 0.5 * 0.979, rel=0.01)


def test_strategy_daily_stop_isolated(desk):
    fill(desk, intent(strategy="bad", qty=0.5), 0.5)
    px = 50_000 - 1.1 * DESK_LIMITS.max_strategy_daily_loss * 100_000 / 0.5      # 10% oltre il limite di strategia
    desk.lg.on_mark("BTC", px, px + 10, T0 + 1)
    out = desk.tick(T0 + 1)
    assert out["stop_strategies"] == ["bad"] and not out["kill"]
    assert desk.check(intent(strategy="bad", px=px), T0 + 1).code == "STRATEGY_DISABLED"
    assert desk.check(intent(strategy="good", px=px), T0 + 1).ok
    desk.lg.on_mark("BTC", px, px + 10, T0 + 86_400)
    desk.on_feed(T0 + 86_400)
    desk.tick(T0 + 86_400)                                  # il giorno dopo riparte
    assert desk.check(intent(strategy="bad", px=px), T0 + 86_400).ok


def test_feed_silence_with_position(desk):
    desk.on_feed(T0)
    desk.tick(T0 + 100)
    assert not desk.kill.tripped                            # nessuna posizione, nessun kill
    fill(desk, intent(), 0.1)
    desk.tick(T0 + 100)
    assert desk.kill.info["code"] == "FEED_SILENT"


def test_prices_that_never_arrive_after_a_restart(desk):
    """Un nodo ripartito con posizioni aperte e senza prezzi non può restare così in silenzio: vale lo stesso limite, col tempo di collegarsi."""
    fill(desk, intent(), 0.1)
    desk.tick(T0)
    desk.tick(T0 + 134)
    assert not desk.kill.tripped
    desk.tick(T0 + 136)
    assert desk.kill.info["code"] == "FEED_SILENT"


def test_a_slow_start_is_not_silence(desk):
    fill(desk, intent(), 0.1)
    desk.tick(T0)
    desk.on_feed(T0 + 130)
    desk.tick(T0 + 170)
    assert not desk.kill.tripped
    desk.tick(T0 + 176)                                     # dal primo prezzo in poi valgono i 45 secondi
    assert desk.kill.info["code"] == "FEED_SILENT"


def test_runaway_orders_kill(desk):
    n = 0
    for k in range(2_000):
        t = T0 + k * 0.03                                   # 33 ordini al secondo
        desk.lg.on_mark("BTC", 49_995, 50_005, t)
        fill(desk, intent(qty=0.001), 0.001, ts=t)
        v = desk.check(intent(side=-1, qty=0.001, reduce_only=True), t)
        n += v.ok
        if desk.kill.tripped:
            break
    # scatta al raggiungimento della soglia; l'ordine che riduce passa comunque, o non si potrebbe chiudere
    assert desk.kill.info["code"] == "RUNAWAY_ORDERS" and n == DESK_LIMITS.runaway_orders_per_min + 1
    assert desk.check(intent(qty=0.001), t).code == "KILLED"


def test_fx_cluster_sign(desk):
    """Long EUR e long USDJPY si compensano sul dollaro; long EUR e short USDJPY si sommano."""
    fill(desk, intent(instrument="EUR", qty=100_000, px=1.07), 100_000)
    fill(desk, intent(instrument="JPY", qty=600, px=160), 600)
    assert abs(desk.exposure()["cluster"]["usd"]) < 12_000


def test_reconcile(desk):
    assert desk.reconcile(100_100)
    assert not desk.reconcile(101_000) and desk.kill.info["code"] == "LEDGER_MISMATCH"


def test_prediction_is_capped_at_cost(desk):
    v = desk.check(intent(instrument="YES", qty=1e6, px=0.405), T0)
    assert v.qty * 0.405 <= DESK_LIMITS.max_trade_risk * 100_000 * 1.001


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.lists(st.tuples(st.sampled_from(["a", "b", "c", "d"]), st.sampled_from(["BTC", "ETH", "SPX", "NVDA", "EUR", "JPY", "OIL"]),
                          st.sampled_from([1, -1]), st.floats(1, 5e6), st.floats(0, 0.2), st.booleans(), st.booleans()),
                min_size=1, max_size=60))
def test_no_sequence_breaks_limits(tmp_path_factory, seq):
    """Qualunque sequenza di ordini, eseguiti o lasciati in coda, resta dentro i limiti (a prezzi fermi)."""
    from desk.core.journal import Journal
    from desk.core.ledger import Ledger
    from desk.core.types import Instrument
    d = tmp_path_factory.mktemp("r")
    lg = Ledger(100_000)
    px = {"BTC": 50_000, "ETH": 2_000, "SPX": 7_000, "NVDA": 140, "EUR": 1.07, "JPY": 160, "OIL": 80}
    cl = {"BTC": "crypto", "ETH": "crypto", "SPX": "index", "NVDA": "equity", "EUR": "fx", "JPY": "fx", "OIL": "commodity"}
    for i, p in px.items():
        lg.add_instrument(Instrument(i, cl[i], 0, 0))
        lg.on_mark(i, p, p, T0)
    j = Journal(d / "j")
    r = RiskEngine(lg, KillSwitch(d / "v"), j)
    r.tick(T0)
    for k, (s, i, side, usd, stop, taken, red) in enumerate(seq):
        t = T0 + k * 0.2
        for q, p in px.items():
            lg.on_mark(q, p, p, t)
        it = Intent(s, i, side, usd / px[i], px[i], "prop", stop=stop, reduce_only=red)
        before = lg.pos.get((s, i))
        before = before.qty if before else 0.0
        v = r.check(it, t)
        assert v.qty <= it.qty + 1e-9
        if not v.ok:
            continue
        if red:
            assert abs(before + side * v.qty) <= abs(before) + 1e-9     # una riduzione non apre mai
        if taken:
            fill(r, it, v.qty, ts=t)
        elif not red:
            r.reserve(f"o{k}", it, v.qty)
        x, E = r.exposure(), 100_000
        assert x["gross"] <= DESK_LIMITS.max_gross_leverage * E * 1.0001
        assert all(n <= CLASS_LIMITS[c].max_leverage * E * 1.0001 for c, n in x["by_class"].items())
        for inst in px:
            assert abs(lg.net.get(inst, 0)) * px[inst] <= CLASS_LIMITS[cl[inst]].max_position * E * 1.0001
        assert not math.isnan(x["heat"])
    j.close()
