"""Il ponte in cloud (cloud/ponte.sql) su un PostgreSQL vero e temporaneo, con i permessi di Supabase."""
import base64
import hashlib
import json
import re

import pytest

from tests import cloud
from tests.cloud import Cloud, Refused

DESK, IPHONE, MAC, MOVE = "d" * 43, "i" * 43, "m" * 43, "t" * 43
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
    pg.sql("delete from trading_desk.desk; delete from trading_desk.move; delete from trading_desk.part; delete from trading_desk.doc; delete from trading_desk.code; delete from trading_desk.command; delete from trading_desk.phone; delete from extensions.sent; "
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


def invite(c, who, code, n=3, **k):
    """Quello che manda un dispositivo quando ne invita un altro: solo le impronte dei biglietti e la busta."""
    return c.rpc("invite", who, {"hashes": [hashlib.sha256(f"{code}{i}".encode()).hexdigest() for i in range(n)], "box": "busta di " + code} | k)


def test_a_device_can_let_in_another(c):
    join(c)
    assert invite(c, IPHONE, "pc")["me"]["name"] == "iPhone"
    r = c.rpc("pair", MAC, {"code": "pc0", "name": "Mac"})
    assert r["box"] == "busta di pc" and [p["name"] for p in c.rpc("view", MAC, {"phones": True})["phones"]] == ["iPhone", "Mac"]
    refused(410, c.rpc, "pair", "x" * 43, {"code": "pc0"})
    left = c.sql("select round(extract(epoch from max(expires) - now()) / 60) from trading_desk.code")
    assert left == "15" and c.sql("select count(*) from trading_desk.code") == "2"
    c.sql("update trading_desk.code set expires = now()")
    refused(410, c.rpc, "pair", "x" * 43, {"code": "pc1"})


def test_one_invite_at_a_time_and_none_from_who_is_thrown_out(c):
    me = join(c)["view"]["me"]["id"]
    c.rpc("code", DESK, {"hash": hashlib.sha256(b"dal terminale").hexdigest(), "ttl": 60, "box": "b"})
    invite(c, IPHONE, "primo")
    invite(c, IPHONE, "secondo")
    refused(410, c.rpc, "pair", MAC, {"code": "primo0"})                                  # uno nuovo annulla quello di prima
    c.rpc("pair", MAC, {"code": "secondo0", "name": "Mac"})
    c.rpc("forget", MAC, {"id": me})
    refused(410, c.rpc, "pair", "x" * 43, {"code": "secondo1"})                           # chi è stato scollegato non rientra con un invito che si era lasciato
    c.rpc("pair", "x" * 43, {"code": "dal terminale"})                                    # quelli del desk valgono ancora


def test_an_invite_must_be_well_made(c):
    join(c)
    good = hashlib.sha256(b"x").hexdigest()
    for bad in ({}, {"hashes": []}, {"hashes": "no", "box": "b"}, {"hashes": {"0": good}, "box": "b"}, {"hashes": [good] * 4, "box": "b"}, {"hashes": [good], "box": ""},
                {"hashes": [good]}, {"hashes": [good, None], "box": "b"}, {"hashes": [good[:-2]], "box": "b"}, {"hashes": ["zz" + good[2:]], "box": "b"}, {"hashes": None, "box": "b"}):
        refused(400, c.rpc, "invite", IPHONE, bad)
    refused(401, c.rpc, "invite", MAC, {"hashes": [good], "box": "b"})
    assert c.sql("select count(*) from trading_desk.code") == "0"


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


# ---------------------------------------------------------------------- il passaggio a un'altra macchina
def b64(b):
    return base64.b64encode(b).decode()


def moving(c, ids=("aa", "bb"), token=MOVE, **k):
    """Il desk, che gira sulla macchina «vecchia», ha preparato il codice e una copia fatta di quei pezzi."""
    c.rpc("move", DESK, {"place": "vecchia", "hash": hashlib.sha256(token.encode()).hexdigest(), "days": 30} | k)
    c.rpc("part", DESK, {"place": "vecchia", "parts": {x: b64(x.encode() * 3) for x in ids}})
    return c.rpc("copy", DESK, {"place": "vecchia", "list": "elenco cifrato", "ids": list(ids)})


def later(c, minutes):
    """Passa del tempo."""
    c.sql(f"update trading_desk.desk set beat = beat - interval '{minutes} minutes'; update trading_desk.move set seen = seen - interval '{minutes} minutes', expires = expires - interval '{minutes} minutes'")


def test_one_desk_at_a_time(c):
    """Il primo che si presenta prende il posto. Una seconda copia dello stesso desk, con lo stesso gettone, resta fuori: farebbe ogni operazione due volte."""
    assert c.rpc("sync", DESK, {"place": "vecchia"})["asked"] is None and c.rpc("sync", DESK, {"place": "vecchia"})
    for body in ({"place": "nuova"}, {}, {"place": None}):
        refused(409, c.rpc, "sync", DESK, body | {"docs": {"ora": "falso"}, "bye": True})
    moving(c)
    for op in ("move", "have", "part", "copy", "give"):
        refused(409, c.rpc, op, DESK, {"place": "nuova", "to": "nuova"})
    assert c.sql("select count(*) from trading_desk.doc") == "0" and c.sql("select bye from trading_desk.desk") == "f"


def test_the_copy_keeps_only_what_is_in_the_list(c):
    r = moving(c)
    assert r["at"] and c.rpc("have", DESK, {"place": "vecchia"}) == {"aa": 6, "bb": 6}
    c.rpc("part", DESK, {"place": "vecchia", "parts": {"cc": b64(b"nuovo"), "aa": b64(b"mai riscritto")}})
    refused(400, c.rpc, "copy", DESK, {"place": "vecchia", "list": "bugia", "ids": ["aa", "dd"]})           # manca un pezzo: resta valida la copia di prima
    assert c.rpc("look", MOVE, {"place": "nuova"})["list"] == "elenco cifrato"
    c.rpc("copy", DESK, {"place": "vecchia", "list": "secondo", "ids": ["aa", "cc"]})
    assert c.rpc("have", DESK, {"place": "vecchia"}) == {"aa": 6, "cc": 5}
    assert c.rpc("fetch", MOVE, {"ids": ["aa", "bb", "cc"]}) == {"aa": b64(b"aaaaaa"), "cc": b64(b"nuovo")}
    s = c.rpc("move", DESK, {"place": "vecchia"})
    assert s["list"] == "secondo" and s["parts"] == 2 and s["bytes"] == 11 and s["asked"] is None and s["expires"] > s["at"]


def test_the_code_opens_nothing_else(c):
    join(c)
    refused(401, c.rpc, "look", MOVE, {"place": "nuova"})                              # prima che il desk lo prepari non esiste
    moving(c)
    for op in ("sync", "view", "stop", "code", "phones", "forget", "device", "give", "copy", "part", "move"):
        refused(400, c.rpc, op, MOVE, {"place": "nuova", "to": "nuova"})
    for token in (IPHONE, "x" * 43):                                                    # e un telefono non può portarsi via il desk
        for op in ("look", "take", "fetch", "say", "have", "give"):
            with pytest.raises(Refused):
                c.rpc(op, token, {"place": "nuova", "ids": ["aa"]})
    assert MOVE not in c.sql("select json_agg(x) from trading_desk.move x")
    moving(c, ("cc",), "u" * 43)                                                       # un codice nuovo: quello di prima, con la sua copia, non vale più
    refused(401, c.rpc, "look", MOVE, {"place": "nuova"})
    assert c.rpc("have", DESK, {"place": "vecchia"}) == {"cc": 6}
    c.rpc("move", DESK, {"place": "vecchia", "hash": hashlib.sha256(b"u" * 43).hexdigest(), "days": 60})     # rinnovarlo non butta via niente
    assert c.rpc("move", DESK, {"place": "vecchia"})["parts"] == 1
    assert c.rpc("move", DESK, {"place": "vecchia", "off": True}) is None and c.sql("select count(*) from trading_desk.part") == "0"
    refused(401, c.rpc, "look", "u" * 43, {"place": "nuova"})


def test_a_working_desk_hands_itself_over(c):
    moving(c)
    c.rpc("sync", DESK, {"place": "vecchia"})
    s = c.rpc("look", MOVE, {"place": "nuova"})
    assert not s["mine"] and s["now"] - s["beat"] < 5 and c.rpc("sync", DESK, {"place": "vecchia"})["asked"] is None       # guardare non è chiedere
    refused(409, c.rpc, "take", MOVE, {"place": "nuova"})                              # il desk c'è: non glielo si strappa di mano
    c.rpc("look", MOVE, {"place": "nuova", "ready": True})
    c.rpc("look", MOVE, {"place": "terza", "ready": True})                             # chi arriva dopo aspetta il suo turno
    assert c.rpc("sync", DESK, {"place": "vecchia"})["asked"] == "nuova"
    c.rpc("sync", DESK, {"place": "vecchia", "bye": True})                             # si ferma per l'ultima copia: finché manda pezzi è vivo
    later(c, 2.5)
    c.rpc("part", DESK, {"place": "vecchia", "final": True, "parts": {"cc": b64(b"c")}})
    later(c, 2.5)
    refused(409, c.rpc, "take", MOVE, {"place": "nuova"})
    c.rpc("copy", DESK, {"place": "vecchia", "final": True, "list": "ultimo", "ids": ["aa", "cc"]})
    given = c.rpc("give", DESK, {"place": "vecchia", "to": "nuova"})["now"]
    s = c.rpc("look", MOVE, {"place": "nuova", "ready": True})
    assert s["mine"] and s["list"] == "ultimo" and not c.rpc("look", MOVE, {"place": "vecchia"})["mine"]
    refused(409, c.rpc, "sync", DESK, {"place": "vecchia"})                            # da qui in poi il vecchio è fuori
    r = c.rpc("sync", DESK, {"place": "nuova"})
    assert r["asked"] is None and c.rpc("look", MOVE, {"place": "vecchia"})["beat"] >= given
    assert c.rpc("have", DESK, {"place": "nuova"}) == {"aa": 6, "cc": 1}               # la copia resta: serve se anche questa macchina sparisce


def test_a_waiting_machine_that_dies_is_forgotten(c):
    moving(c)
    c.rpc("look", MOVE, {"place": "nuova", "ready": True})
    later(c, 1.1)
    assert c.rpc("sync", DESK, {"place": "vecchia"})["asked"] is None                  # il desk non si ferma per chi non c'è più
    c.rpc("look", MOVE, {"place": "terza", "ready": True})
    assert c.rpc("sync", DESK, {"place": "vecchia"})["asked"] == "terza"


def test_a_silent_desk_can_be_replaced(c):
    me = join(c)["view"]["me"]["id"]
    moving(c)
    c.rpc("sync", DESK, {"place": "vecchia", "wills": [will(me)]})
    later(c, 2)
    refused(409, c.rpc, "take", MOVE, {"place": "nuova"})
    later(c, 2)
    assert c.rpc("take", MOVE, {"place": "nuova"})["mine"] and c.rpc("take", MOVE, {"place": "nuova"})["mine"]
    refused(409, c.rpc, "take", MOVE, {"place": "terza"})                              # il posto è appena stato preso
    refused(409, c.rpc, "take", MOVE, {})
    refused(409, c.rpc, "sync", DESK, {"place": "vecchia"})                            # si era solo addormentato: al risveglio trova il posto occupato
    refused(409, c.rpc, "take", DESK, {"place": "vecchia"})
    assert silent(c) == 1                                                              # e se la macchina nuova non parte, il telefono lo viene a sapere
    c.rpc("take", DESK, {"place": "vecchia"})                                          # e la vecchia può riprendersi il posto, anche senza codice
    assert c.rpc("sync", DESK, {"place": "vecchia"})["told"]


def test_the_code_lasts_as_long_as_the_desk_keeps_the_copy_fresh(c):
    moving(c)
    later(c, 29 * 1440)
    s = c.rpc("move", DESK, {"place": "vecchia", "days": 30})
    assert s["expires"] - s["now"] > 29.9 * 86400 and s["list"] == "elenco cifrato"
    s = c.rpc("move", DESK, {"place": "vecchia", "at": s["at"]})
    assert s["list"] is None and s["at"]                                                # l'elenco si manda solo a chi non ce l'ha: il traffico del progetto ha un tetto
    assert c.rpc("move", DESK, {"place": "vecchia", "at": s["at"] - 1})["list"] == "elenco cifrato"
    c.rpc("move", DESK, {"place": "vecchia", "off": True})
    assert c.rpc("move", DESK, {"place": "vecchia", "days": 30}) is None                # annullato è annullato: rinnovarlo non lo fa rinascere
    for op in ("have", "part", "copy", "give"):                                         # e una copia che era a metà non lascia pezzi che nessuno butterebbe
        refused(404, c.rpc, op, DESK, {"place": "vecchia", "parts": {"aa": b64(b"a")}, "ids": [], "list": "x", "to": "nuova"})
    assert c.sql("select count(*) from trading_desk.part") == "0"


def test_the_code_expires_and_leaves_nothing(c):
    moving(c)
    later(c, 31 * 1440)
    refused(401, c.rpc, "look", MOVE, {"place": "nuova"})
    c.sql("select trading_desk.watch()")
    assert c.sql("select (select count(*) from trading_desk.move) + (select count(*) from trading_desk.part)") == "0"


def test_the_new_machine_tells_how_it_is_going(c):
    moving(c)
    for k in range(70):
        c.rpc("say", MOVE, {"text": f"passo {k} " + "x" * 400})
    said = c.rpc("move", DESK, {"place": "vecchia"})["said"]
    assert len(said) == 60 and said[-1][1].startswith("passo 69 ") and len(said[-1][1]) == 300 and said[0][1].startswith("passo 10 ")
    assert c.rpc("look", MOVE, {"place": "vecchia", "said": True})["said"] == said and c.rpc("look", MOVE, {"place": "vecchia"})["said"] is None       # si segue anche dalla macchina che il posto non ce l'ha più


def test_the_copy_does_not_fill_the_project_next_door(c):
    """Sullo stesso database vive un altro progetto: se lo spazio sta finendo si rinuncia alla copia, non a lui."""
    moving(c)
    c.sql("create or replace function trading_desk.room() returns boolean language sql as 'select false'")
    try:
        refused(507, c.rpc, "part", DESK, {"place": "vecchia", "parts": {"dd": b64(b"d")}})
        assert c.rpc("have", DESK, {"place": "vecchia"}) == {"aa": 6, "bb": 6}
    finally:
        c.apply()
    assert c.sql("select trading_desk.room()") == "t"


def test_space_already_freed_counts_as_free(c):
    """Cancellare dei pezzi non rimpicciolisce il file del database: senza contarlo, un ponte pieno resterebbe chiuso per sempre."""
    moving(c)
    c.sql("insert into trading_desk.part select sha256(x::text::bytea), convert_to(repeat(md5(x::text), 32768), 'UTF8') from generate_series(1, 40) x")
    now = int(c.sql("select pg_database_size(current_database())"))
    body = c.sql("select pg_get_functiondef('trading_desk.room()'::regprocedure)")
    try:
        c.sql(body.replace("400000000", str(now - 10_000_000)))
        assert c.sql("select trading_desk.room()") == "f"
        refused(400, c.rpc, "drop", DESK, {"place": "vecchia"})                                      # senza dire cosa resta non si cancella niente
        assert c.rpc("drop", DESK, {"place": "vecchia", "keep": ["aa", "bb"]})["left"] == 0 and c.rpc("have", DESK, {"place": "vecchia"}) == {"aa": 6, "bb": 6}
        assert c.sql("select trading_desk.room()") == "t"
        c.sql(body.replace("400000000", str(now - 10_000_000)).replace("450000000", str(now - 10_000_000)))
        assert c.sql("select trading_desk.room()") == "f"                                            # ma oltre il tetto vero non si va mai, nemmeno così
    finally:
        c.apply()


# ---------------------------------------------------------------------- installazione
def test_the_file_can_be_applied_again(c):
    join(c)
    moving(c)
    c.rpc("sync", DESK, {"place": "vecchia", "docs": {"ora": "A"}})
    c.apply()
    assert c.rpc("view", IPHONE)["docs"]["ora"][1] == "A" and c.sql("select count(*) from cron.job") == "1"
    assert c.rpc("look", MOVE, {"place": "nuova"})["list"] == "elenco cifrato" and c.rpc("sync", DESK, {"place": "vecchia"})
    refused(401, c.rpc, "view", "x" * 43, {})
