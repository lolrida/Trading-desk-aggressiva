"""Il ponte in cloud (cloud/ponte.sql) su un PostgreSQL vero e temporaneo, con i permessi di Supabase."""
import base64
import hashlib
import json
import re

import pytest

from tests import cloud
from tests.cloud import Cloud, Refused

DESK, IPHONE, MAC = "d" * 43, "i" * 43, "m" * 43
SUB = {"endpoint": "https://web.push.apple.com/abc", "keys": {"p256dh": "x", "auth": "y"}}

pytestmark = pytest.mark.skipif(cloud.BIN is None, reason="serve PostgreSQL per provare il ponte (apt install postgresql)")


@pytest.fixture(scope="module")
def pg():
    c = Cloud()
    yield c
    c.close()


@pytest.fixture
def c(pg):
    """Un ponte appena installato, con il suo desk."""
    pg.sql("delete from trading_desk.desk; delete from trading_desk.doc; delete from trading_desk.code; delete from trading_desk.command; delete from trading_desk.phone; delete from extensions.sent; "
           f"update extensions.answer set status = 201; insert into trading_desk.desk (hash) values (sha256('{DESK}'))")
    pg.rpc("sync", DESK, {"push": "CHIAVE"})
    return pg


def join(c, token=IPHONE, name="iPhone", code="codice"):
    c.rpc("code", DESK, {"hash": hashlib.sha256(code.encode()).hexdigest(), "ttl": 60, "box": "busta di " + code})
    return c.rpc("pair", token, {"code": code, "name": name})


def silent(c, minutes=4):
    c.sql(f"update trading_desk.desk set beat = now() - interval '{minutes} minutes'")
    return int(c.sql("select trading_desk.watch()"))


def will(phone, url=SUB["endpoint"], body=b"\0busta\xff"):
    return {"phone": phone, "url": url, "headers": {"TTL": "60"}, "body": base64.b64encode(body).decode(), "expires": 4e9}


def refused(status, f, *a):
    with pytest.raises(Refused) as e:
        f(*a)
    assert e.value.status == status, e.value


def test_every_update_and_delete_says_which_rows():
    """Dalle sue API Supabase rifiuta gli update e i delete senza «where». Il PostgreSQL di queste prove no, quindi si guarda il testo."""
    sql = re.sub(r"--.*", "", cloud.SQL.read_text())
    bare = [x for x in re.findall(r"\b(?:update\s+[\w.]+(?:\s+\w+)?\s+set|delete\s+from)\b[^;]*", sql) if not re.search(r"\bwhere\b", x)]
    assert not bare


# ---------------------------------------------------------------------- chi può fare cosa
def test_a_stranger_gets_nothing(c):
    join(c)
    for op in ("view", "sync", "stop", "forget", "code", "phones", "device"):
        refused(401, c.rpc, op, "x" * 43, {})
    refused(400, c.rpc, "view", "corto", {})
    refused(400, c.rpc, "view", IPHONE, {"x": "y" * 17_000})
    for q in ("select * from trading_desk.phone", "select trading_desk.watch()", "select trading_desk.from_desk('sync', '{}')", "delete from trading_desk.desk", "select * from extensions.sent"):
        with pytest.raises(RuntimeError, match="permission denied"):
            c.sql(q, "anon")
    for who in ("authenticated", "service_role"):                              # nemmeno chi si registra nell'altro progetto che vive accanto
        assert c.sql(f"select has_function_privilege('{who}', 'public.trading_desk(text, text, jsonb)', 'execute')", "supabase_admin") == "f"


def test_a_phone_cannot_pretend_to_be_the_desk(c):
    join(c)
    for op in ("sync", "code", "phones", "rearm", "order"):
        refused(400, c.rpc, op, IPHONE, {"docs": {"ora": "falso"}, "hash": "00", "ttl": 9})
    assert c.sql("select count(*) from trading_desk.doc") == "0"


def test_only_fingerprints_are_stored(c):
    join(c)
    everything = "".join(c.sql(f"select coalesce(json_agg(x), '[]') from trading_desk.{t} x") for t in ("desk", "phone", "code", "command"))
    assert DESK not in everything and IPHONE not in everything and '"codice"' not in everything


# ---------------------------------------------------------------------- abbinamento
def test_a_code_works_once(c):
    r = join(c)
    assert r["box"] == "busta di codice" and r["view"]["me"]["name"] == "iPhone" and r["view"]["push"] == "CHIAVE"
    refused(410, c.rpc, "pair", MAC, {"code": "codice"})
    c.rpc("code", DESK, {"hash": hashlib.sha256(b"vecchio").hexdigest(), "ttl": -1, "box": "b"})
    refused(410, c.rpc, "pair", MAC, {"code": "vecchio"})
    refused(410, c.rpc, "pair", MAC, {})


def test_a_lost_answer_can_be_asked_again(c):
    """Il telefono manda il codice, la rete cade prima della risposta: lui può riprovare, chi trova il codice no. Fino alla prima lettura."""
    me = join(c)["view"]["me"]["id"]
    refused(410, c.rpc, "pair", MAC, {"code": "codice"})
    again = c.rpc("pair", IPHONE, {"code": "codice"})
    assert again["box"] == "busta di codice" and again["view"]["me"]["id"] == me and c.sql("select count(*) from trading_desk.phone") == "1"
    c.rpc("pair", IPHONE, {"code": "codice"})
    c.rpc("view", IPHONE)
    assert c.sql("select box is null from trading_desk.phone") == "t"                  # ricevuta: la busta non serve più a nessuno
    refused(410, c.rpc, "pair", IPHONE, {"code": "codice"})


def test_there_is_a_limit_to_devices(c):
    for k in range(10):
        join(c, f"{k}" * 43, code=f"c{k}")
    c.rpc("code", DESK, {"hash": hashlib.sha256(b"undici").hexdigest(), "ttl": 60, "box": "b"})
    refused(409, c.rpc, "pair", MAC, {"code": "undici"})


def test_a_device_can_be_thrown_out(c):
    me = join(c)["view"]["me"]["id"]
    join(c, MAC, "Mac", "altro")
    assert [p["name"] for p in c.rpc("view", MAC, {"phones": True})["phones"]] == ["iPhone", "Mac"]
    c.rpc("forget", MAC, {"id": me})
    refused(401, c.rpc, "view", IPHONE, {})
    c.rpc("forget", MAC)
    refused(401, c.rpc, "view", MAC, {})
    assert c.rpc("phones", DESK) == []


# ---------------------------------------------------------------------- dati e comandi
def test_only_what_changed_travels(c):
    join(c)
    c.rpc("sync", DESK, {"docs": {"ora": "A", "grafico": "G"}})
    d = c.rpc("view", IPHONE, {"have": {}})["docs"]
    assert {k: v[1] for k, v in d.items()} == {"ora": "A", "grafico": "G"}
    have = {k: v[0] for k, v in d.items()}
    assert c.rpc("view", IPHONE, {"have": have})["docs"] == {}
    c.rpc("sync", DESK, {"docs": {"ora": "B"}})
    assert {k: v[1] for k, v in c.rpc("view", IPHONE, {"have": have})["docs"].items()} == {"ora": "B"}


def test_the_desk_learns_who_is_watching(c):
    r = c.rpc("sync", DESK, {"rev": None})
    assert r["watch"] is False and r["phones"] == []
    join(c)
    r = c.rpc("sync", DESK, {"rev": r["rev"]})
    assert r["watch"] is True and r["phones"][0]["name"] == "iPhone"
    assert c.rpc("sync", DESK, {"rev": r["rev"]})["phones"] is None                    # niente di nuovo: non si ripete
    c.rpc("device", IPHONE, {"sub": SUB, "prefs": {"operazioni": False}})
    p = c.rpc("sync", DESK, {"rev": r["rev"]})["phones"][0]
    assert p["sub"] == SUB and p["prefs"] == {"operazioni": False}
    assert c.rpc("device", IPHONE, {"sub": None})["me"]["on"] is False and c.rpc("view", IPHONE)["me"]["prefs"] == {"operazioni": False}
    refused(400, c.rpc, "device", IPHONE, {"sub": {"endpoint": "https://example.com/spia"}})


def test_stop_reaches_the_desk_once(c):
    join(c)
    assert c.rpc("stop", IPHONE)["stop"]["taken"] is None
    c.rpc("stop", IPHONE)                                                              # due tocchi, una richiesta
    r = c.rpc("sync", DESK)
    assert [(x["kind"], x["name"]) for x in r["commands"]] == [("stop", "iPhone")]
    c.rpc("sync", DESK, {"taken": [str(r["commands"][0]["id"])]})
    assert c.rpc("sync", DESK)["commands"] == [] and c.rpc("view", IPHONE)["stop"]["taken"]
    c.rpc("cancel", IPHONE)                                                            # troppo tardi: il desk l'ha già in mano
    assert c.rpc("view", IPHONE)["stop"]["taken"]


def test_a_stop_not_yet_received_can_be_withdrawn(c):
    join(c)
    c.rpc("stop", IPHONE)
    assert c.rpc("cancel", IPHONE)["stop"] is None and c.rpc("sync", DESK)["commands"] == []


# ---------------------------------------------------------------------- il desk tace
def test_silence_is_told_once_and_then_the_return(c):
    me = join(c)["view"]["me"]["id"]
    c.rpc("sync", DESK, {"wills": [will(me), will(me[::-1])]})                         # il secondo telefono non esiste
    assert silent(c, 2) == 0                                                           # due minuti possono capitare
    assert silent(c) == 1 and int(c.sql("select trading_desk.watch()")) == 0
    s = json.loads(c.sql("select json_build_object('n', count(*), 'uri', min(uri), 'corpo', min(encode(content, 'hex')), 'h', min(headers::text)) from extensions.sent"))
    assert s == {"n": 1, "uri": SUB["endpoint"], "corpo": b"\0busta\xff".hex(), "h": '{"TTL": "60"}'}      # byte per byte, zeri compresi
    v = c.rpc("view", IPHONE)
    assert v["told"] and v["now"] - v["beat"] > 200
    assert c.rpc("sync", DESK)["told"] and c.rpc("sync", DESK)["told"] is None         # il desk sa di essere stato dato per disperso, una volta
    assert silent(c) == 1                                                              # e se sparisce di nuovo si avvisa di nuovo


def test_a_planned_stop_is_not_an_alarm(c):
    me = join(c)["view"]["me"]["id"]
    c.rpc("sync", DESK, {"wills": [will(me)], "bye": True})
    assert silent(c, 600) == 0 and c.rpc("view", IPHONE)["bye"] is True
    c.rpc("sync", DESK)
    assert c.rpc("view", IPHONE)["bye"] is False and silent(c) == 1


def test_a_failed_delivery_is_tried_again_but_not_forever(c):
    me = join(c)["view"]["me"]["id"]
    c.rpc("sync", DESK, {"wills": [will(me)]})
    c.sql("update extensions.answer set status = 503")
    silent(c)
    for _ in range(8):
        c.sql("select trading_desk.watch()")
    assert c.sql("select count(*) from extensions.sent") == "5"
    c.rpc("sync", DESK, {"wills": [will(me)]})
    c.sql("update extensions.answer set status = 410; delete from extensions.sent")    # quel dispositivo ha tolto l'app: insistere non serve
    c.rpc("device", IPHONE, {"sub": SUB})
    was = c.rpc("sync", DESK)["rev"]
    silent(c)
    c.sql("select trading_desk.watch()")
    assert c.sql("select count(*) from extensions.sent") == "1"
    r = c.rpc("sync", DESK, {"rev": was})
    assert c.rpc("view", IPHONE)["me"]["on"] is False and r["phones"][0]["sub"] is None      # lo sanno anche il desk e il telefono, che alla prossima apertura rimedia


def test_the_bridge_does_not_call_strangers(c):
    me = join(c)["view"]["me"]["id"]
    for url in ("https://example.com/", "http://web.push.apple.com/", "https://web.push.apple.com.example.com/", "https://web.push.apple.com@example.com/", "https://xpush.apple.com/"):
        c.rpc("sync", DESK, {"wills": [will(me, url)]})
        assert silent(c) == 0
        c.rpc("sync", DESK)
    assert c.sql("select count(*) from extensions.sent") == "0"


# ---------------------------------------------------------------------- installazione
def test_the_file_can_be_applied_again(c):
    join(c)
    c.rpc("sync", DESK, {"docs": {"ora": "A"}})
    c.apply()
    assert c.rpc("view", IPHONE)["docs"]["ora"][1] == "A" and c.sql("select count(*) from cron.job") == "1"
    refused(401, c.rpc, "view", "x" * 43, {})
