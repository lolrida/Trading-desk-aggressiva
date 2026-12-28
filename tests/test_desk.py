"""Il desk intero contro un broker finto: ordini, stop, kill, funding, riavvio."""
import orjson
import pytest

from desk.core.desk import Alpha, Desk
from desk.core.journal import Journal
from desk.core.killswitch import KillSwitch
from desk.core.limits import DESK_LIMITS
from desk.core.types import Instrument
from desk.data.arrears import Collector

BTC = "BTC-USD-PERP.HYPERLIQUID"


class FakeBroker:
    def __init__(self):
        self.t, self.sent, self.cancelled, self.desk, self.fill = 1_800_000_000.0, [], [], None, True

    def now(self): return self.t
    def quantize(self, iid, side, qty, px, kind): return int(qty * 1e5) / 1e5, px
    def cancel(self, oid):
        self.cancelled.append(oid)
        self.desk.on_cancel(oid)

    def submit(self, oid, iid, side, qty, px, kind, reduce_only):
        self.sent.append((oid, iid, side, qty, px, kind, reduce_only))
        if kind == "taker" and self.fill:
            m = self.desk.lg.marks[iid]
            p = m.ask if side > 0 else m.bid
            self.desk.on_fill(oid, qty, p, qty * p * 4.5e-4, False)
            self.desk.on_cancel(oid)


@pytest.fixture
def mk(tmp_path):
    def make(sub="a"):
        b, j = FakeBroker(), Journal(tmp_path / sub / "j")
        d = Desk(100_000, b, j, KillSwitch(tmp_path / sub))
        b.desk = d
        d.add_instrument(Instrument(BTC, "crypto", 4.5e-4, 1.5e-4))
        a = Alpha()
        a.name, a.instruments = "t1", (BTC,)
        d.add_alpha(a)
        d.start()
        return b, d, a
    return make


def q(b, d, px, dt=1.0):
    b.t += dt
    d.on_quote(BTC, px - 1, px + 1, 1, 1, b.t)
    return d.tick()


def test_order_flow_and_episode(mk):
    b, d, a = mk()
    q(b, d, 50_000)
    d.target(a, BTC, 0.2, "entro per test", stop=0.02)
    assert a.pos(BTC) == pytest.approx(0.2) and not d.orders and not d.risk.working
    q(b, d, 50_500)
    d.target(a, BTC, -0.1, "giro la posizione", stop=0.02)
    assert a.pos(BTC) == pytest.approx(-0.1)
    assert [s[6] for s in b.sent] == [False, True, False]      # apre, riduce, riapre dall'altro lato
    assert d.lg.episodes[0]["net"] == pytest.approx(0.2 * (50_499 - 50_001) - 0.2 * 4.5e-4 * (50_001 + 50_499))
    assert d.alloc.ev["t1"].n == 1


def test_stop_loss_closes_position(mk):
    b, d, a = mk()
    q(b, d, 50_000)
    d.target(a, BTC, 0.2, "entro", stop=0.01)
    q(b, d, 49_600)
    assert a.pos(BTC) == pytest.approx(0.2)
    q(b, d, 49_450)
    assert a.pos(BTC) == 0 and "stop" in d.fills_ring[-1]["reason"]


def test_kill_flattens_everything_and_blocks(mk):
    b, d, a = mk()
    q(b, d, 50_000)
    d.target(a, BTC, 0.5, "entro", stop=0.0)
    d.send(a, BTC, -1, 0.1, "quota passiva", px=50_300, kind="maker")
    assert d.orders
    (d.kill.root / "KILL").touch()                              # kill manuale da file
    q(b, d, 50_000)
    assert d.kill.tripped and a.pos(BTC) == 0 and not d.orders
    n = len(b.sent)
    d.target(a, BTC, 0.1, "provo a rientrare")
    assert len(b.sent) == n                                     # dopo il kill nessun nuovo rischio


def test_kill_keeps_trying_until_flat(mk):
    b, d, a = mk()
    q(b, d, 50_000)
    d.target(a, BTC, 0.5, "entro")
    b.fill = False                                              # l'exchange non esegue
    d.risk.trip("MANUAL", "prova")
    q(b, d, 50_000)
    k = [o for o in d.orders.values()]
    assert a.pos(BTC) and len(k) == 1 and k[0].reduce
    d.on_cancel(k[0].oid)
    b.fill = True
    q(b, d, 50_000)
    assert a.pos(BTC) == 0


def test_failed_closes_slow_down_but_never_stop(mk):
    """Se il mercato non esegue, i primi tentativi sono immediati e poi si rallenta: 283 ordini identici in tre minuti non servono."""
    b, d, a = mk()
    q(b, d, 50_000)
    d.target(a, BTC, 0.5, "entro")
    b.fill = False
    real = b.submit
    b.submit = lambda oid, *x: (real(oid, *x), None if b.fill else d.on_cancel(oid))      # IOC non eseguito: si cancella da solo
    d.risk.trip("MANUAL", "prova")
    n, at = len(b.sent), []
    for _ in range(600):
        k = len(b.sent)
        q(b, d, 50_000, 0.2)
        if len(b.sent) > k:
            at.append(b.t)
    assert 25 <= len(b.sent) - n <= 40 and at[4] - at[0] <= 1.0                            # cinque tentativi nel primo secondo
    assert max(y - x for x, y in zip(at, at[1:])) <= 5.3
    b.fill = True
    for _ in range(27):
        q(b, d, 50_000, 0.2)
    assert a.pos(BTC) == 0 and not d.orders


def test_closes_are_still_retried_after_hours_of_failures(mk):
    """Dopo un migliaio di tentativi l'attesa calcolata non entrava più in un numero, e il desk smetteva di provare a chiudere."""
    b, d, a = mk()
    q(b, d, 50_000)
    d.target(a, BTC, 0.5, "entro")
    b.fill = False
    real = b.submit
    b.submit = lambda oid, *x: (real(oid, *x), None if b.fill else d.on_cancel(oid))
    d.risk.trip("MANUAL", "prova")
    q(b, d, 50_000)
    d._tries["t1", BTC] = (5_000, b.t)
    n = len(b.sent)
    for _ in range(12):
        q(b, d, 50_000)
    assert 2 <= len(b.sent) - n <= 4
    b.fill = True
    for _ in range(6):
        q(b, d, 50_000)
    assert a.pos(BTC) == 0


def test_no_price_costs_no_attempt(mk):
    """Appena riavviati i prezzi mancano: quando arrivano la chiusura parte subito, senza attese accumulate."""
    b, d, a = mk()
    q(b, d, 50_000)
    d.target(a, BTC, 0.5, "entro")
    d.lg.marks[BTC].bid = d.lg.marks[BTC].ask = 0.0
    d.risk.trip("MANUAL", "prova")
    n = len(b.sent)
    for _ in range(100):
        b.t += 0.2
        d.tick()
    assert len(b.sent) == n and a.pos(BTC)
    q(b, d, 50_000, 0.2)
    assert a.pos(BTC) == 0


def test_daily_loss_limit_kills(mk):
    b, d, a = mk()
    q(b, d, 50_000)
    d.target(a, BTC, 0.8, "entro")                              # 40% dell'equity
    pos = a.pos(BTC)
    assert pos * 50_000 == pytest.approx(33_333, rel=0.01)      # rischio 1% con stop di default 3%
    lim = DESK_LIMITS.max_strategy_daily_loss
    q(b, d, 50_000 * (1 - 0.9 * lim * 3))                       # posizione = un terzo dell'equity
    assert a.pos(BTC) == pos                                    # appena sotto il limite: resta aperta
    q(b, d, 50_000 * (1 - 1.1 * lim * 3))
    assert a.pos(BTC) == 0 and "t1" in d.risk.disabled          # limite di strategia: chiude e si ferma fino a domani
    assert not d.kill.tripped                                   # il desk resta in piedi: il suo limite è il doppio
    n = len(b.sent)
    d.target(a, BTC, 0.1, "provo a rientrare")
    assert len(b.sent) == n


def test_status_says_how_old_the_last_price_is(mk):
    b, d, a = mk()
    b.t += 200
    assert d.status()["feed"] == pytest.approx(200, abs=2)      # mai ricevuto niente: si conta dall'avvio
    q(b, d, 50_000)
    assert d.status()["feed"] < 2
    b.t += 90
    assert d.status()["feed"] == pytest.approx(90, abs=2)


def test_midnight_resets_the_day_and_nothing_else(mk):
    b, d, a = mk()
    b.t = 1_800_000_000 // 86400 * 86400 + 86400 - 120          # due minuti a mezzanotte UTC
    q(b, d, 50_000)
    d.target(a, BTC, 0.8, "entro")
    low = 50_000 * (1 - 1.1 * DESK_LIMITS.max_strategy_daily_loss * 3)
    q(b, d, low)
    assert "t1" in d.risk.disabled and d.status()["day_pnl"] < -2000
    peak, eq = d.risk.peak, d.lg.equity()
    q(b, d, low, dt=180)                                        # passata la mezzanotte
    assert not d.risk.disabled and d.status()["day_pnl"] == 0 and d.risk.day_equity == pytest.approx(eq)
    assert d.risk.peak == peak                                  # il drawdown non si azzera col giorno
    d.target(a, BTC, 0.1, "nuovo giorno")
    assert a.pos(BTC) == pytest.approx(0.1)


def test_a_kill_does_not_expire_at_midnight(mk):
    b, d, a = mk()
    b.t = 1_800_000_000 // 86400 * 86400 + 86400 - 60
    q(b, d, 50_000)
    d.risk.trip("DAILY_LOSS", "prova")
    q(b, d, 50_000, dt=120)
    d.target(a, BTC, 0.1, "nuovo giorno")
    assert d.kill.tripped and a.pos(BTC) == 0


def test_rearm_after_a_drawdown_measures_from_here(mk):
    """Senza questo, dopo un blocco per drawdown il desk riarmato si bloccava di nuovo al primo istante, per sempre."""
    b, d, a = mk("x")
    d.risk.peak = 130_000.0                                     # calo del 23%, accumulato in più giorni
    q(b, d, 50_000)
    assert d.kill.info["code"] == "MAX_DRAWDOWN"
    old = d.dump()
    d.kill.rearm("causa capita, riparto da qui")
    b, d, a = mk("x")
    d.load(old)
    q(b, d, 50_000)
    assert not d.kill.tripped and d.risk.peak == pytest.approx(100_000)
    d.risk.peak = 110_000.0
    s = d.dump()
    b, d, a = mk("x")
    d.load(s)                                                   # un riavvio qualunque non azzera il massimo
    assert d.risk.peak == 110_000
    d.risk.peak = 120_000.0
    q(b, d, 50_000)
    assert d.kill.info["code"] == "MAX_DRAWDOWN"                # e il limite del 15% vale ancora, dal nuovo massimo


def test_rearm_after_another_kill_keeps_the_old_peak(mk):
    b, d, a = mk("x")
    d.risk.peak = 110_000.0
    q(b, d, 50_000)
    d.risk.trip("MANUAL", "prova")
    old = d.dump()
    d.kill.rearm("era solo una prova del blocco")
    b, d, a = mk("x")
    d.load(old)
    assert d.risk.peak == 110_000


def test_funding_on_the_hour(mk):
    b, d, a = mk()
    b.t = 1_800_000_000 - 1_800_000_000 % 3600 + 3590
    q(b, d, 50_000)
    d.target(a, BTC, 0.2, "entro")
    d.on_ref(BTC, index=50_000, funding=1e-4)
    e = d.lg.equity()
    q(b, d, 50_000, dt=20)
    assert e - d.lg.equity() == pytest.approx(0.2 * 50_000 * 1e-4)
    q(b, d, 50_000, dt=5)
    assert d.lg.funding_paid() == pytest.approx(1.0)            # una volta sola


def test_funding_while_the_desk_was_off(mk):
    """Spento tre ore con una posizione aperta: quelle ore si pagano, una volta sola, anche se il desk si riavvia di nuovo."""
    b, d, a = mk("x")
    b.t = 500_000 * 3600 + 1800
    q(b, d, 50_000)
    d.target(a, BTC, 0.2, "entro")
    q(b, d, 50_000)
    s = orjson.loads(orjson.dumps(d.dump()))
    b2, d2, a2 = mk("y")
    b2.t = b.t + 3 * 3600
    d2.load(s)
    q(b2, d2, 50_000)
    assert [r[4:] for r in d2.owed] == [[500_001, 500_003]] and d2.lg.funding_paid() == 0
    b3, d3, a3 = mk("z")
    b3.t = b2.t + 5
    d3.load(orjson.loads(orjson.dumps(d2.dump())))
    q(b3, d3, 50_000)
    assert len(d3.owed) == 1
    row, e = list(d3.owed[0]), d3.lg.equity()
    d3.pay_owed(row, {500_001: 1e-5, 500_002: 2e-5, 500_003: -1e-5})
    assert e - d3.lg.equity() == pytest.approx(0.2 * 49_999 * 2e-5) == d3.lg.funding_paid()
    d3.pay_owed(row, {500_001: 1e-5})
    assert e - d3.lg.equity() == pytest.approx(0.2 * 49_999 * 2e-5) and not d3.owed
    q(b3, d3, 50_000, dt=60)
    assert not d3.owed


def test_state_saved_before_this_rule_still_pays(mk):
    b, d, a = mk("x")
    b.t = 500_000 * 3600 + 3590
    q(b, d, 50_000)
    d.target(a, BTC, -0.2, "entro")
    s = {k: v for k, v in d.dump().items() if k not in ("hour", "owed")}
    b2, d2, a2 = mk("y")
    b2.t = b.t + 20
    d2.load(s)
    q(b2, d2, 50_000)
    assert [r[4:] for r in d2.owed] == [[500_001, 500_001]] and d2.owed[0][2] < 0


def test_funding_after_a_suspended_machine(mk):
    """Il processo sopravvive ma l'orologio salta: valgono i tassi storici di ogni ora, non l'ultimo tasso visto."""
    b, d, a = mk()
    b.t = 500_000 * 3600 + 3000
    q(b, d, 50_000)
    d.target(a, BTC, 0.2, "entro")
    d.on_ref(BTC, index=50_000, funding=1e-4)
    q(b, d, 50_000)
    q(b, d, 50_000, dt=4 * 3600)
    assert [r[4:] for r in d.owed] == [[500_001, 500_004]] and d.lg.funding_paid() == 0
    q(b, d, 50_000, dt=1200)                                       # l'ora dopo scocca normalmente
    assert d.lg.funding_paid() == pytest.approx(0.2 * 50_000 * 1e-4) and len(d.owed) == 1


def test_arrears_of_a_closed_position_hit_the_strategy(mk):
    b, d, a = mk("x")
    b.t = 500_000 * 3600 + 1800
    q(b, d, 50_000)
    d.target(a, BTC, 0.2, "entro")
    b2, d2, a2 = mk("y")
    b2.t = b.t + 3600
    d2.load(d.dump())
    q(b2, d2, 50_000)
    d2.target(a2, BTC, 0.0, "esco")
    e, pnl = d2.lg.equity(), d2.lg.strategy_pnl("t1")
    d2.pay_owed(list(d2.owed[0]), {500_001: 1e-4})
    assert a2.pos(BTC) == 0 and e - d2.lg.equity() == pytest.approx(0.2 * 49_999 * 1e-4) == pnl - d2.lg.strategy_pnl("t1")


def test_no_position_no_arrears(mk):
    b, d, a = mk("x")
    b.t = 500_000 * 3600 + 1800
    q(b, d, 50_000)
    b2, d2, a2 = mk("y")
    b2.t = b.t + 9 * 3600
    d2.load(d.dump())
    q(b2, d2, 50_000)
    assert not d2.owed


class Owing:
    """Quanto basta del desk per provare la riscossione."""

    def __init__(self, *rows): self.owed, self.paid = [list(r) for r in rows], []

    def pay_owed(self, row, rates):
        self.owed.remove(row)
        self.paid.append((row[0], row[1], rates))


def collect(c, desk, now):
    c.tick(desk, now)
    c.job.join(5)
    c.tick(desk, now)


def test_collector_retries_until_every_hour_is_known():
    ans = {"A": [{7: 1e-5}, {7: 1e-5, 8: 2e-5}], "B": [RuntimeError("giù"), {7: 0.0, 8: 0.0}]}
    asked = []

    async def read(net, i, a, b):
        asked.append(i)
        r = ans[i].pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    c = Collector(read, pause=0, retry=60)
    desk = Owing(["s1", "A", 1.0, 10.0, 7, 8], ["s2", "A", 2.0, 10.0, 7, 8], ["s1", "B", 1.0, 10.0, 7, 8])
    collect(c, desk, 1000.0)
    assert not desk.paid and len(desk.owed) == 3 and asked == ["A", "B"]          # due strategie, una sola lettura
    c.tick(desk, 1030.0)
    assert c.n == 1                                                               # non insiste prima di un minuto
    collect(c, desk, 1061.0)
    assert not desk.owed and [x[:2] for x in desk.paid] == [("s1", "A"), ("s2", "A"), ("s1", "B")]


def test_collector_gives_up_on_an_hour_never_published():
    async def read(net, i, a, b): return {7: 1e-5}
    c = Collector(read, pause=0, retry=60, tries=3)
    desk = Owing(["s1", "A", 1.0, 10.0, 7, 8])
    for k in range(3):
        assert desk.owed
        collect(c, desk, 1000.0 + 61 * k)
    assert desk.paid == [("s1", "A", {7: 1e-5})]


def test_restart_recovers_and_closes_orphans(mk):
    b, d, a = mk("x")
    q(b, d, 50_000)
    d.target(a, BTC, 0.2, "entro", stop=0.05)
    s = d.dump()
    b2, d2, a2 = mk("y")
    b2.t = b.t + 100
    d2.load(s)
    assert a2.pos(BTC) == pytest.approx(0.2)
    q(b2, d2, 50_000)
    assert d2.close_orphans(lambda i, qty, px: qty * px * 4.5e-4) == 1
    assert a2.pos(BTC) == 0 and d2.lg.equity() == pytest.approx(100_000 - 0.2 * 2 - 0.2 * 4.5e-4 * (50_001 + 49_999))


def test_unknown_fill_kills(mk):
    b, d, a = mk()
    q(b, d, 50_000)
    d.on_fill("FANTASMA", 1, 50_000, 0, False)
    assert d.kill.tripped


def test_reconcile_needs_persistence(mk):
    b, d, a = mk()
    q(b, d, 50_000)
    for _ in range(2):
        d.reconcile(100_000 + 900)
    d.reconcile(100_000)
    assert not d.kill.tripped
    for _ in range(3):
        d.reconcile(100_000 + 900)
    assert d.kill.tripped and d.kill.info["code"] == "LEDGER_MISMATCH"


class Venue(FakeBroker):
    """Come Hyperliquid: sotto i 10 dollari rifiuta tutto, tranne la chiusura esatta di quello che c'è sul conto."""
    def __init__(self):
        super().__init__()
        self.held = {}

    def quantize(self, iid, side, qty, px, kind): return round(int(qty * 1e5 + 1e-6) / 1e5, 5), px
    def dust(self, iid, side, qty, px): return qty * px < 10 and abs(self.held.get(iid, 0.0) + side * qty) > 1e-9

    def submit(self, oid, iid, side, qty, px, kind, reduce_only):
        if qty * px < 10 and self.dust(iid, side, qty, px):
            self.sent.append((oid, iid, side, qty, px, kind, reduce_only))
            self.desk.on_reject(oid, "NOTIONAL_BELOW_MINIMUM")
            return
        if kind == "taker" and self.fill:
            self.held[iid] = self.held.get(iid, 0.0) + side * qty
        super().submit(oid, iid, side, qty, px, kind, reduce_only)


def crumbs(tmp_path, sub):
    """Restano 5 dollari di venduto, con lo stop all'1%: come il 25/12, quando 1,52 dollari hanno fermato tutto il desk."""
    b = Venue()
    d = b.desk = Desk(100_000, b, Journal(tmp_path / sub / "j"), KillSwitch(tmp_path / sub))
    d.add_instrument(Instrument(BTC, "crypto", 4.5e-4, 1.5e-4))
    al = []
    for n in ("t1", "t2"):
        a = Alpha()
        a.name, a.instruments = n, (BTC,)
        d.add_alpha(a)
        al.append(a)
    d.start()
    q(b, d, 50_000)
    d.target(al[0], BTC, -0.0101, "entro", stop=0.01)
    d.target(al[0], BTC, -0.0001, "copro quasi tutto")
    assert al[0].pos(BTC) == pytest.approx(-0.0001)
    return b, d, al


def test_a_leftover_worth_a_few_dollars_is_closed_when_the_exchange_allows_it(tmp_path):
    b, d, (a, _) = crumbs(tmp_path, "a")
    q(b, d, 50_800)                                             # stop superato
    assert a.pos(BTC) == 0 and d.counts["rejects"] == 0


def test_a_leftover_the_exchange_would_refuse_never_stops_the_desk(tmp_path):
    b, d, (a, other) = crumbs(tmp_path, "b")
    d.target(other, BTC, 0.01, "un'altra strategia ha la stessa moneta: sul conto la chiusura non è più esatta")
    n = len(b.sent)
    for _ in range(300):
        q(b, d, 50_800)
    assert not d.kill.tripped and len(b.sent) == n and a.pos(BTC) and d.counts["rejects"] == 0
    assert sum("troppo piccola" in str(x) for x in d.j.ring) == 1       # scritto una volta, non a ogni prezzo
    d.risk.trip("MANUAL", "prova")
    for _ in range(3):
        q(b, d, 50_800)
    assert a.pos(BTC) == 0 and other.pos(BTC) == 0 and d.counts["rejects"] == 0      # chiusa l'altra, la chiusura torna esatta


def test_real_refusals_still_stop_the_desk(tmp_path):
    b, d, (a, _) = crumbs(tmp_path, "c")
    d.target(a, BTC, -0.5, "entro", stop=0.01)
    b.submit = lambda oid, *x: d.on_reject(oid, "conto sospeso")
    for _ in range(200):
        q(b, d, 51_000)
    assert d.kill.info["code"] == "REJECT_STORM"


# ---------------------------------------------------------------- ordini fantasma (28/12)
def test_a_full_fill_with_a_rounding_tail_ends_the_order(mk):
    """517365 pezzi eseguiti, riportati dal motore come 517364.99999999994: l'ordine è finito, non aspetta altro."""
    b, d, a = mk()
    b.quantize = lambda iid, side, qty, px, kind: (float(round(qty)), px)
    d.on_quote(BTC, 0.003747, 0.003749, 1, 1, b.t)
    oid = d.send(a, BTC, 1, 517365.0, "in coda", px=0.003747, kind="maker")
    d.on_fill(oid, 517364.99999999994, 0.003747, 0.0, True)
    assert not d.orders and not d.risk.working
    oid = d.send(a, BTC, 1, 517365.0, "in coda", px=0.003747, kind="maker")
    d.on_fill(oid, 517364.0, 0.003747, 0.0, True)                # un pezzo intero che manca invece conta
    assert list(d.orders) == [oid]


def test_an_order_the_exchange_no_longer_has_is_over(mk):
    b, d, a = mk()
    q(b, d, 50_000)
    oid = d.send(a, BTC, 1, 0.1, "in coda", px=49_950, kind="maker")
    b.cancel = lambda oid: False
    d.cancel(oid, "non serve più")
    assert not d.orders and not d.risk.working
    assert any(e["kind"] == "ghost" and e["oid"] == oid for e in d.j.ring)


def test_one_broken_order_does_not_stop_the_closing(mk):
    """Un errore su un ordine o su una posizione non deve lasciare aperto il resto. Resta comunque un errore, e si vede."""
    b, d, a = mk()
    q(b, d, 50_000)
    d.target(a, BTC, 0.5, "entro")
    d.send(a, BTC, 1, 0.1, "in coda", px=49_950, kind="maker")
    def boom(oid): raise RuntimeError("order not found in cache")
    b.cancel = boom
    d.risk.trip("MANUAL", "prova")
    with pytest.raises(RuntimeError, match="not found"):
        q(b, d, 50_000)
    assert a.pos(BTC) == 0


def test_a_close_that_never_answers_is_sent_again(mk):
    """Una chiusura rimasta «in volo» per sempre bloccherebbe tutte le successive."""
    b, d, a = mk()
    q(b, d, 50_000)
    d.target(a, BTC, 0.5, "entro")
    b.fill, b.close_wait = False, 30.0
    b.cancel = lambda oid: False
    d.risk.trip("MANUAL", "prova")
    q(b, d, 50_000)
    n = len(b.sent)
    q(b, d, 50_000, 10)
    assert len(b.sent) == n and a.pos(BTC)                       # si aspetta
    b.fill = True
    q(b, d, 50_000, 25)
    assert len(b.sent) == n + 1 and a.pos(BTC) == 0
