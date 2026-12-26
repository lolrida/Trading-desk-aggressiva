"""Il desk si sposta su un'altra macchina: cosa viaggia, chi lo può leggere, chi comanda in ogni momento, e cosa succede quando qualcosa va storto."""
import asyncio
import hashlib
import json
import os
import re
import signal
import sqlite3
import sys
import time

import pytest
from aiohttp import web

from desk import __main__ as main
from desk.monitor import alerts, phone, push
from desk.ops import move, place, supervisor
from desk.research import factory
from tests import cloud
from tests.cloud import Cloud
from tests.test_ops import switched_on

needs_pg = pytest.mark.skipif(cloud.BIN is None, reason="serve PostgreSQL per provare il ponte (apt install postgresql)")


@pytest.fixture(scope="module")
def pg():
    c = Cloud()
    yield c
    c.close()


def put(root, path, data=b"x", mode=0o644, t=1_790_000_000.5):
    f = root / path
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(data)
    f.chmod(mode)
    os.utime(f, (t, t))


def seen(root):
    """Tutto ciò che una macchina ha di suo e che deve viaggiare: percorso, permessi, data, contenuto. Le basi dati si confrontano da aperte."""
    return {p: ((root / p).stat().st_mode & 0o777, (root / p).stat().st_mtime, (root / p).read_bytes() if not p.endswith(".db") else rows(root / p)) for p in move.files(root)}


def rows(f):
    with sqlite3.connect(f) as c:
        return c.execute("select * from trials order by k").fetchall()


class World:
    """Due macchine in due cartelle, e in mezzo un ponte vero."""

    def __init__(self, pg, d):
        self.c, self.old, self.new, self.calls = pg, d / "vecchia", d / "nuova", []
        for x in (self.old, self.new):
            (x / "var/state").mkdir(parents=True)
        pg.sql("delete from trading_desk.desk; delete from trading_desk.move; delete from trading_desk.part; delete from trading_desk.doc; delete from trading_desk.phone")

    async def __aenter__(self):
        a = self.c.web()

        @web.middleware
        async def count(req, handler):
            if req.method == "POST":
                q = await req.json()
                self.calls.append((q["op"], len((q.get("body") or {}).get("parts") or (q.get("body") or {}).get("ids") or [])))
            return await handler(req)
        a.middlewares.append(count)
        self.run = web.AppRunner(a)
        await self.run.setup()
        await web.TCPSite(self.run, "127.0.0.1", 0).start()
        self.url = "http://127.0.0.1:%d" % self.run.addresses[0][1]
        self.c.sql(phone.prepare(self.url, "sb_publishable_prova", self.old / ".env"))
        self.b = phone.bridge(self.old / ".env")
        self.fill()
        self.m = await move.prepare(self.b, self.old)
        return self

    async def __aexit__(self, *_):
        await self.run.cleanup()

    def fill(self):
        r = self.old
        put(r, "var/state/desk-hl.json", b'{"cash": 74930.48, "pos": ["BTC", "ETH"]}')
        put(r, "var/state/phones.json", b'[{"id": "a"}]', 0o600)
        put(r, "var/journal/hl-20261222.jsonl", os.urandom(1 << 19) + b"riga\n" * 420_000)           # due megabyte e mezzo: tre pezzi
        put(r, "var/signals/momentum.json", '{"città": "è"}'.encode())
        put(r, "var/swarm/vuoto.json", b"")
        put(r, "var/alerts.log", b"2026-12-22 00:05:01Z [INFO] Rapporto\n")
        put(r, "data/hl/mom_cache/k PEPE.json", b"[1]")
        put(r, "config/fabbrica.json", b"nel repository")
        for p in ("var/tape/catalog/1/a.parquet", "var/logs/node.log", "var/research/jesse_in.npz", "var/state/supervisor.pid", "var/state/services.json", "var/state/go_live.json",
                  "var/state/desk-hl.tmp", "data/binance/BTC.parquet", "envs/desk/bin/python", "var/bridges/x.json"):
            put(r, p, b"resta qui")
        (r / "var/swarm/altrove").symlink_to("/etc/hostname")
        self.db = sqlite3.connect(r / "var/research.db")                                             # la ricerca ci scrive mentre si copia
        self.db.executescript("pragma journal_mode=wal; create table trials(k integer primary key, v blob)")
        self.write(range(3000))

    def write(self, ks):
        with self.db:
            self.db.executemany("insert into trials values (?, ?)", [(k, os.urandom(1000)) for k in ks])

    def later(self, minutes):
        self.c.sql(f"update trading_desk.desk set beat = beat - interval '{minutes} minutes'")

    async def beat(self, root, **k):
        """Un segno di vita dalla macchina che gira in quella cartella."""
        return await phone.bridge(root / ".env").call("sync", {"place": place.here(root / "var")} | k)


@pytest.fixture
def w(pg, tmp_path, monkeypatch):
    monkeypatch.setattr(move, "STEP", 0.02)
    return World(pg, tmp_path)


def go(f):
    return asyncio.run(asyncio.wait_for(f(), 60))


# ---------------------------------------------------------------------- la copia
@needs_pg
def test_everything_that_matters_travels(w):
    async def f():
        async with w:
            await w.beat(w.old)
            await move.copy(w.b, w.m, w.old)
            w.write([5000])                                                                          # dopo la copia: questa riga non c'è ancora
            w.later(5)
            assert await move.arrive(move.Move.parse(w.m.code), w.new) == 0
            old, new = seen(w.old), seen(w.new)
            assert len(new.pop("var/research.db")[2]) == 3000 and len(old.pop("var/research.db")[2]) == 3001
            assert new == old and new[".env"][0] == new["var/state/phones.json"][0] == new["var/state/move.json"][0] == 0o600
            assert "var/swarm/vuoto.json" in new and "data/hl/mom_cache/k PEPE.json" in new and "var/swarm/altrove" not in new
            assert not any("resta qui" in f.read_text(errors="replace") for f in w.new.rglob("*") if f.is_file())
            assert place.here(w.new / "var") != place.here(w.old / "var") and not (w.new / "config").exists()
    go(f)


@needs_pg
def test_only_what_changed_is_sent_again(w):
    async def f():
        async with w:
            assert (await move.copy(w.b, w.m, w.old))["sent"] > 3
            w.calls.clear()
            r = await move.copy(w.b, w.m, w.old)
            assert r["sent"] == 0 and [x[0] for x in w.calls] == ["move", "copy"]                    # e non si riscarica niente: il traffico del progetto ha un tetto
            w.c.sql("delete from trading_desk.part where id = (select id from trading_desk.part limit 1)")
            with pytest.raises(phone.Refused, match="mancano dei pezzi"):                            # qualcuno ha toccato la copia sul ponte: la volta dopo si rimette a posto da sola
                await move.copy(w.b, w.m, w.old)
            assert (await move.copy(w.b, w.m, w.old))["sent"] == 1
            with (w.old / "var/journal/hl-20261222.jsonl").open("ab") as h:
                h.write(b"un'altra riga\n")
            assert (await move.copy(w.b, w.m, w.old))["sent"] == 1                                   # solo la coda del registro
            before = w.c.rpc("have", w.b.token, {"place": place.here(w.old / "var")})
            w.write(range(6000, 7500))
            for big, sent in ((1e9, True), (1e6, False)):                                            # quella grossa cambia tutta ogni volta: di routine si rifà ogni sei ore
                move.BIG, was = big, move.BIG
                try:
                    n = (await move.copy(w.b, w.m, w.old))["sent"]
                    w.write(range(int(10_000 + big / 1e6), int(10_000 + big / 1e6) + 5))
                finally:
                    move.BIG = was
                assert (n > 0) is sent
            assert (await move.copy(w.b, w.m, w.old, final=True))["sent"] > 0                        # l'ultima copia prende tutto
            after = w.c.rpc("have", w.b.token, {"place": place.here(w.old / "var")})
            assert set(before) - set(after)                                                          # i pezzi vecchi non restano a occupare spazio
    go(f)


@needs_pg
def test_nobody_on_the_way_can_read_it(w):
    async def f():
        async with w:
            await move.copy(w.b, w.m, w.old)
            everything = "".join(w.c.sql(f"select coalesce(json_agg(x), '[]') from trading_desk.{t} x") for t in ("desk", "move", "part"))
            for secret in (w.m.secret, w.b.secret, w.b.token, w.m.token, "momentum", "fabbrica", push.b64(w.m.data), w.m.data.hex()):
                assert secret not in everything
            raw = bytes.fromhex(w.c.sql("select encode(string_agg(body, ''), 'hex') from trading_desk.part"))
            assert b"riga" not in raw and b"DESK_CLOUD_SECRET" not in raw
            assert w.m.code.startswith("~") and w.m.code.endswith("." + w.m.secret) and move.Move.parse(w.m.code).token == w.m.token
            real = move.Move("https://abcd.supabase.co", "sb_publishable_x_y", "s" * 43)
            assert real.code == "abcd.sb_publishable_x_y." + "s" * 43 and move.Move.parse(" " + real.code + "\n").url == real.url
    go(f)


@needs_pg
@pytest.mark.parametrize("how", ["un pezzo cambiato", "due pezzi scambiati", "un pezzo sparito", "un percorso di troppo"])
def test_a_damaged_copy_installs_nothing(w, how):
    async def f():
        async with w:
            if how == "un percorso di troppo":                                                       # nemmeno chi ha il codice può scrivere fuori dalle cartelle del desk
                real = move.files
                put(w.old, "altrove/x", b"no")
                move.files = lambda r: real(r) | {"altrove/x": (r / "altrove/x").lstat()}
                try:
                    await move.copy(w.b, w.m, w.old)
                finally:
                    move.files = real
            else:
                await move.copy(w.b, w.m, w.old)
                w.c.sql({"un pezzo cambiato": "update trading_desk.part set body = set_byte(body, 20, get_byte(body, 20) # 1) where id = (select id from trading_desk.part limit 1)",
                         "due pezzi scambiati": "with a as (select id, body, row_number() over (order by id) n from trading_desk.part) update trading_desk.part p set body = b.body from a, a b where p.id = a.id and b.n = 3 - a.n and a.n < 3",
                         "un pezzo sparito": "delete from trading_desk.part where id = (select id from trading_desk.part limit 1)"}[how])
            put(w.new, "var/state/mio.json", b"non toccare")
            assert await move.arrive(w.m, w.new, wait=1, replace=True) == 1
            assert (w.new / "var/state/mio.json").read_bytes() == b"non toccare" and not (w.new / ".env").exists() and not (w.new / "var/journal").exists()
            assert not place.moved(w.old / "var") and (await w.beat(w.old))["now"]                    # il desk di prima lavora ancora
    go(f)


@needs_pg
def test_a_code_that_is_not_valid(w, capsys):
    async def f():
        async with w:
            await move.copy(w.b, w.m, w.old)
            assert await move.arrive(move.Move(w.m.url, w.m.key, push.b64(bytes(32))), w.new) == 1 and "non vale" in capsys.readouterr().out
            for bad in ("", "abc", "a.b", "a.sb_publishable_x.corto", "https://x.supabase.co"):
                with pytest.raises(ValueError):
                    move.Move.parse(bad)
            again = await move.prepare(w.b, w.old)
            assert again.code == w.m.code                                                            # chiederlo di nuovo dà lo stesso codice
            await w.b.call("move", {"place": place.here(w.old / "var"), "off": True})
            assert (await move.copy(w.b, w.m, w.old)) is None and not (w.old / "var/state/move.json").exists()     # annullato: la copia di routine smette da sola
            new = await move.prepare(w.b, w.old)
            assert new.code != w.m.code and (await move.copy(w.b, new, w.old))["sent"] > 3           # con un codice nuovo si ricomincia da capo: la copia di prima non si aprirebbe
            assert await move.arrive(w.m, w.new) == 1
            w.later(5)
            assert await move.arrive(new, w.new) == 0
    go(f)


# ---------------------------------------------------------------------- il passaggio
@needs_pg
def test_the_desk_hands_itself_over(w, capsys):
    async def f():
        async with w:
            await w.beat(w.old)
            await move.copy(w.b, w.m, w.old)
            there = asyncio.create_task(move.arrive(w.m, w.new, wait=20))
            for _ in range(500):
                if to := (await w.beat(w.old))["asked"]:
                    break
            assert to == place.here(w.new / "var") and not (w.new / ".env").exists() and not there.done()     # finché il desk non cede il posto, là non c'è niente
            put(w.old, "var/state/desk-hl.json", b'{"cash": "ultimo istante"}')
            put(w.old, "var/KILL", b"chiesto un attimo prima")
            here = asyncio.create_task(move.deliver(w.b, w.m, w.old, wait=20))
            assert await there == 0
            assert (w.new / "var/state/desk-hl.json").read_bytes() == b'{"cash": "ultimo istante"}' and (w.new / "var/KILL").exists()      # un blocco viaggia con il desk
            assert not here.done() and not place.moved(w.old / "var")                                # prima di farsi da parte, il vecchio aspetta di vederlo vivo
            await w.beat(w.new)
            assert await here == 0 and place.moved(w.old / "var") and not place.moved(w.new / "var")
            with pytest.raises(phone.Refused, match="409"):
                await w.beat(w.old)
            put(w.new, "var/state/desk-hl.json", b"vita nuova")
            assert await move.arrive(w.m, w.new) == 0 and (w.new / "var/state/desk-hl.json").read_bytes() == b"vita nuova"                 # rilanciarlo non riporta indietro niente
            assert "è già su questa macchina" in capsys.readouterr().out
            assert (await move.copy(phone.bridge(w.new / ".env"), move.known(w.new), w.new))["files"] > 5     # e la copia continua, da là
    go(f)


@needs_pg
def test_if_the_new_machine_never_starts_the_old_one_goes_on(w):
    async def f():
        async with w:
            await w.beat(w.old)
            await move.copy(w.b, w.m, w.old)
            assert await move.deliver(w.b, w.m, w.old) == 1                                          # nessuno aspetta: non ci si ferma per niente
            await w.m.call("look", {"place": "nuova", "ready": True})
            t0 = time.monotonic()
            asyncio.get_running_loop().call_later(1.5, lambda: w.later(4))
            assert await move.deliver(w.b, w.m, w.old, wait=0.2) == 1 and not place.moved(w.old / "var")
            assert time.monotonic() - t0 > 1.5                                                       # il tempo è finito, ma finché il ponte non la dà per dispersa si aspetta
            assert (await w.beat(w.old))["now"]                                                      # il posto è tornato suo
            assert not (await w.m.call("look", {"place": "nuova"}))["mine"]
    go(f)


@needs_pg
def test_the_research_archive_travels_whole_but_only_its_tail_again(w, monkeypatch):
    """Gli indici cambiano dappertutto a ogni formula nuova: copiandoli si rimandava l'archivio intero ogni sei ore, fino a riempire il ponte."""
    def add(c, ks):
        c.executemany("INSERT INTO trials(key,ts,expr,cfg,fit,stage,daily) VALUES(?,?,?,?,?,?,?)",
                      [(hashlib.sha256(b"%d" % k).hexdigest() * 2, k, "e" * 80, "c" * 60, k % 977 / 100, "PAPER" if k == 7 else "RICERCA", b"xy" if k == 7 else None) for k in ks])
        c.commit()

    async def f():
        async with w:
            monkeypatch.setattr(factory, "DB", w.old / "var/research/factory.db")
            c = factory.db()
            add(c, range(30_000))
            c.execute("INSERT INTO meta VALUES('prior',12)")
            c.commit()
            await move.copy(w.b, w.m, w.old)
            monkeypatch.setattr(move, "SLOW", 0)
            add(c, range(30_000, 30_100))
            assert 1 <= (await move.copy(w.b, w.m, w.old))["sent"] <= 3                              # l'inizio (il conto delle pagine) e la coda, non tutti i pezzi
            whole = c.execute("SELECT * FROM trials ORDER BY rowid").fetchall()
            await w.beat(w.old)
            w.later(4)
            assert await move.arrive(w.m, w.new, wait=20) == 0
            monkeypatch.setattr(factory, "DB", w.new / "var/research/factory.db")
            n = factory.db()
            assert n.execute("SELECT * FROM trials ORDER BY rowid").fetchall() == whole and factory.tries(n) == 30_112
            n.execute("INSERT OR IGNORE INTO trials(key,ts) VALUES(?,0)", (whole[5][0],))
            assert factory.tries(n) == 30_112                                                        # una formula già provata resta già provata
            n.execute("INSERT OR REPLACE INTO trials(key,ts) VALUES(?,0)", (whole[5][0],))
            assert factory.tries(n) == 30_112
            assert "SCAN" not in str(n.execute("EXPLAIN QUERY PLAN SELECT 1 FROM trials WHERE key='x'").fetchall())
            names = {x[1] for x in n.execute("PRAGMA index_list(trials)")}
            factory.db().close()
            assert {x[1] for x in n.execute("PRAGMA index_list(trials)")} == names and len({x[1] for x in c.execute("PRAGMA index_list(trials)")}) == 3
    go(f)


@needs_pg
def test_recordings_nobody_reads_stay_but_an_old_copy_with_them_still_opens(w, monkeypatch):
    async def f():
        async with w:
            put(w.old, "var/rewards/1.parquet", b"premi")
            assert "var/rewards/1.parquet" not in move.files(w.old)
            monkeypatch.setattr(move, "HOME", re.compile("^$"))                                      # una copia fatta prima di questa regola
            await move.copy(w.b, w.m, w.old)
            monkeypatch.undo()
            monkeypatch.setattr(move, "STEP", 0.02)
            (w.old / "var/move/ultima.json").unlink()
            await move.copy(w.b, w.m, w.old)
            assert not any(x[0].startswith("var/rewards") for x in w.m.read((await w.m.call("look", {"place": "x"}))["list"])["files"])
    go(f)


@needs_pg
def test_leftovers_of_failed_copies_make_way_for_a_new_one(w):
    """Copie interrotte a metà hanno riempito il ponte: si buttano i loro pezzi, mai quelli dell'ultima copia buona, e si va avanti."""
    async def f():
        async with w:
            await move.copy(w.b, w.m, w.old)
            w.c.sql("insert into trading_desk.part select sha256(x::text::bytea), 'avanzo' from generate_series(1, 450) x")
            # c'è posto solo quando gli avanzi non ci sono più
            w.c.sql("create or replace function trading_desk.room() returns boolean language sql as $$ select not exists (select from trading_desk.part where body = 'avanzo') $$")
            try:
                put(w.old, "var/journal/nuovo.jsonl", os.urandom(5 << 20))
                w.calls.clear()
                assert (await move.copy(w.b, w.m, w.old))["sent"] >= 5
                assert [x[0] for x in w.calls].count("drop") == 3                                    # a duecento per volta: il ponte ha tre secondi per rispondere
                assert w.c.sql("select count(*) from trading_desk.part where body = 'avanzo'") == "0"
                w.c.sql("create or replace function trading_desk.room() returns boolean language sql as 'select false'")
                before = set(w.c.rpc("have", w.b.token, {"place": place.here(w.old / "var")}))
                put(w.old, "var/journal/altro.jsonl", os.urandom(1 << 20))
                with pytest.raises(phone.Refused, match="507"):                                      # il posto non c'è proprio: si rinuncia, e la copia buona resta intera
                    await move.copy(w.b, w.m, w.old)
                assert set(w.c.rpc("have", w.b.token, {"place": place.here(w.old / "var")})) == before
            finally:
                w.c.apply()
            assert (await move.copy(w.b, w.m, w.old))["sent"] == 1
    go(f)


@needs_pg
def test_an_interrupted_copy_goes_on_from_where_it_stopped(w, monkeypatch):
    async def f():
        async with w:
            await move.copy(w.b, w.m, w.old)
            put(w.old, "var/journal/nuovo.jsonl", os.urandom(9 << 20))
            real, n = w.b.call, 0

            async def slow(op, body, most=60):
                nonlocal n
                n += op == "part"
                if op == "part" and n > 4:
                    raise phone.Refused(500, "canceling statement due to statement timeout")
                return await real(op, body, most)
            monkeypatch.setattr(w.b, "call", slow)
            with pytest.raises(phone.Refused, match="500"):
                await move.copy(w.b, w.m, w.old)
            monkeypatch.setattr(w.b, "call", real)
            assert (await move.copy(w.b, w.m, w.old))["sent"] == 1                                   # viaggiano a due a due: otto pezzi su nove erano già arrivati
    go(f)


@needs_pg
def test_a_vanished_desk_starts_again_from_its_last_copy(w):
    async def f():
        async with w:
            await w.beat(w.old)
            await move.copy(w.b, w.m, w.old)
            there = asyncio.create_task(move.arrive(w.m, w.new, wait=20))
            await asyncio.sleep(0.6)
            assert not there.done()                                                                  # è vivo: si aspetta che sia lui a cedere
            w.later(4)
            assert await there == 0 and json.loads((w.new / "var/state/arrived.json").read_text())["how"] == "copia"
            with pytest.raises(phone.Refused, match="409"):                                          # dormiva e si risveglia: trova il posto occupato
                await w.beat(w.old)
            assert await move.check(w.b, w.old) == place.MOVED and await move.check(phone.bridge(w.new / ".env"), w.new) == 0
    go(f)


@needs_pg
def test_there_and_back(w):
    """Il desk va sulla macchina nuova e poi torna: di quello che era rimasto qui non deve resistere niente, nemmeno un vecchio blocco."""
    async def f():
        async with w:
            await w.beat(w.old)
            put(w.old, "var/KILL", b"vecchio blocco")
            await move.copy(w.b, w.m, w.old)
            w.later(5)
            assert await move.arrive(w.m, w.new) == 0
            place.leave(w.old / "var", "preso")
            tail = (w.old / "var/research.db-wal").read_bytes()
            w.db.close()
            put(w.old, "var/research.db-wal", tail)                                                  # la coda di una base dati fermata di colpo
            (w.new / "var/KILL").unlink()                                                            # là è stato riarmato, e ha lavorato
            put(w.new, "var/state/desk-hl.json", b"dopo")
            with sqlite3.connect(w.new / "var/research.db") as c:
                c.execute("delete from trials where k > 9")
            b = phone.bridge(w.new / ".env")
            await w.beat(w.new)
            await move.copy(b, move.known(w.new), w.new)
            w.later(5)
            assert await move.arrive(move.known(w.old), w.old) == 0
            assert not (w.old / "var/KILL").exists() and (w.old / "var/state/desk-hl.json").read_bytes() == b"dopo" and not place.moved(w.old / "var")
            assert (w.old / "var/move/prima/var/KILL").read_bytes() == b"vecchio blocco" and (w.old / "var/logs/node.log").exists()        # messo da parte, non buttato
            assert (w.old / "var/move").stat().st_mode & 0o777 == 0o700
            assert len(tail) > 10_000 and not (w.old / "var/research.db-wal").exists() and len(rows(w.old / "var/research.db")) == 10       # vicino alla base dati nuova non resta la coda di quella vecchia
    go(f)


@needs_pg
def test_an_arrival_cut_short_is_finished_the_next_time(w, monkeypatch, capsys):
    """Va via la corrente mentre i file vanno al loro posto: a metà il desk non deve partire, e rilanciando si finisce senza perdere quello che c'era."""
    async def f():
        async with w:
            await move.copy(w.b, w.m, w.old)
            for p in ("var/state/desk-hl.json", "var/swarm/altro.json"):
                put(w.new, p, b"di prima")
            w.later(5)
            real, n = os.replace, []

            def cut(a, b):
                n.append(str(b))
                if "/prima/" not in str(b) and str(b).endswith("desk-hl.json"):
                    real(a, b)
                    raise OSError("corrente")
                real(a, b)
            with monkeypatch.context() as k:
                k.setattr(os, "replace", cut)
                assert await move.arrive(w.m, w.new, replace=True) == 1
            for k, v in {"VAR": "var", "LOGS": "var/logs", "PID": "var/state/s.pid", "STATE": "var/state/services.json"}.items():
                monkeypatch.setattr(supervisor, k, w.new / v)
            monkeypatch.setattr(supervisor, "CHECK", py("raise SystemExit(0)"))                          # quello vero chiederebbe del desk vero, al ponte vero
            assert supervisor.run() == place.MOVED and "non è finito" in capsys.readouterr().out
            assert await move.arrive(w.m, w.new) == 0 and place.farewell(w.new / "var") == ""
            assert seen(w.new).keys() == seen(w.old).keys() and (w.new / "var/state/desk-hl.json").read_bytes() == (w.old / "var/state/desk-hl.json").read_bytes()
            for p in ("var/state/desk-hl.json", "var/swarm/altro.json"):
                assert (w.new / "var/move/prima" / p).read_bytes() == b"di prima"
    go(f)


@needs_pg
def test_a_desk_with_its_own_story_is_not_overwritten(w, capsys):
    async def f():
        async with w:
            await move.copy(w.b, w.m, w.old)
            put(w.new, "var/state/desk-hl.json", b"un altro desk")
            assert await move.arrive(w.m, w.new) == 1 and "--sostituisci" in capsys.readouterr().out
            assert (w.new / "var/state/desk-hl.json").read_bytes() == b"un altro desk"
            w.later(5)
            assert await move.arrive(w.m, w.new, replace=True) == 0
            assert (w.new / "var/move/prima/var/state/desk-hl.json").read_bytes() == b"un altro desk"
            with switched_on() as p:
                (w.new / "var/state/supervisor.pid").write_text(str(p.pid))
                assert await move.arrive(w.m, w.new, replace=True) == 1 and "in funzione" in capsys.readouterr().out
                p.kill()
    go(f)


# ---------------------------------------------------------------------- chi parla con il ponte
class Quiet:
    channels: list = []

    def __init__(self):
        self.out = []

    def send(self, text, level="INFO", **k):
        self.out.append((k.get("title", ""), text))


@needs_pg
def test_the_phone_link_notices_the_move(w, monkeypatch):
    monkeypatch.setattr(phone, "Alerts", Quiet)
    monkeypatch.setattr(alerts, "PHONES", w.old / "var/state/phones.json")
    monkeypatch.setattr(phone, "VAR", w.old / "var")
    monkeypatch.setenv("DESK_PORT", "1")                                                             # nessuna dashboard, e di certo non quella vera
    monkeypatch.setattr(phone, "SLOW", 0.05)

    async def start():
        run = asyncio.create_task(phone.run())
        for _ in range(200):
            await asyncio.sleep(0.02)
            if w.c.sql("select bye is false and beat is not null from trading_desk.desk") == "t":
                return run
        raise AssertionError("il collegamento non è partito")

    async def f():
        async with w:
            monkeypatch.setattr(phone, "bridge", lambda: w.b)
            run = await start()
            assert not run.done() and w.c.sql("select place from trading_desk.desk") == place.here(w.old / "var")
            await w.m.call("look", {"place": "nuova", "ready": True})
            assert await asyncio.wait_for(run, 10) == place.GIVE and w.c.sql("select bye from trading_desk.desk") == "f"       # se si pianta durante la consegna, l'allarme deve partire
            monkeypatch.setenv("DESK_STAY", str(time.time() + 60))                                   # l'ultimo passaggio è fallito: per un po' non si riprova
            run = await start()
            await asyncio.sleep(0.3)
            assert not run.done()
            w.c.sql("update trading_desk.desk set place = 'nuova'")
            assert await asyncio.wait_for(run, 10) == place.MOVED and w.c.sql("select bye from trading_desk.desk") == "f"       # il posto non è più suo: esce in silenzio
    go(f)


@needs_pg
def test_the_first_time_on_the_new_machine_it_says_so(w, monkeypatch):
    monkeypatch.setattr(alerts, "PHONES", w.new / "var/state/phones.json")

    async def f():
        async with w:
            await move.copy(w.b, w.m, w.old)
            assert await move.arrive(w.m, w.new) == 0
            for n in (1, 0):
                p = phone.Phone(phone.bridge(w.new / ".env"), Quiet(), w.new / "var", 1)
                await p.cycle()
                await p.cycle()
                assert [t for t, _ in p.al.out].count("Il desk si è spostato") == n
    go(f)


# ---------------------------------------------------------------------- il supervisore
@pytest.fixture
def sup(tmp_path, monkeypatch):
    for k, v in {"VAR": tmp_path, "LOGS": tmp_path / "logs", "PID": tmp_path / "state/s.pid", "STATE": tmp_path / "state/services.json", "ENV": tmp_path / ".env"}.items():
        monkeypatch.setattr(supervisor, k, v)
    monkeypatch.setattr("desk.core.env.ENV", tmp_path / ".env")
    monkeypatch.delenv("DESK_STAY", raising=False)
    old = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT, signal.SIGALRM)}
    yield tmp_path
    signal.alarm(0)
    for s, h in old.items():
        signal.signal(s, h)


def py(code):
    return [sys.executable, "-c", code]


def test_the_supervisor_lets_the_desk_go(sup, monkeypatch, capsys):
    sv = [supervisor.Service("vive", py("import time; time.sleep(60)")), supervisor.Service("telefono", py(f"raise SystemExit({place.GIVE})"))]
    monkeypatch.setattr(supervisor, "services", lambda only=None: sv)
    monkeypatch.setattr(supervisor, "DELIVER", py(f"import os, pathlib; pathlib.Path({str(sup)!r}, 'prova').write_text(open({str(sup / 'state/s.pid')!r}).read())"))
    signal.signal(signal.SIGALRM, lambda *_: signal.raise_signal(signal.SIGTERM))
    signal.alarm(20)
    assert supervisor.run() == place.MOVED
    assert (sup / "prova").read_text() == str(os.getpid()) and sv[0].p.poll() is not None and not (sup / "state/s.pid").exists()     # a consegna in corso il desk risulta ancora acceso: nessuno può farlo ripartire
    place.leave(sup, "consegnato")
    sv[0].p = None
    assert supervisor.run() == place.MOVED and sv[0].p is None and "si è spostato" in capsys.readouterr().out                        # e da spento non riparte per sbaglio


def test_a_failed_handover_starts_everything_again(sup, monkeypatch):
    late = f"import os, sys, time; time.sleep(60) if os.environ.get('DESK_STAY') else sys.exit({place.GIVE})"
    sv = [supervisor.Service("vive", py("import time; time.sleep(60)")), supervisor.Service("telefono", py(late))]
    monkeypatch.setattr(supervisor, "services", lambda only=None: sv)
    monkeypatch.setattr(supervisor, "DELIVER", py("raise SystemExit(1)"))
    signal.signal(signal.SIGALRM, lambda *_: signal.raise_signal(signal.SIGTERM))
    signal.alarm(4)
    assert supervisor.run() == 0 and [s.starts for s in sv] == [2, 2] and float(os.environ["DESK_STAY"]) > time.time() + 600


def test_a_desk_replaced_while_asleep_stops_by_itself(sup, monkeypatch):
    sv = [supervisor.Service("vive", py("import time; time.sleep(60)")), supervisor.Service("telefono", py(f"raise SystemExit({place.MOVED})"))]
    monkeypatch.setattr(supervisor, "services", lambda only=None: sv)
    signal.signal(signal.SIGALRM, lambda *_: signal.raise_signal(signal.SIGTERM))
    signal.alarm(20)
    assert supervisor.run() == place.MOVED and place.moved(sup)["why"] == "preso" and sv[0].p.poll() is not None


def test_a_desk_asks_before_starting(sup, monkeypatch):
    """La macchina si era spenta e intanto il desk è ripartito altrove: alla riaccensione non deve aprire nemmeno una posizione, né mandare avvisi."""
    sv = [supervisor.Service("vive", py("import time; time.sleep(60)"))]
    monkeypatch.setattr(supervisor, "services", lambda only=None: sv)
    monkeypatch.setattr(supervisor, "CHECK", py(f"raise SystemExit({place.MOVED})"))
    signal.signal(signal.SIGALRM, lambda *_: signal.raise_signal(signal.SIGTERM))
    signal.alarm(2)
    assert supervisor.run() == 0 and sv[0].starts == 1                                               # senza ponte non c'è niente da chiedere
    place.here(sup)
    (sup / ".env").write_text("DESK_CLOUD_URL=u\nDESK_CLOUD_KEY=k\nDESK_CLOUD_SECRET=s\n")
    signal.alarm(2)
    assert supervisor.run() == place.MOVED and sv[0].starts == 1
    (sup / "state/moved.json").unlink()
    monkeypatch.setattr(supervisor, "CHECK", py("raise SystemExit(1)"))                               # il ponte non risponde: si parte lo stesso
    sv[0].p, sv[0].next = None, 0.0                                                                   # un avvio nuovo non sa niente di quello di prima
    signal.alarm(2)
    assert supervisor.run() == 0 and sv[0].starts == 2


def test_research_fits_the_machine():
    assert [supervisor.factories(*x) for x in ((4, 15.6), (2, 11.7), (8, 32), (4, 7.6), (2, 3.8), (1, 1), (2, 7.6))] == [2, 1, 2, 2, 0, 0, 1]


# ---------------------------------------------------------------------- comandi
@needs_pg
def test_commands_to_move(w, monkeypatch, capsys):
    """Come lo usa una persona: il codice da una parte, incollato dall'altra."""
    monkeypatch.setattr(move, "GET", "curl …")

    def on(root):
        monkeypatch.setattr(move, "ROOT", root)
        monkeypatch.setattr("desk.core.env.ENV", root / ".env")
        for f, k in ((move.known, 1), (move.prepare, 1), (move.copy, 2), (move.arrive, 4), (place.moved, 1)):
            monkeypatch.setattr(f, "__defaults__", (root / "var" if f is place.moved else root, *(f.__defaults__ or ())[1:]))

    async def ask(*a):
        return await move._command(phone.bridge(w.old / ".env"), *a)

    async def f():
        async with w:
            on(w.old)
            assert await ask(False, False) == 0
            code = capsys.readouterr().out.split("password.\n\n")[1].split()[0]
            assert move.Move.parse(code).token == w.m.token
            assert await ask(True, False) == 0 and "Ultima copia" in capsys.readouterr().out
            w.later(5)
            on(w.new)
            monkeypatch.setenv("DESK_CODICE", "sbagliato")
            assert await asyncio.to_thread(move.receive, False) == 2 and "non è un codice" in capsys.readouterr().out
            monkeypatch.setenv("DESK_CODICE", code + "\n")
            assert await asyncio.to_thread(move.receive, False) == 0 and (w.new / ".env").exists()
            await w.beat(w.new)
            assert await move._command(phone.bridge(w.new / ".env"), True, False) == 0 and "pronto a ripartire" in capsys.readouterr().out       # i passi si vedono da qualunque parte
            on(w.old)
            place.leave(w.old / "var", "consegnato")
            assert await ask(True, False) == 0                                                       # anche da quella di prima, a passaggio fatto
            out = capsys.readouterr().out
            assert "pronto a ripartire" in out and "in funzione sull'altra macchina" in out
            on(w.new)
            assert await move._command(phone.bridge(w.new / ".env"), False, True) == 0
            assert await move.arrive(w.m, w.old, replace=True) == 1 and "non vale" in capsys.readouterr().out
    go(f)


def test_commands_on_a_desk_that_has_gone(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(main, "ROOT", tmp_path)
    (tmp_path / "var/state").mkdir(parents=True)
    place.leave(tmp_path / "var", "consegnato")
    for cmd in (["kill", "--motivo", "prova"], ["status"], ["up"], ["rearm", "--motivo", "una prova lunga"]):
        monkeypatch.setattr(sys, "argv", ["desk", *cmd])
        assert main.main() == place.MOVED and "si è spostato" in capsys.readouterr().out             # un blocco chiesto alla macchina sbagliata non deve sembrare riuscito
    assert not (tmp_path / "var/KILL").exists()
