"""Il servizio che porta il desk sul telefono: cosa manda, cosa ubbidisce, e che cosa succede quando qualcosa non va."""
import asyncio
import base64
import gzip
import json
import os
import re
import sys
import time
from collections import deque
from pathlib import Path

import pytest
import yaml
from aiohttp import web
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from desk.core.journal import Tail
from desk.monitor import alerts, markets, names, phone, push, server
from tests import cloud
from tests.cloud import Cloud
from tests.test_push import Browser

ROOT = Path(__file__).resolve().parents[1]
SECRET, PHONE = push.b64(bytes(range(32))), "i" * 43
needs_pg = pytest.mark.skipif(cloud.BIN is None, reason="serve PostgreSQL per provare il ponte (apt install postgresql)")


def unseal(key: bytes, name: str, s: str) -> bytes:
    b = base64.b64decode(s)
    return AESGCM(key).decrypt(b[:12], b[12:], name.encode())


# ---------------------------------------------------------------------- nomi
def table(js: str, name: str):
    """Una costante della dashboard, letta com'è scritta nella pagina."""
    t = re.search(rf"\b{name}=(\{{.*?\}}|\[.*?\]);", js, re.S)[1]
    return json.loads(re.sub(r"([{,])\s*(\w+):", r'\1"\2":', t))


def test_phone_and_dashboard_use_the_same_words():
    js = (ROOT / "desk/monitor/page.html").read_text()
    assert table(js, "ORDER") == list(names.STRATEGIES) and table(js, "NAMES") == names.STRATEGIES
    assert table(js, "KIND") == names.KINDS and table(js, "AGENTS") == names.AGENTS and table(js, "STAGE") == names.STAGES
    assert table(js, "FST") == names.FACTORY and table(js, "VERDICT") == names.VERDICTS


def test_everything_the_desk_is_set_to_trade_has_a_name_to_search():
    u = yaml.safe_load((ROOT / "config/universe.yaml").read_text())
    coins = {c for cs in u["hyperliquid"].values() for c in cs} | {c for p in u["cross_dex_pairs"] for c in p}
    assert [c for c in sorted(coins) if not markets.find(f"{c}-USD-PERP.HYPERLIQUID")] == []
    assert all(len(r) == 4 and r[0] and r[2] in ("crypto", "azione", "etf", "indice", "materia", "valuta") and r[3] for r in markets.MARKETS.values())


def test_instruments_and_money_read_like_words():
    assert [names.instrument(i) for i in ("xyz:NVDA-USD-PERP.HYPERLIQUID", "ETH-USD-PERP.HYPERLIQUID", "meta-capex-above-235b:YES.POLYMARKET", "SPY.ALPACA", "EUR_USD.OANDA")] == \
        ["Nvidia (NVDA)", "Ethereum (ETH)", "meta capex above 235b (sì)", "SPY", "EUR_USD"]
    # la stessa sigla su due mercati è due cose diverse, e un nome non verificato resta una sigla
    assert [names.instrument(f"{c}-USD-PERP.HYPERLIQUID") for c in ("STX", "xyz:STX", "kPEPE", "XRP", "xyz:GOLD", "INIT", "xyz:RAMP", "xyz:BTC")] == \
        ["Stacks (STX)", "Seagate (STX)", "Pepe (PEPE)", "XRP", "Oro", "INIT", "RAMP", "BTC"]
    assert names.usd(-4569.2) == "−$4.569" and names.usd(61.2, 2, True) == "+$61,20" and names.pct(-0.0123) == "−1,23%"
    assert [names.span(x) for x in (20, 60, 27 * 60, 3600, 3700, 7300)] == ["1 minuto", "1 minuto", "27 minuti", "1 ora", "1 ora e 2 minuti", "2 ore e 2 minuti"]


# ---------------------------------------------------------------------- preparazione dei dati
def test_a_shorter_chart_keeps_the_crash():
    """Mille punti piatti e un crollo di un solo istante: prenderne uno ogni quattro lo farebbe sparire."""
    rows = [[float(i), 100.0 - 7 * (i == 613), 1.0, {}] for i in range(1000)]
    t = phone.thin(rows)
    assert len(t) == 240 and min(r[1] for r in t) == 93.0 and t[0] is rows[0] and t[-1] is rows[-1] and [r[0] for r in t] == sorted(r[0] for r in t)
    c = phone.curve([[1000.0 + r[0], r[1], 1.0, {"momentum": r[1], "carry": 0.0}] for r in rows])
    assert c["t0"] == 1000 and len(c["t"]) == len(c["e"]) == len(c["s"]["momentum"]) == 240 and "carry" not in c["s"]
    assert phone.curve([]) is None and phone.curve(rows[:1]) is None


def test_quotes_do_not_push_out_what_matters(tmp_path):
    ev = [{"ts": 1.0, "kind": "KILL", "reason": "perdita"}, {"ts": 2.0, "kind": "fill", "strategy": "momentum", "reason": "x", "side": 1, "qty": 1, "px": 2}]
    ev += [{"ts": 3.0 + i, "kind": "order", "order": "maker", "strategy": "xmm", "reason": "quota"} for i in range(5000)]
    (tmp_path / "desk-20261222.jsonl").write_text("\n".join(map(json.dumps, ev)) + '\n{"ts": 9999, "kind": "tron')
    log = phone.Log(Tail(tmp_path, back=10**7))
    d = log.doc()
    assert [e["kind"] for e in d[-2:]] == ["fill", "KILL"] and len(d) == 2 + phone.SHARE["routine"] and d[0]["node"] == "desk" and not log.fresh
    with (tmp_path / "desk-20261222.jsonl").open("a") as f:
        f.write('cata"}\n' + json.dumps(ev[1] | {"ts": 10_000.0}) + "\n")
    log.read()
    assert [e["ts"] for e in log.fresh] == [10_000.0]                                  # la riga a metà si salta, quella dopo no


def test_a_strategy_that_stays_out_does_not_fill_the_signals():
    """Chi aspetta un crollo ricalcola ogni pochi minuti e resta fermo: in un giorno sono centinaia di righe uguali, e coprirebbero i segnali veri."""
    signal = lambda n: {"kind": "signal", "strategy": "momentum", "reason": f"nuovi pesi, momentum: {n} posizioni", "weights": {f"C{i}": 0.1 for i in range(n)}}
    assert [phone.group(signal(n)) for n in (0, 1, 12)] == ["routine", "segnali", "segnali"]
    assert phone.group({"kind": "stale_signal", "strategy": "momentum", "reason": "vecchio di 9 ore"}) == "segnali"


def test_forty_fills_are_one_notification():
    t = phone.Trades()
    for k in range(40):
        t.add({"kind": "fill", "strategy": "momentum", "instrument": f"C{k % 7}-USD-PERP.HYPERLIQUID", "side": 1 if k % 7 else -1, "qty": 2.0, "px": 10.0 + k % 7}, 100.0 + k / 10)
    t.add({"kind": "episode", "strategy": "momentum", "instrument": "C0-USD-PERP.HYPERLIQUID", "net": 7.081}, 104.0)
    t.add({"kind": "fill", "strategy": "xmm", "instrument": "x:NVDA-USD-PERP.HYPERLIQUID", "side": 1, "qty": 1, "px": 1}, 104.0)
    assert t.ready(110.0) == []                                                        # potrebbero arrivarne altri
    (title, text), = t.ready(130.0)
    assert title == "Segue la tendenza: 40 operazioni" and text.startswith("Comprati: C4 $168, C6 $160, ") and "e altri 1" in text and "Venduti: C0 $120" in text and text.endswith("Chiuse: C0 +$7,08")
    assert t.ready(999.0) == []
    for k in range(10):                                                                # un flusso continuo non rimanda all'infinito
        t.add({"kind": "fill", "strategy": "sciame", "instrument": "BTC-USD-PERP.HYPERLIQUID", "side": -1, "qty": 1, "px": 50.0}, 200.0 + 10 * k)
    assert t.ready(291.0) == [("Squadra di agenti: 10 operazioni", "Venduti: Bitcoin (BTC) $500")]


def test_notices_keep_their_lines_together(tmp_path, monkeypatch):
    monkeypatch.setattr(alerts, "LOG", tmp_path / "a.log")
    assert phone.notices() == [] and alerts.unread(0) == 0
    (tmp_path / "a.log").write_text("coda di una riga vecchia\n2026-12-22 00:05:01Z [INFO] Rapporto del 21/12\nGiornata +$1\n• Momentum\n2026-12-22 03:00:00Z [KILL] KILL-SWITCH: prova\n2026-12-22 03:00:09Z [INFO] tutto chiuso\n")
    n = phone.notices()
    assert [x[1] for x in n] == ["INFO", "KILL", "INFO"] and n[2][2] == "Rapporto del 21/12\nGiornata +$1\n• Momentum" and n[1][0] == 1797908400
    assert alerts.unread(0) == 1 and alerts.unread(1797908401) == 0                    # sull'icona contano solo gli avvisi importanti non ancora visti


# ---------------------------------------------------------------------- avvisi
def test_each_phone_gets_what_it_asked_for(tmp_path, monkeypatch):
    a, b, off = Browser(), Browser("https://fcm.googleapis.com/x"), Browser()
    ps = [{"id": "a", "sub": a.sub, "prefs": {"operazioni": False}, "seen": 0}, {"id": "b", "sub": b.sub, "prefs": {}, "seen": 0}, {"id": "c", "sub": None, "prefs": {}, "seen": 0}, {"id": "d", "sub": off.sub, "prefs": {}, "seen": 0}]
    (tmp_path / "p.json").write_text(json.dumps(ps[:3]))
    for k, v in {"PHONES": tmp_path / "p.json", "LOG": tmp_path / "a.log", "load_env": lambda: None}.items():
        monkeypatch.setattr(alerts, k, v)
    for k in ("TELEGRAM_BOT_TOKEN", "DISCORD_WEBHOOK_URL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("DESK_CLOUD_SECRET", SECRET)
    out, answer = [], {"a": 201, "b": 201}
    monkeypatch.setattr(push, "deliver", lambda r: out.append(r) or answer["a" if "apple" in r["url"] else "b"])
    al = alerts.Alerts()
    assert al.channels == ["telefono"]

    def go(*x, **k):
        out.clear()
        al._deliver(*x, **k)
        return ["a" if "apple" in r["url"] else "b" for r in out]
    assert go("", "operazioni", "T", "comprati", "INFO") == ["b"] and b.open(out[0]["body"])["notification"]["body"] == "Comprati"
    assert go("", "emergenze", "T", "x", "KILL") == ["a", "b"] and a.open(out[0]["body"])["app_badge"] == "1"
    assert go("", "servizio", "T", "x", "INFO") == []                                  # gli avvii non suonano
    answer["b"] = 410                                                                  # ha tolto l'app: non si insiste
    assert go("", "emergenze", "T", "x", "KILL") == ["a", "b"] and go("", "emergenze", "T", "x", "KILL") == ["a"]
    answer["b"], ps[1]["sub"] = 201, Browser("https://fcm.googleapis.com/nuovo").sub    # l'indirizzo era scaduto e il telefono ne ha fatto un altro: si ricomincia, senza riavviare niente
    (tmp_path / "p.json").write_text(json.dumps(ps[:3]))
    assert go("", "emergenze", "T", "x", "KILL") == ["a", "b"]
    (tmp_path / "p.json").write_text(json.dumps(ps[:1]))
    answer["a"], naps = 500, []
    monkeypatch.setattr(alerts.time, "sleep", naps.append)
    assert go("", "emergenze", "T", "x", "KILL") == ["a", "a", "a"] and naps == [1, 2, 4] and "consegna fallita: OSError" in (tmp_path / "a.log").read_text()

    sent = []
    monkeypatch.setattr(al, "_deliver", lambda *x: sent.append(x))
    al.send("momentum: perdita del giorno", "ATTENZIONE", topic="strategie", title="Momentum: ferma", short="perdita del giorno")
    al.send("nodo bloccato", "ATTENZIONE")
    al.send("avviato")
    al.send("Comprati: BTC", topic="operazioni", title="Momentum: 1 operazione", wide=False)
    for _ in range(50):
        time.sleep(0.01) if len(sent) < 4 else None
    assert sorted(sent) == sorted([("[ATTENZIONE] momentum: perdita del giorno", "strategie", "Momentum: ferma", "perdita del giorno", "ATTENZIONE"), ("[ATTENZIONE] nodo bloccato", "emergenze", "Attenzione", "nodo bloccato", "ATTENZIONE"),
                                   ("[INFO] avviato", "servizio", "Trading desk", "avviato", "INFO"), ("", "operazioni", "Momentum: 1 operazione", "Comprati: BTC", "INFO")])
    assert "Momentum: 1 operazione. Comprati: BTC" in (tmp_path / "a.log").read_text()


# ---------------------------------------------------------------------- il giro completo
def status(now, **k):
    return {"name": "hyperliquid", "mode": "paper", "wall": now, "started": now, "equity": 74_996.16, "capital": 75_000.0, "day_pnl": -3.84, "peak": 75_357.7, "kill": None,
            "exposure": {"gross": 42_581.0, "heat": 1_308.0}, "strategies": [], "positions": [{"strategy": "momentum", "instrument": "BTC-USD-PERP.HYPERLIQUID", "notional": 1_000.0, "unreal": 5.0}],
            "orders": 5, "counts": {"orders": 9, "fills": 4, "rejects": 0}, "errors": 0, "latency_ms": 340, "feed": 0.1, "denials": {}, "journal": []} | k


@pytest.fixture(scope="module")
def pg():
    c = Cloud()
    yield c
    c.close()


class Desk:
    """Dashboard di prova, ponte di prova e servizio vero, tutto in una cartella temporanea."""

    def __init__(self, pg, d, mp):
        self.c, self.d, self.out = pg, d, []
        for x in ("state", "journal"):
            (d / x).mkdir()
        (d / "state/status-hl.json").write_text(json.dumps(status(time.time())))
        for k, v in {"VAR": d, "STATE": d / "state", "HIST": d / "state/h.jsonl"}.items():
            mp.setattr(server, k, v)
        for k, v in {"PHONES": d / "state/phones.json", "LOG": d / "alerts.log", "load_env": lambda: None}.items():
            mp.setattr(alerts, k, v)
        for k in ("TELEGRAM_BOT_TOKEN", "DISCORD_WEBHOOK_URL"):
            mp.delenv(k, raising=False)
        mp.setenv("DESK_CLOUD_SECRET", SECRET)
        mp.setattr(push, "deliver", lambda r: self.out.append(r) or 201)
        pg.sql("delete from trading_desk.desk; delete from trading_desk.doc; delete from trading_desk.code; delete from trading_desk.command; delete from trading_desk.phone")

    async def __aenter__(self):
        self.runs = []
        for port, a in ((0, self.c.web()), (18_787, server.app(18_787))):
            r = web.AppRunner(a)
            await r.setup()
            await web.TCPSite(r, "127.0.0.1", port).start()
            self.runs.append(r)
        self.url = "http://127.0.0.1:%d" % self.runs[0].addresses[0][1]
        env = self.d / ".env"
        env.write_text("TELEGRAM_CHAT_ID=1\nDESK_CLOUD_KEY=vecchia\n")
        self.c.sql(phone.prepare(self.url, "sb_publishable_prova", env))
        t = dict(x.split("=", 1) for x in env.read_text().splitlines())
        assert t["TELEGRAM_CHAT_ID"] == "1" and t["DESK_CLOUD_KEY"] == "sb_publishable_prova" and env.stat().st_mode & 0o777 == 0o600
        assert phone.prepare(self.url, "sb_publishable_prova", env) == phone.prepare(self.url, "sb_publishable_prova", env)      # rifarlo non scollega nessuno
        self.b = phone.Bridge(self.url, t["DESK_CLOUD_KEY"], t["DESK_CLOUD_SECRET"])
        self.al = alerts.Alerts()
        return self

    async def __aexit__(self, *_):
        for r in self.runs:
            await r.cleanup()

    async def pair(self, name="iPhone", token=PHONE):
        """Quello che fa l'app quando si apre il link."""
        link = await phone.invite(self.b)
        where, key, code = link.partition("?c=")[2].split(".")
        assert where == "~" + push.b64(self.url.encode()) and key == "sb_publishable_prova"
        r = self.c.rpc("pair", token, {"code": push.b64(push.derive(code, "codice")), "name": name})
        self.data = unseal(push.derive(code, "busta"), "chiave", r["box"])
        everything = self.c.sql("select coalesce(json_agg(x), '[]') from trading_desk.phone x") + json.dumps(r)
        assert code not in everything and push.b64(self.data) not in everything       # chi gestisce il ponte non può leggere niente
        return r["view"]["me"]["id"]

    def docs(self, have=None):
        d = self.c.rpc("view", PHONE, {"have": have or {}})["docs"]
        return {k: json.loads(gzip.decompress(unseal(self.data, k, v[1]))) for k, v in d.items()}, {k: v[0] for k, v in d.items()}


@pytest.fixture
def desk(pg, tmp_path, monkeypatch):
    return Desk(pg, tmp_path, monkeypatch)


@needs_pg
def test_the_phone_sees_the_same_numbers_as_the_dashboard(desk):
    async def go():
        async with desk as k:
            p = phone.Phone(k.b, k.al, k.d, 18_787)
            await k.pair()
            assert await p.cycle() == phone.FAST and p.phones[0]["name"] == "iPhone"    # qualcuno sta guardando: si va più spesso
            d, have = k.docs()
            assert set(d) == {"ora", "avvisi", "registro", "grafico", "ricerca", "nomi"} and d["nomi"]["strategies"] == names.STRATEGIES and d["nomi"]["markets"]["BTC"] == ["Bitcoin", "BTC", "crypto", "bitcoin"]
            assert d["ora"]["equity"] == 74_996.16 and d["ora"]["positions"][0]["notional"] == 1000 and "journal" not in d["ora"]
            assert set(d["grafico"]) == {str(h) for h in phone.RANGES} | {"giorni"}
            (k.d / "state/status-hl.json").write_text(json.dumps(status(time.time(), equity=80_000.0)))
            p.sent["ora"] = (0.0, p.sent["ora"][1])
            await p.cycle()
            d, _ = k.docs(have)
            assert d["ora"]["equity"] == 80_000 and "ricerca" not in d                  # quello che non cambia non si rimanda
            assert (k.d / "state/phones.json").stat().st_mode & 0o777 == 0o600
    asyncio.run(go())


@needs_pg
def test_stop_from_the_phone(desk):
    async def go():
        async with desk as k:
            p = phone.Phone(k.b, k.al, k.d, 18_787)
            await k.pair("iPhone di prova")
            k.c.rpc("stop", PHONE)
            assert await p.cycle() == 0.0                                              # la conferma parte subito
            assert (k.d / "KILL").read_text() == "dal telefono (iPhone di prova)"
            (k.d / "KILL").unlink()                                                    # come fa il riarmo
            await p.cycle()
            assert k.c.rpc("view", PHONE)["stop"]["taken"]
            await p.cycle()
            assert not (k.d / "KILL").exists()                                         # un comando si esegue una volta sola
    asyncio.run(go())


@needs_pg
def test_a_stop_that_cannot_be_written_is_not_confirmed(desk):
    async def go():
        async with desk as k:
            p = phone.Phone(k.b, k.al, k.d, 18_787)
            await k.pair()
            k.c.rpc("stop", PHONE)
            (k.d / "KILL").mkdir()
            for _ in range(2):
                await p.cycle()
            assert k.c.rpc("view", PHONE)["stop"]["taken"] is None and "NON sono riuscito" in (k.d / "alerts.log").read_text()
    asyncio.run(go())


@needs_pg
def test_a_broken_dashboard_does_not_block_the_stop(desk):
    async def go():
        async with desk as k:
            p = phone.Phone(k.b, k.al, k.d, 1)                                         # alla porta 1 non risponde nessuno
            await k.pair()
            k.c.rpc("stop", PHONE)
            await p.cycle()
            assert (k.d / "KILL").exists() and set(k.docs()[0]) == {"avvisi", "registro", "nomi"}
    asyncio.run(go())


@needs_pg
def test_notifications_and_the_last_will(desk):
    async def go():
        async with desk as k:
            p, me = phone.Phone(k.b, k.al, k.d, 18_787), Browser()
            await k.pair()
            k.c.rpc("device", PHONE, {"sub": me.sub, "prefs": {}})
            k.c.rpc("test", PHONE)
            await p.cycle()
            await p.cycle()                                                            # il primo giro scopre il telefono, il secondo gli prepara l'avviso di silenzio
            for _ in range(100):
                await asyncio.sleep(0.01)
                if k.out:
                    break
            assert [me.open(r["body"])["notification"]["title"] for r in k.out] == ["Funziona"]
            assert json.loads((k.d / "state/phones.json").read_text())[0]["sub"] == me.sub

            k.c.sql("update trading_desk.desk set beat = now() - interval '27 minutes'")
            assert k.c.sql("select trading_desk.watch()") == "1"
            w = json.loads(k.c.sql("select json_build_object('uri', uri, 'b', encode(content, 'hex'), 'h', headers) from extensions.sent order by id desc limit 1"))
            assert w["uri"] == me.sub["endpoint"] and me.open(bytes.fromhex(w["b"]))["notification"]["title"] == "Il desk non dà segni di vita" and w["h"]["Content-Encoding"] == "aes128gcm"
            k.out.clear()
            p.gap = 1600.0                                                             # la macchina dormiva
            await p.cycle()
            for _ in range(100):
                await asyncio.sleep(0.01)
                if k.out:
                    break
            n = me.open(k.out[0]["body"])["notification"]
            assert n["title"] == "Il desk è tornato in funzione" and "fermo 27 minuti" in n["body"]
            k.out.clear()
            await p.cycle()
            await asyncio.sleep(0.05)
            assert not k.out                                                           # il ritorno si dice una volta sola
    asyncio.run(go())


@needs_pg
def test_an_expired_address_is_dropped_and_can_be_renewed(desk, monkeypatch):
    """Il servizio di notifiche dice che l'indirizzo non esiste più: chiunque se ne accorga, il ponte lo deve sapere, perché è da lì che il telefono capisce di doverne fare uno nuovo."""
    async def go():
        async with desk as k:
            p, old, new = phone.Phone(k.b, k.al, k.d, 18_787), Browser(), Browser("https://web.push.apple.com/nuovo")
            on = lambda: k.c.rpc("view", PHONE)["me"]["on"]
            await k.pair()
            k.c.rpc("device", PHONE, {"sub": old.sub, "prefs": {}})
            await p.cycle()
            monkeypatch.setattr(push, "deliver", lambda r: k.out.append(r) or 410 if r["url"] == old.sub["endpoint"] else 201)
            other = alerts.Alerts()                                                    # un altro processo del desk
            other._deliver("", "emergenze", "T", "x", "KILL")
            assert on() and len(k.out) == 1
            await p.cycle()
            assert not on() and json.loads((k.d / "state/phones.json").read_text())[0]["sub"] is None
            k.c.rpc("device", PHONE, {"sub": new.sub})
            await p.cycle()
            await p.cycle()
            assert on() and json.loads((k.d / "state/phones.json").read_text())[0]["sub"] == new.sub      # quello nuovo non viene confuso con il vecchio
    asyncio.run(go())


@needs_pg
def test_an_invite_lets_in_every_copy_of_the_app(desk):
    """Sull'iPhone Safari e l'icona sulla schermata Home non si parlano: per il ponte sono due dispositivi, e con un invito solo devono entrare tutti e due."""
    async def go():
        async with desk as k:
            code = (await phone.invite(k.b)).rpartition(".")[2]
            pair = lambda who, n: k.c.rpc("pair", str(who) * 43, {"code": push.b64(push.derive(code, phone.ticket(n))), "name": "iPhone"})
            assert phone.ticket(0) == "codice" and phone.TICKETS == 5                   # il primo è quello che cercano anche le app non ancora aggiornate
            assert {unseal(push.derive(code, "busta"), "chiave", pair(n, n)["box"]) for n in range(phone.TICKETS)} == {k.b.data}
            with pytest.raises(cloud.Refused):
                pair(9, 0)                                                             # ogni biglietto vale una volta: chi arriva sesto resta fuori
            assert k.c.sql("select count(*) from trading_desk.code") == "0"
    asyncio.run(go())


@needs_pg
def test_a_new_device_is_announced(desk):
    async def go():
        async with desk as k:
            said = []
            k.al.send = lambda text, *a, **kw: said.append((kw.get("title"), text, kw.get("topic")))
            await k.pair()
            p = phone.Phone(k.b, k.al, k.d, 18_787)
            await p.cycle()
            assert said == []                                                          # al primo avvio non si sa chi c'era già
            await k.pair("Mac", "m" * 43)
            await p.cycle()
            assert said == [("Dispositivo nuovo", "Si è collegato al desk: Mac. Se non lo riconosci, scollegalo dalle Impostazioni dell'app.", "emergenze")]
            await k.pair("iPad", "p" * 43)
            await phone.Phone(k.b, k.al, k.d, 18_787).cycle()                          # entrato mentre il desk era spento: si dice al ritorno
            assert [x[1] for x in said[1:]] == ["Si è collegato al desk: iPad. Se non lo riconosci, scollegalo dalle Impostazioni dell'app."]
    asyncio.run(go())


@needs_pg
def test_missing_link_is_not_called_a_stop(desk):
    async def go():
        async with desk as k:
            p = phone.Phone(k.b, k.al, k.d, 18_787)
            await k.pair()
            await p.cycle()
            said = []
            k.al.send = lambda text, *a, **kw: said.append((kw.get("title"), text))
            p.born = time.time() - 86_400                                              # il servizio girava da ieri, senza pause: mancava la rete
            k.c.sql("update trading_desk.desk set beat = now() - interval '9 minutes', told = now()")
            await p.cycle()
            assert said == [("Il desk è di nuovo raggiungibile", "Per 9 minuti è mancato solo il collegamento: il desk ha continuato a lavorare.")]
    asyncio.run(go())


@needs_pg
def test_commands_from_the_terminal(desk, capsys, monkeypatch):
    async def go():
        async with desk as k:
            assert await phone._command(k.b, False, None, False) == 0 and "?c=" in capsys.readouterr().out
            assert await phone._command(k.b, False, None, True) == 1                   # nessuno ha acceso le notifiche: lo dice
            await k.pair("iPhone di casa")
            assert await phone._command(k.b, True, None, False) == 0 and "iPhone di casa" in capsys.readouterr().out
            assert await phone._command(k.b, False, "sconosciuto", False) == 1
            assert await phone._command(k.b, False, "iphone di casa", False) == 0 and await k.b.call("phones", {}) == []
    asyncio.run(go())
    monkeypatch.setattr(phone, "ENV", desk.d / "nuovo.env")
    monkeypatch.setattr("desk.core.env.ENV", desk.d / "nuovo.env")
    capsys.readouterr()
    assert phone.command(["https://x.supabase.co", "sb_secret_abc"], False, None, False) == 1 and not (desk.d / "nuovo.env").exists()      # la chiave segreta non deve mai finire qui
    assert phone.command(None, True, None, False) == 2
    assert phone.command(["https://x.supabase.co/", "sb_publishable_abc"], False, None, False) == 0
    out, env = capsys.readouterr().out, (desk.d / "nuovo.env").read_text()
    secret = re.search(r"DESK_CLOUD_SECRET=(\S+)", env)[1]
    assert "insert into trading_desk.desk" in out and secret not in out and phone.Bridge("https://x.supabase.co", "k", secret).token not in out


# il servizio com'è lanciato davvero, ma con cartelle e chiavi di prova
REAL = """import asyncio, functools, sys
from pathlib import Path
from desk.core import env
d = Path(sys.argv[1]); env.ENV = d / ".env"
from desk.monitor import alerts, phone
alerts.PHONES, alerts.LOG, phone.Phone = d / "state/phones.json", d / "alerts.log", functools.partial(phone.Phone, var=d)
sys.exit(asyncio.run(phone.run()))"""


@needs_pg
def test_switched_off_on_purpose_is_not_a_silence(desk):
    async def start():
        return await asyncio.create_subprocess_exec(sys.executable, "-c", REAL, str(desk.d), cwd=ROOT, env=os.environ | {"DESK_PORT": "18787"}, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)

    async def go():
        async with desk as k:
            p = await start()
            for _ in range(150):
                await asyncio.sleep(0.1)
                if k.c.sql("select count(*) from trading_desk.doc") == str(len(phone.PLAN)):
                    break
            assert k.c.sql("select bye from trading_desk.desk") == "f" and p.returncode is None
            p.terminate()                                    # si spegne la macchina, o si riavvia dopo un aggiornamento: se poi non torna, il telefono lo deve sapere
            out, _ = await asyncio.wait_for(p.communicate(), 10)
            assert (p.returncode, out.decode()) == (0, "") and k.c.sql("select bye from trading_desk.desk") == "f"
            p = await start()
            await asyncio.sleep(1.5)
            (k.d / "state/off").touch()                      # python -m desk down: lo ha voluto una persona
            p.terminate()
            out, _ = await asyncio.wait_for(p.communicate(), 10)
            assert (p.returncode, out.decode()) == (0, "") and k.c.sql("select bye from trading_desk.desk") == "t"
            env = k.d / ".env"
            env.write_text(re.sub(r"(?m)^DESK_CLOUD_SECRET=.*", "DESK_CLOUD_SECRET=" + push.b64(bytes(32)), env.read_text()))
            p = await start()                                # un segreto che il ponte non conosce: si ferma e lo dice, senza insistere e senza mostrarlo
            out, _ = await asyncio.wait_for(p.communicate(), 10)
            assert p.returncode == 3 and "401" in out.decode() and push.b64(bytes(32)) not in out.decode()
    asyncio.run(go())


def test_the_service_waits_for_its_keys(monkeypatch, tmp_path):
    monkeypatch.setattr("desk.core.env.ENV", tmp_path / ".env")
    from desk.ops.supervisor import services
    s = next(x for x in services() if x.name == "telefono")
    assert s.missing() == list(phone.NEEDS) == ["DESK_CLOUD_URL", "DESK_CLOUD_KEY", "DESK_CLOUD_SECRET"] and phone.bridge() is None
    assert deque(map(len, s.cmd))[-1] == len("desk.monitor.phone")


def test_every_limit_and_service_has_its_words():
    from desk.ops.supervisor import services
    assert {x[0] for x in server.limits([])} == set(names.LIMITS) and {s.name for s in services()} == set(names.SERVICES)
    assert "Al 4%" in names.LIMITS["Perdita di giornata"] and "6 volte" in names.LIMITS["Leva lorda"]
    src = (ROOT / "desk/core/risk.py").read_text()
    codes = set(re.findall(r'_deny\(it, "([A-Z_]+)"', src)) | set(re.findall(r'^            "([A-Z_]+)": ', src, re.M))
    assert len(codes) > 15 and codes == set(names.CODES)          # un codice nuovo nel controllo del rischio ha bisogno del suo nome
