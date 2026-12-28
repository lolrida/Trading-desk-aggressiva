"""Tutto ciò che sta intorno al desk: watchdog, orari dei segnali, portafogli a pesi, avvisi, supervisore, dashboard."""
import asyncio
import json
import os
import signal
import subprocess
import sys
import threading
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from desk import __main__ as main
from desk.core.desk import Desk
from desk.core.journal import Journal, recent
from desk.core.killswitch import KillSwitch
from desk.core.types import Instrument
from desk.monitor import alerts, server, watchdog
from desk.ops import place, supervisor
from desk.signals.scheduler import Job, due
from desk.strategies.momentum import Factory, Momentum, Portfolio
from tests.test_desk import FakeBroker

SLEEP = [sys.executable, "-c", "import time; time.sleep(60)"]


def switched_on() -> subprocess.Popen:
    """Un processo che da fuori sembra un desk acceso."""
    p = subprocess.Popen([*SLEEP, "desk", "up"])
    while not place.is_desk(p.pid):
        time.sleep(0.01)
    return p

T0 = 1_800_000_000.0


# ---------------------------------------------------------------------- watchdog
def st(**k):
    return {"wall": T0, "positions": [{}], "equity": 100_000.0, "day_pnl": 0.0, "peak": 100_000.0, "exposure": {"gross": 50_000.0}} | k


@pytest.mark.parametrize("s,code", [
    (st(), None), (st(wall=T0 - 40), None), (st(wall=T0 - 50), "NODE_SILENT"), (st(wall=T0 - 5000, positions=[]), None),
    (st(equity=95_900.0, day_pnl=-4_100.0), None),                          # il nodo ha la precedenza: il watchdog interviene poco dopo
    (st(equity=95_500.0, day_pnl=-4_500.0), "WATCHDOG_DAILY_LOSS"),
    (st(equity=83_000.0), "WATCHDOG_DRAWDOWN"), (st(exposure={"gross": 790_000.0}), "WATCHDOG_LEVERAGE")])
def test_watchdog_rules(s, code):
    r = watchdog.check(s, T0)
    assert (r and r[0]) == code


def test_absence_is_told_at_restart(tmp_path, monkeypatch):
    """Macchina spenta tre ore e mezza con posizioni aperte: al ritorno si dice da quando e quante erano."""
    boot = 1797943183.0
    a, b = st(wall=boot - 12433), st(wall=boot - 12440)
    n = len(a["positions"]) + len(b["positions"])
    lv, m = watchdog.absence([a, b, st(wall=boot - 1, positions=[])], boot)
    assert lv == "ATTENZIONE" and "3 ore e 27 minuti, dal 22/12 alle 09:12 UTC" in m and f"con {n} posizioni" in m
    assert "fermo 10 minuti" in watchdog.absence([st(wall=boot - 600)], boot)[1]
    assert watchdog.absence([st(wall=boot - 200)], boot) is None                                   # un riavvio normale
    assert watchdog.absence([st(wall=boot - 9000, positions=[])], boot) is None                    # fermo, ma senza niente in mano
    assert watchdog.absence([a, st(wall=boot - 2)], boot) is None                                  # è ripartito solo il controllore
    assert watchdog.absence([], boot) is None

    sent = []
    (tmp_path / "status-hl.json").write_text(json.dumps(st(wall=time.time() - 7200)))
    monkeypatch.setattr(watchdog, "STATE", tmp_path)
    monkeypatch.setattr(watchdog, "Alerts", lambda: type("A", (), {"channels": [], "send": lambda _, t, level="INFO", **k: sent.append((level, t))})())

    def end(_): raise KeyboardInterrupt
    monkeypatch.setattr(watchdog.time, "sleep", end)
    with pytest.raises(KeyboardInterrupt):
        watchdog.main()
    assert [x for x, _ in sent] == ["INFO", "ATTENZIONE"] and "2 ore e 0 minuti" in sent[1][1]


def test_watchdog_sums_the_nodes():
    a, b = st(equity=72_500.0, day_pnl=-2_500.0, peak=75_000.0), st(equity=23_400.0, day_pnl=-1_600.0, peak=25_000.0)
    assert watchdog.check(a, T0) is None and watchdog.total([a, b])[0] == "TOTAL_DAILY_LOSS"
    assert watchdog.total([a, st(equity=25_000.0, peak=25_000.0)]) is None


# ---------------------------------------------------------------------- orari
def test_after_a_kill_someone_checks_that_everything_closed():
    p = [{"instrument": "BTC-USD-PERP.HYPERLIQUID"}]
    s = lambda name, wall, pos: {"name": name, "wall": wall, "positions": pos}
    w = watchdog.AfterKill()
    assert w.step([s("hl", 1000, p)], 1000, 1001) is None                                     # troppo presto
    assert w.step([s("hl", 1001, p)], 1000, 1006) is None                                     # stato scritto prima delle chiusure: si aspetta
    assert w.step([s("hl", 1006, p), s("poly", 1006, [])], 1000, 1007) is None                # sta chiudendo
    lvl, txt = w.step([s("hl", 1031, p), s("poly", 1031, [])], 1000, 1032)
    assert lvl == "ATTENZIONE" and "BTC-USD-PERP" in txt and "poly" not in txt
    assert w.step([s("hl", 1040, p)], 1000, 1041) is None                                     # un avviso ogni cinque minuti, non a ogni giro
    assert w.step([s("hl", 1400, p)], 1000, 1401)[0] == "ATTENZIONE"
    assert w.step([s("hl", 1410, [])], 1000, 1411)[1].startswith("tutto chiuso")
    assert w.step([s("hl", 1420, [])], 1000, 1421) is None
    assert w.step([s("hl", 2010, [])], 2000, 2011)[1] == "tutto chiuso entro 11 secondi dal kill"     # un altro kill riparte da capo
    dead = s("poly", 2990, p)                                                                 # morto prima del kill, con una posizione aperta
    assert w.step([s("hl", 3010, []), dead], 3000, 3011) is None
    assert "poly: BTC" in w.step([s("hl", 3031, []), dead], 3000, 3032)[1]
    assert w.step([s("hl", 4010, []), s("alpaca", 100, [])], 4000, 4011)[1].startswith("tutto chiuso")     # spento da giorni e vuoto: non blocca


def test_crumbs_after_a_kill_are_not_an_alarm():
    w, s = watchdog.AfterKill(), lambda t, *v: {"name": "hl", "wall": t, "positions": [{"instrument": f"X{i}.HYPERLIQUID", "notional": x} for i, x in enumerate(v)]}
    assert w.step([s(1031, -1.5, 900.0)], 1000, 1032)[1].count("X") == 1                      # si nomina solo quella vera
    assert "tutto chiuso" in (t := w.step([s(1400, -1.5)], 1000, 1401)[1]) and "10 dollari" in t
    assert not watchdog.crumb({"instrument": "X.HYPERLIQUID", "notional": 0.0, "qty": 100.0, "avg": 50.0})      # senza prezzo vale zero, ma è una posizione vera


def test_crumbs_are_not_shown_as_investments(tmp_path, monkeypatch):
    """Il 28/12 l'app diceva «restano 9 investimenti da chiudere»: erano nove frazioni di quota da meno di un centesimo."""
    from desk.monitor import server
    p = [{"strategy": "poly_lp", "instrument": f"m{i}:YES.POLYMARKET", "qty": 0.0034, "avg": 0.19, "notional": 0.0} for i in range(9)]
    big = {"strategy": "poly_lp", "instrument": "m:NO.POLYMARKET", "qty": 100.0, "avg": 0.4, "notional": 42.0}
    assert server.held([{"name": "poly", "positions": [*p, big]}]) == [big | {"node": "poly"}]


def test_kill_command_reports_what_really_happened(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(main, "ROOT", tmp_path)
    (tmp_path / "var/state").mkdir(parents=True)
    f = tmp_path / "var/state/status-hl.json"
    put = lambda pos, kill, age=-5: f.write_text(json.dumps({"name": "hl", "wall": time.time() - age, "positions": pos, "kill": kill}))
    put([], None, 60)
    assert main.closing(3) == 1 and "nessun nodo è in funzione: le 0 posizioni" in capsys.readouterr().out
    put([{}, {}], {"code": "MANUAL"})
    assert main.closing(1) == 1 and "restano aperte: 2 posizioni su hl" in capsys.readouterr().out
    put([], None)                                                # nessuna posizione, ma il nodo non ha visto il kill: non è fatta
    assert main.closing(1) == 1 and "non ha confermato" in capsys.readouterr().out
    g = tmp_path / "var/state/status-poly.json"                    # un nodo morto con posizioni aperte: dire "tutto chiuso" sarebbe falso
    g.write_text(json.dumps({"name": "poly", "wall": time.time() - 300, "positions": [{}], "kill": None}))
    put([], {"code": "MANUAL"})
    assert main.closing(1) == 1 and "1 posizioni su poly" in capsys.readouterr().out
    g.unlink()
    put([], {"code": "MANUAL"})
    assert main.closing(3) == 0 and "tutto chiuso" in capsys.readouterr().out


def test_jobs_run_on_time_and_back_off():
    h = 1_800_000_000 // 86400 * 86400
    d = Job("g", [], at=(0, 2), last=h - 3600)
    assert not due(d, h + 60) and due(d, h + 121)
    d.last = h + 130
    assert not due(d, h + 7200) and due(d, h + 86400 + 121)
    o = Job("o", [], hourly=1, last=h + 65)
    assert not due(o, h + 3599) and not due(o, h + 3630) and due(o, h + 3661)
    e = Job("e", [], every=600, last=h)
    assert not due(e, h + 599) and due(e, h + 600)
    e.fails = 3                                                             # dopo tre errori si aspettano almeno 240 secondi
    e.every = 10
    assert not due(e, h + 239) and due(e, h + 241)
    e.fails = 9                                                             # se il sito torna, chi gira spesso se ne accorge entro 5 minuti
    assert not due(e, h + 299) and due(e, h + 300)
    for j in (Job("lento", [], every=1200), Job("ogni ora", [], hourly=1), Job("ogni giorno", [], at=(0, 2))):
        j.last, j.fails = h + 200, 1                                          # un errore solo non deve costare il turno intero
        assert not due(j, h + 259) and due(j, h + 261), j.name
        j.fails = 0
        assert not due(j, h + 261), j.name
        j.fails = 12
        assert due(j, h + 200 + (1200 if j.every else 3600)), j.name


def test_a_broken_signal_is_reported_once_and_so_is_its_recovery():
    from desk.signals.scheduler import news
    j, out = Job("poly_lp", [], every=600), []
    for ok in [False] * 9 + [True, True, False, True]:
        before = j.fails
        j.fails, j.msg = 0 if ok else before + 1, "sito non raggiungibile"
        out.append(news(j, before))
    assert [i for i, x in enumerate(out) if x] == [3, 9]                        # al quarto errore e al ritorno; un errore isolato non fa rumore
    assert out[3][0] == "ATTENZIONE" and "sito non raggiungibile" in out[3][1] and "dopo 9 errori" in out[9][1]


def test_a_node_alive_but_without_prices_is_reported():
    s = lambda feed, **k: st(name="polymarket", feed=feed, **k)
    assert watchdog.blind(s(60)) == 0 and watchdog.blind(s(130)) == 130 and watchdog.blind(st()) == 0
    assert watchdog.blind(s(5000, venue={"open": False})) == 0 and watchdog.blind(s(5000, venue={"open": True})) == 5000       # a borsa chiusa è normale
    told = {}
    assert watchdog.dark([s(200)], 1000, told) == []
    assert "nessun prezzo da 5 minuti" in watchdog.dark([s(301)], 1100, told)[0][1]
    assert watchdog.dark([s(900)], 1700, told) == [] and len(watchdog.dark([s(4000)], 4800, told)) == 1                      # poi uno l'ora
    assert watchdog.dark([s(3)], 4900, told) == [("INFO", "polymarket: i prezzi sono tornati")] and watchdog.dark([s(3)], 5000, told) == []


# ---------------------------------------------------------------------- portafogli a pesi
IDS = ("BTC-USD-PERP.HYPERLIQUID", "ETH-USD-PERP.HYPERLIQUID")


def folio(tmp_path, w, cls=Portfolio, **k):
    f = tmp_path / "w.json"
    f.write_text(json.dumps({"ts": time.time(), "decision": 1, "weights": w}))
    a = cls(f, **k)
    a.name = getattr(a, "name", "") if cls is not Portfolio else "f"
    b, j = FakeBroker(), Journal(tmp_path / "j")
    d = Desk(100_000, b, j, KillSwitch(tmp_path / "v"))
    b.desk = d
    for i in IDS:
        d.add_instrument(Instrument(i, "crypto", 4.5e-4, 1.5e-4))
    d.add_alpha(a, "CONFIRMED")
    d.start()

    def go(px=(50_000, 2_000)):
        b.t += 6
        for i, p in zip(IDS, px):
            d.on_quote(i, p * 0.9999, p * 1.0001, 1, 1, b.t)
        d.tick()
    return f, a, b, d, go


def test_portfolio_reaches_weights_then_rests(tmp_path):
    f, a, b, d, go = folio(tmp_path, {IDS[0]: 0.3, IDS[1]: -0.2}, max_age_h=12)
    go()
    go()
    B = a.budget()
    assert a.pos(IDS[0]) * 50_000 == pytest.approx(0.3 * B, rel=0.01) and a.pos(IDS[1]) * 2_000 == pytest.approx(-0.2 * B, rel=0.01)
    n = len(b.sent)
    for _ in range(5):
        go((50_500, 1_990))                                                 # piccoli scostamenti: non si paga per inseguirli
    assert len(b.sent) == n and a.done == 1
    f.write_text(json.dumps({"ts": time.time(), "decision": 2, "weights": {IDS[1]: 0.1}}))
    go()
    go()
    assert a.pos(IDS[0]) == 0 and a.pos(IDS[1]) > 0 and a.done == 2


def test_portfolio_closes_when_weights_become_empty(tmp_path):
    f, a, b, d, go = folio(tmp_path, {IDS[0]: 0.3}, max_age_h=12)
    go()
    assert a.pos(IDS[0]) > 0
    f.write_text(json.dumps({"ts": time.time(), "decision": 2, "weights": {}}))
    go()
    go()
    assert a.pos(IDS[0]) == 0 and a.done == 2


def test_portfolio_closes_on_stale_signal(tmp_path):
    f, a, b, d, go = folio(tmp_path, {IDS[0]: 0.3}, max_age_h=12)
    go()
    assert a.pos(IDS[0]) > 0
    f.write_text(json.dumps({"ts": time.time() - 13 * 3600, "decision": 2, "weights": {IDS[0]: 0.3}}))
    go()
    go()
    assert a.pos(IDS[0]) == 0


def test_portfolio_survives_missing_or_broken_file(tmp_path):
    a = Factory(tmp_path / "manca.json")
    assert a.w == {} and a.instruments == () and a.name == "fabbrica" and Momentum(tmp_path / "manca.json").name == "momentum"
    (tmp_path / "w.json").write_text("{rotto")
    assert Portfolio(tmp_path / "w.json", max_age_h=1).w == {}


# ---------------------------------------------------------------------- avvisi, journal
def test_alerts_without_keys_only_write_the_file(tmp_path, monkeypatch):
    for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "DISCORD_WEBHOOK_URL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(alerts, "LOG", tmp_path / "a.log")
    monkeypatch.setattr(alerts, "load_env", lambda: None)
    monkeypatch.setattr(alerts, "_post", lambda *a, **k: pytest.fail("nessuna chiave: non si deve uscire in rete"))
    al = alerts.Alerts()
    al.send("prova")
    al.send("prova")
    al.send("altra", "KILL")
    time.sleep(0.05)
    assert al.channels == [] and (tmp_path / "a.log").read_text().count("\n") == 2


def test_failed_delivery_never_logs_the_token(tmp_path, monkeypatch):
    monkeypatch.setattr(alerts, "LOG", tmp_path / "a.log")
    monkeypatch.setattr(alerts, "load_env", lambda: None)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:SEGRETO")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    monkeypatch.setattr(alerts.time, "sleep", lambda s: None)

    def boom(url, body, timeout=10):
        raise OSError(url)
    monkeypatch.setattr(alerts, "_post", boom)
    alerts.Alerts()._deliver("ciao")
    s = (tmp_path / "a.log").read_text()
    assert "consegna fallita" in s and "SEGRETO" not in s


def test_each_process_reads_only_its_own_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "vero")
    for k in ("TELEGRAM_BOT_TOKEN", "DISCORD_WEBHOOK_URL", "ALPACA_PAPER_SECRET"):
        monkeypatch.delenv(k, raising=False)
    (tmp_path / ".env").write_text("# commento\nTELEGRAM_CHAT_ID=falso\nTELEGRAM_BOT_TOKEN='due'\nDISCORD_WEBHOOK_URL=\nALPACA_PAPER_SECRET=x\n")
    alerts.load_env(tmp_path / ".env")
    assert os.environ["TELEGRAM_CHAT_ID"] == "vero" and os.environ.pop("TELEGRAM_BOT_TOKEN") == "due"
    assert "DISCORD_WEBHOOK_URL" not in os.environ and "ALPACA_PAPER_SECRET" not in os.environ


def test_recent_keeps_important_events_among_quotes():
    ring = [{"ts": i, "kind": "order", "order": "maker"} for i in range(1000)] + [{"ts": 5.5, "kind": "KILL"}]
    ring.sort(key=lambda e: e["ts"])
    r = recent(ring)
    assert any(e["kind"] == "KILL" for e in r) and len(r) == 31 and [e["ts"] for e in r] == sorted(e["ts"] for e in r)


# ---------------------------------------------------------------------- supervisore
def test_supervisor_restarts_and_stops(tmp_path, monkeypatch, capsys):
    for k, v in {"VAR": tmp_path, "LOGS": tmp_path / "logs", "PID": tmp_path / "state/s.pid", "STATE": tmp_path / "state/services.json"}.items():
        monkeypatch.setattr(supervisor, k, v)
    sv = [supervisor.Service("muore", [sys.executable, "-c", "raise SystemExit(3)"]), supervisor.Service("vive", [sys.executable, "-c", "import time; time.sleep(60)"])]
    monkeypatch.setattr(supervisor, "services", lambda only=None: sv)
    old = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    signal.signal(signal.SIGALRM, lambda *_: signal.raise_signal(signal.SIGTERM))
    signal.alarm(5)
    try:
        supervisor.run()
    finally:
        signal.alarm(0)
        for s, h in old.items():
            signal.signal(s, h)
    assert sv[0].starts >= 2 and sv[0].wait >= 2 and sv[1].starts == 1 and sv[1].p.poll() is not None
    x = {s["name"]: s["falls"] for s in json.loads((tmp_path / "state/services.json").read_text())["services"]}
    assert x[sv[0].name] == sv[0].falls >= 1 and x[sv[1].name] == 0
    assert not (tmp_path / "state/s.pid").exists() and "codice 3" in capsys.readouterr().out


def test_only_a_person_switches_the_desk_off(tmp_path, monkeypatch):
    """Dal segno lasciato da «down» il collegamento al telefono capisce che non è un guasto. Alla riaccensione il segno sparisce."""
    for k, v in {"VAR": tmp_path, "LOGS": tmp_path / "logs", "PID": tmp_path / "state/s.pid", "STATE": tmp_path / "state/services.json"}.items():
        monkeypatch.setattr(supervisor, k, v)
    monkeypatch.setattr(supervisor, "services", lambda only=None: [])
    assert not supervisor.down() and not (tmp_path / "state/off").exists()             # non era acceso: non c'è niente da segnare
    p = switched_on()
    (tmp_path / "state").mkdir(exist_ok=True)
    (tmp_path / "state/s.pid").write_text(str(p.pid))
    threading.Timer(0.5, p.wait).start()
    assert supervisor.down() and (tmp_path / "state/off").exists()
    old = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT, signal.SIGALRM)}
    signal.signal(signal.SIGALRM, lambda *_: signal.raise_signal(signal.SIGTERM))
    signal.setitimer(signal.ITIMER_REAL, 0.5)
    try:
        assert supervisor.run() == 0 and not (tmp_path / "state/off").exists()
    finally:
        for s, h in old.items():
            signal.signal(s, h)


def test_a_number_left_by_a_blackout_is_not_a_desk(tmp_path, monkeypatch):
    """Dopo un riavvio improvviso il numero nel file può essere già di un altro programma. Il desk deve partire lo stesso, e quel programma non va toccato."""
    for k, v in {"VAR": tmp_path, "LOGS": tmp_path / "logs", "PID": tmp_path / "state/s.pid", "STATE": tmp_path / "state/services.json"}.items():
        monkeypatch.setattr(supervisor, k, v)
    monkeypatch.setattr(supervisor, "services", lambda only=None: [])
    (tmp_path / "state").mkdir()
    old = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT, signal.SIGALRM)}
    signal.signal(signal.SIGALRM, lambda *_: signal.raise_signal(signal.SIGTERM))
    with subprocess.Popen(SLEEP) as p, switched_on() as desk:
        try:
            (tmp_path / "state/s.pid").write_text(str(p.pid))
            assert not supervisor.down() and p.poll() is None and not (tmp_path / "state/off").exists()
            signal.setitimer(signal.ITIMER_REAL, 0.5)
            assert supervisor.run() == 0
            (tmp_path / "state/s.pid").write_text(str(desk.pid))
            with pytest.raises(SystemExit, match="già in funzione"):
                supervisor.run()
        finally:
            p.kill()
            desk.kill()
            for s, h in old.items():
                signal.signal(s, h)


def test_broker_nodes_wait_for_their_keys(tmp_path, monkeypatch):
    for k, v in {"VAR": tmp_path, "LOGS": tmp_path / "logs", "PID": tmp_path / "state/s.pid", "STATE": tmp_path / "state/services.json", "ENV": tmp_path / ".env"}.items():
        monkeypatch.setattr(supervisor, k, v)
    monkeypatch.setattr("desk.core.env.ENV", tmp_path / ".env")
    sv = [supervisor.Service("broker", [sys.executable, "-c", "import time; time.sleep(60)"], needs=("CHIAVE",))]
    monkeypatch.setattr(supervisor, "services", lambda only=None: sv)
    old, seen = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT, signal.SIGALRM)}, []

    def step(*_):
        seen.append((sv[0].starts, json.loads((tmp_path / "state/services.json").read_text())["services"][0]["missing"]))
        if len(seen) == 1:
            (tmp_path / ".env").write_text("CHIAVE=abc\n")
        else:
            signal.raise_signal(signal.SIGTERM)
    signal.signal(signal.SIGALRM, step)
    signal.setitimer(signal.ITIMER_REAL, 2.2, 2.2)
    try:
        supervisor.run()
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        for s, h in old.items():
            signal.signal(s, h)
    assert seen[0] == (0, ["CHIAVE"]) and seen[1] == (1, [])       # parte da solo appena la chiave compare


def test_refused_keys_are_not_a_broken_desk(tmp_path, monkeypatch):
    """Il conto di prova può scadere: il nodo aspetta chiavi nuove, e un aggiornamento del server non deve crederlo un guasto."""
    for k, v in {"VAR": tmp_path, "LOGS": tmp_path / "logs", "PID": tmp_path / "state/s.pid", "STATE": tmp_path / "state/services.json", "ENV": tmp_path / ".env"}.items():
        monkeypatch.setattr(supervisor, k, v)
    monkeypatch.setattr("desk.core.env.ENV", tmp_path / ".env")
    (tmp_path / ".env").write_text("CHIAVE=abc\n")
    monkeypatch.setattr(supervisor, "services", lambda only=None: [supervisor.Service("broker", [sys.executable, "-c", "raise SystemExit(3)"], needs=("CHIAVE",))])
    old, seen = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT, signal.SIGALRM)}, []

    def step(*_):
        seen.append(json.loads((tmp_path / "state/services.json").read_text())["services"][0])
        if len(seen) == 1:
            (tmp_path / ".env").write_text("CHIAVE=nuova\n")
        else:
            signal.raise_signal(signal.SIGTERM)
    signal.signal(signal.SIGALRM, step)
    signal.setitimer(signal.ITIMER_REAL, 2.5, 2.5)
    try:
        supervisor.run()
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        for s, h in old.items():
            signal.signal(s, h)
    assert seen[0]["pid"] is None and seen[0]["starts"] == 1 and seen[0]["missing"] == ["CHIAVE"]
    assert seen[1]["starts"] == 2 and seen[1]["missing"] == ["CHIAVE"]                                   # con chiavi nuove riprova, poi aspetta ancora


# ---------------------------------------------------------------------- dashboard
def test_dashboard_can_only_stop_and_only_from_itself(tmp_path, monkeypatch):
    for k, v in {"VAR": tmp_path, "STATE": tmp_path / "state", "HIST": tmp_path / "state/h.jsonl"}.items():
        monkeypatch.setattr(server, k, v)
    monkeypatch.setattr(alerts, "LOG", tmp_path / "a.log")
    (tmp_path / "state").mkdir()
    (tmp_path / "journal").mkdir()

    async def go():
        srv = TestServer(server.app(0), host="127.0.0.1")
        await srv.start_server()
        good = {"Host": "localhost:0"}
        async with TestClient(srv) as c:
            r = await c.get("/", headers=good)
            assert r.status == 200 and "Trading desk" in await r.text()
            assert (await c.get("/", headers={"Host": "cattivo.example"})).status == 403
            csp = r.headers["Content-Security-Policy"]
            assert "script-src 'sha256-" in csp and "unsafe-inline" not in csp.split("script-src")[1] and "frame-ancestors 'none'" in csp
            r = await c.get("/api/state", headers=good)                              # senza nodi non si rompe
            assert r.status == 200 and (await r.json())["asked"] is None and r.headers["X-Content-Type-Options"] == "nosniff"
            assert [(await c.get(f"/api/history?h={h}", headers=good)).status for h in ("24", "1e9", "abc")] == [200, 200, 400]
            assert (await c.post("/api/kill", headers=good)).status == 403 and not (tmp_path / "KILL").exists()
            assert (await c.post("/api/kill", headers=good | {"X-Desk": "kill"})).status == 200 and (tmp_path / "KILL").exists()
            assert time.time() - (await (await c.get("/api/state", headers=good)).json())["asked"] < 60      # chiesto, ma nessun nodo l'ha visto: la pagina lo deve dire
            assert (await c.post("/api/rearm", headers=good | {"X-Desk": "kill"})).status in (404, 405)
    asyncio.run(go())


class Quiet:
    """Avvisi finti: tengono da parte quello che sarebbe partito e restituiscono i messaggi di `inbox`."""
    channels, chat = ["telegram"], "7"

    def __init__(self):
        self.sent, self.inbox = [], []

    def send(self, text, level="INFO", **k):
        self.sent.append((level, text))

    def updates(self, off):
        return [u for u in self.inbox if u["update_id"] >= off]


@pytest.fixture
def mon(tmp_path, monkeypatch):
    """Il cuore della dashboard su una cartella vuota, con le attese accorciate a un centesimo di secondo."""
    for k, v in {"VAR": tmp_path, "STATE": tmp_path / "state", "HIST": tmp_path / "state/h.jsonl", "Alerts": Quiet}.items():
        monkeypatch.setattr(server, k, v)
    (tmp_path / "state").mkdir()
    (tmp_path / "journal").mkdir()
    real = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda d, *a: real(min(d, 0.01), *a))
    return server.Monitor()


async def until(ok, tries=300):
    for _ in range(tries):
        if ok():
            return True
        await asyncio.sleep(0.01)
    return False


def test_a_background_task_that_stumbles_starts_again(mon):
    """Altrimenti gli avvisi, o il comando /kill da Telegram, resterebbero fermi fino al riavvio senza che nessuno lo sappia."""
    runs = []

    async def stumbles():
        runs.append(1)
        if len(runs) < 3:
            raise OSError("https://api.telegram.org/bot123:SEGRETO")
        await asyncio.Event().wait()

    async def go():
        t = asyncio.create_task(mon.keep("prova", stumbles))
        assert await until(lambda: len(runs) == 3) and not t.done()
        t.cancel()
    asyncio.run(go())
    level, text = mon.al.sent[0]
    assert level == "ERRORE" and "«prova»: OSError in test_ops.py" in text and "SEGRETO" not in str(mon.al.sent)


def test_a_broken_journal_line_does_not_silence_the_alerts(mon, tmp_path):
    f = tmp_path / "journal/hl-1.jsonl"
    f.write_text('{"kind":"KILL","reason":"vecchio"}\n')

    async def go():
        t = asyncio.create_task(mon.tail())
        await asyncio.sleep(0.01)
        with f.open("a") as h:
            h.write('{"kind":"KILL","reas\n{"kind":"KILL"}\n{"kind":"KILL","reason":"perdita di giornata"}\n')      # troncata, senza motivo, buona
        assert await until(lambda: mon.al.sent or t.done()) and not t.done()
        t.cancel()
    asyncio.run(go())
    assert mon.al.sent == [("KILL", "hl: perdita di giornata")]


def test_telegram_obeys_only_its_owner_and_never_twice(mon, tmp_path):
    msg = lambda i, chat, text: {"update_id": i, "message": {"chat": {"id": chat}, "text": text}}
    mon.al.inbox = [msg(1, 666, "/kill")]

    async def go():
        t = asyncio.create_task(mon.telegram())
        assert await until(lambda: mon.off == 2)
        assert not (tmp_path / "KILL").exists() and mon.al.sent == []                         # un'altra chat: né blocco né risposta
        mon.al.inbox.append(msg(2, 7, "/kill@desk_bot"))
        assert await until(lambda: (tmp_path / "KILL").exists() and mon.al.sent)
        t.cancel()
        (tmp_path / "KILL").unlink()
        t = asyncio.create_task(mon.telegram())                                               # riparte dopo un errore: il comando già eseguito non si ripete
        await asyncio.sleep(0.01)
        await asyncio.sleep(0.01)
        assert not (tmp_path / "KILL").exists()
        (tmp_path / "KILL").mkdir()                                                           # scrivere non riesce: chi ha chiesto il blocco lo deve sapere
        mon.al.sent.clear()
        mon.al.inbox.append(msg(3, 7, "/stop"))
        assert await until(lambda: mon.al.sent)
        t.cancel()
    asyncio.run(go())
    assert mon.al.sent[0][0] == "ERRORE" and "NON" in mon.al.sent[0][1]


def test_a_failed_daily_report_does_not_take_the_kill_command_away(mon, tmp_path, monkeypatch):
    """Il rapporto delle 00:05 parte dallo stesso compito che ascolta Telegram: se fallisce, /kill deve restare."""
    real, later = time.time, [0]
    monkeypatch.setattr(time, "time", lambda: real() + later[0])
    monkeypatch.setattr(server, "daily", lambda *a: 1 / 0)

    async def go():
        t = asyncio.create_task(mon.keep("telegram", mon.telegram))
        await asyncio.sleep(0.01)
        later[0] = 86400
        assert await until(lambda: mon.al.sent)
        mon.al.inbox.append({"update_id": 1, "message": {"chat": {"id": 7}, "text": "/kill"}})
        assert await until((tmp_path / "KILL").exists)
        t.cancel()
    asyncio.run(go())
    assert "compito «telegram»: ZeroDivisionError" in mon.al.sent[0][1]


def test_alerts_leave_even_when_the_log_cannot_be_written(tmp_path, monkeypatch):
    """A disco pieno gli avvisi servono più che mai."""
    got = []
    monkeypatch.setattr(alerts, "LOG", tmp_path)                                              # una cartella: aprirla in scrittura fallisce
    monkeypatch.setattr(alerts, "load_env", lambda: None)
    monkeypatch.setattr(alerts.Alerts, "_deliver", lambda self, text, *_: got.append(text))
    alerts.Alerts().send("disco pieno", "KILL")
    for _ in range(100):
        if got:
            break
        time.sleep(0.01)
    assert got == ["[KILL] disco pieno"]


def test_node_restarts_even_if_the_exchange_refuses_the_fee_table(tmp_path):
    from desk.nt.universe import refresh_fees

    def refuse():
        raise RuntimeError("429")
    f = tmp_path / "fees.json"
    with pytest.raises(RuntimeError):
        refresh_fees(refuse, f)                                              # mai letta: non si inventano commissioni
    f.write_text("{}")
    assert refresh_fees(refuse, f) is False and refresh_fees(lambda: None, f) is True
    os.utime(f, (time.time() - 8 * 86400,) * 2)
    with pytest.raises(RuntimeError):
        refresh_fees(refuse, f)


def test_rearm_waits_for_midnight_after_a_daily_loss(tmp_path, monkeypatch, capsys):
    """Riarmare lo stesso giorno farebbe scattare di nuovo il blocco: il limite di giornata non si aggira."""
    monkeypatch.setattr(main, "ROOT", tmp_path)
    (tmp_path / "var/state").mkdir(parents=True)

    def put(name, day_pnl, wall):
        (tmp_path / f"var/state/status-{name}.json").write_text(json.dumps({"name": name, "wall": wall, "equity": 50_000.0 + day_pnl, "day_pnl": day_pnl}))
    now = 1_800_000_000 // 86400 * 86400 + 50_000.0
    put("a", -1_900.0, now)
    put("b", -1_900.0, now)
    assert not main.day_locked(now)                                # 3,8%
    put("b", -2_100.0, now)
    assert main.day_locked(now)                                    # un nodo oltre il 4% del suo capitale basta
    put("b", 500.0, now)
    assert not main.day_locked(now)
    put("a", -2_100.0, now)
    assert main.day_locked(now) and not main.day_locked(now + 86400)       # il giorno dopo si può


def test_dashboard_shows_the_node_closest_to_each_limit():
    from desk.monitor.server import limits
    a = st(equity=75_000.0, day_pnl=0.0, peak=75_000.0, exposure={"gross": 75_000.0, "heat": 1_500.0})
    b = st(equity=24_250.0, day_pnl=-750.0, peak=25_500.0, exposure={"gross": 2_425.0, "heat": 1_212.5})
    x = {k: v for k, v, _, _ in limits([a, b])}
    assert x["Perdita di giornata"] == 0.03 and x["Rischio agli stop"] == 0.05 and x["Leva lorda"] == 1.0      # sul totale sarebbero 0,75%, 2,7% e 0,78
    assert round(x["Calo dal massimo"], 4) == round(1_250 / 25_500, 4)
    assert [v for _, v, _, _ in limits([])] == [0.0] * 4


def test_daily_report_is_about_the_day_that_just_ended():
    from desk.monitor.server import daily
    m = 1_800_000_000 // 86400 * 86400                                      # una mezzanotte UTC
    ss = [{"name": "a", "stage": "PROBATION", "mult": 0.5}, {"name": "b", "stage": "INCUBATION", "mult": 0.25}]
    h = [[m - 50_000, 100_010.0, 100_000.0, {"a": 10.0, "b": 0.0}], [m - 20, 100_100.0, 100_000.0, {"a": 150.0, "b": -50.0}]]
    first = daily(h, m + 310, ss)
    assert "Giornata +$100,00 (+0,10%), da inizio +$100,00 (+0,10%)" in first and first.index("a: +$150,00, in prova, taglia 0,50x") < first.index("b: −$50,00")
    h += [[m + 5, 100_100.0, 100_000.0, {"a": 150.0, "b": -50.0}], [m + 86_390, 125_300.0, 125_000.0, {"a": 350.0, "b": -50.0, "c": 0.0}], [m + 86_405, 125_900.0, 125_000.0, {"a": 950.0, "b": -50.0, "c": 0.0}]]
    second = daily(h, m + 86_400 + 310, ss)                                  # un nodo in più porta capitale, non guadagno; quello che succede dopo mezzanotte è di oggi
    assert "Giornata +$200,00" in second and "da inizio +$300,00 (+0,24%)" in second and "b:" not in second and "c:" not in second
    assert daily(h, m + 3 * 86_400 + 310, ss) is None and daily([], m, ss) is None        # ieri era spento: niente da raccontare


def test_the_gain_of_each_day_outlives_the_short_history(mon, tmp_path):
    """La storia fitta copre dieci giorni: le chiusure restano in un file loro, e un riavvio non le perde."""
    m, row = 1_800_000_000 // 86400, lambda d, **p: [d * 86400 + 86_390.0, 100_000.0 + sum(p.values()), 100_000.0, p]
    hist, days = tmp_path / "state/h.jsonl", tmp_path / "state/days.json"
    write = lambda *rs: hist.write_text("".join(json.dumps(r) + "\n" for r in rs))

    write([m * 86400 + 5.0, 99_000.0, 100_000.0, {"a": -1000.0}], row(m, a=10.0), row(m + 1, a=25.0, b=-5.0))
    a = server.Monitor()
    assert a.gains() == [[m * 86400, 10.0, {"a": 10.0}], [(m + 1) * 86400, 10.0, {"a": 15.0, "b": -5.0}]]      # conta la chiusura, non quello che è successo in mezzo
    a.close(row(m + 1, a=26.0, b=-5.0))
    assert not days.exists() and a.gains()[-1][1] == 11.0                                 # il giorno in corso si aggiorna in memoria
    a.close(row(m + 2, a=26.0))
    assert days.exists() and a.gains()[-1] == [(m + 2) * 86400, 0.0, {"a": 0.0}]
    a.close(row(m + 5, a=30.0, b=-2.0))                                                   # per due giorni il desk è rimasto spento
    write(row(m + 5, a=30.0, b=-2.0))                                                     # più tardi: la storia fitta non ha più i primi giorni
    b = server.Monitor()
    assert [(d[0] // 86400 - m, d[1]) for d in b.gains()] == [(0, 10.0), (1, 11.0), (2, 0.0), (5, 7.0)]        # quello che è cambiato da spento va al giorno in cui è tornato
    days.write_text("rovinato")
    assert [d[0] // 86400 - m for d in server.Monitor().gains()] == [5]
    for d in range(6, 60):
        b.close(row(m + d, a=30.0 + d))
    assert len(b.gains()) == server.SHOW and b.gains()[-1][0] == (m + 59) * 86400 and b.gains()[-1][1] == 1.0


def test_the_first_day_seen_is_not_the_first_day_lived(mon, tmp_path):
    """Se della storia manca l'inizio, il primo giorno che si vede serve solo da punto di partenza: il suo totale non è il guadagno di quel giorno."""
    m = 1_800_000_000 // 86400 * 86400
    (tmp_path / "state/h.jsonl").write_text("".join(json.dumps([m + 15.0 * i, 0.0, 0.0, {"a": 500.0 + (i >= 5760)}]) + "\n" for i in range(60_001)))
    a = server.Monitor()
    assert [(d[0] - m) // 86400 for d in a.gains()] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10] and [d[1] for d in a.gains()] == [1.0] + [0.0] * 9
    a.close([m + 11 * 86400.0, 0.0, 0.0, {"a": 501.0}])
    (tmp_path / "state/h.jsonl").write_text("")
    assert len(server.Monitor().gains()) == 10                                            # vale anche dopo un riavvio


def test_health_is_about_what_should_be_running(tmp_path, monkeypatch, capsys):
    """Lo chiede il server dopo un aggiornamento. 0: tutto bene da un minuto; 10: sta partendo; 11: qualcosa è caduto, e bisogna tornare indietro subito; 1: spento."""
    f = tmp_path / "state/services.json"
    f.parent.mkdir()
    monkeypatch.setattr(supervisor, "STATE", f)
    monkeypatch.setattr(supervisor, "PID", tmp_path / "supervisor.pid")
    desk = switched_on()
    supervisor.PID.write_text(str(desk.pid))

    def ask(age=0.0, pid=desk.pid, falls=0, **up):
        f.write_text(json.dumps({"ts": time.time() - age, "pid": pid, "services": [
            {"name": k, "pid": v and 1, "up": v or 0, "starts": falls + 1, "falls": falls, "missing": ["CHIAVE"] if v == "manca" else []} for k, v in up.items()]}))
        return supervisor.health()
    assert ask(node=61, telefono=300, alpaca="manca") == (0, [])
    assert ask(node=20, telefono=20) == (10, ["node: acceso da 20 secondi", "telefono: acceso da 20 secondi"])
    assert ask(node=None, telefono=300, falls=1) == (10, ["node: caduto, sta ripartendo"])                # una caduta può essere un singhiozzo della rete
    assert ask(node=None, telefono=300, falls=3) == (11, ["node: caduto 3 volte di fila"])
    assert ask(node=5, telefono=300, falls=3)[0] == 11 and ask(node=61, falls=3)[0] == 0                 # chi è ripartito da un pezzo va bene
    assert ask(age=40, node=300) == (1, ["il supervisore non è in funzione"])
    assert ask(pid=desk.pid + 1, node=300)[0] == 1                     # scritto un attimo fa dal desk di prima: appena riavviato, quello nuovo non ha ancora detto niente

    # un nodo con posizioni aperte che tace: dopo un minuto il controllore blocca tutto, quindi lo si dice prima
    def status(age, n=1):
        (f.parent / "status-poly.json").write_text(json.dumps({"name": "polymarket", "wall": time.time() - age, "positions": [{}] * n}))
    status(50)
    assert ask(node=20, poly=20)[0] == 10 and ask(node=43, poly=43)[0] == 11 and "polymarket: tace" in ask(node=43, poly=43)[1][0]
    status(50, n=0)
    assert ask(node=43, poly=43)[0] == 10
    status(2)
    assert ask(node=43, poly=43)[0] == 10 and ask(node=61, poly=61) == (0, [])
    assert supervisor.LATE < watchdog.MUTE
    desk.kill()
    desk.wait()
    assert ask(node=300)[0] == 1
    f.unlink()
    assert supervisor.health()[0] == 1