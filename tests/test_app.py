"""Il sito, da telefono e da PC, in un browser vero, con il ponte vero (un PostgreSQL temporaneo) e il servizio vero: di finto ci sono solo i dati del desk e la consegna delle notifiche.

Servono Node, Playwright con il suo Chromium e PostgreSQL. Se mancano, queste prove si saltano dicendolo.
"""
import asyncio
import hashlib
import json
import math
import re
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest
from aiohttp import web

from desk.monitor import alerts, phone, push, server
from tests import cloud
from tests.cloud import Cloud
from tests.test_page import EVIL, Quiet
from tests.test_push import Browser

APP = Path(__file__).resolve().parents[1] / "app"
SECRET = push.b64(bytes(range(32)))
PROVE = ("abbina", "usato", "iphone", "incolla", "smemorato", "schermate", "nomi", "pc", "invita", "ostile", "grafico", "notifiche", "avviso", "rifiuto", "risveglio", "scollegata", "senza_rete", "aggiorna", "fermo", "ritira", "ferma_senza_rete", "ferma")
KIND = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".png": "image/png", ".webmanifest": "application/manifest+json", ".txt": "text/plain"}


def strategy(name: str, pnl: float, **k) -> dict:
    return {"name": name, "stage": "PROBATION", "mult": 0.5, "n": 0, "t": 0.0, "pnl": pnl, "unreal": pnl / 2, "fees": 40.46, "funding": 0.98, "rewards": 0.0, "turnover": 89_909.0,
            "fills": 85, "gross": 29_597.0, "disabled": None, "net_bps": -8.553, "evidence": EVIL, "maker": False} | k


def position(instrument: str, qty: float, mark: float, strategy: str = "momentum", unreal: float = 5.0) -> dict:
    return {"strategy": strategy, "instrument": instrument, "qty": qty, "avg": mark * 1.01, "mark": mark, "unreal": unreal, "notional": qty * mark, "opened": time.time() - 9000}


def status() -> dict:
    now = time.time()
    return {"name": "hyperliquid", "mode": "paper", "wall": now + 3600, "started": now - 7200, "equity": 74_996.16, "capital": 75_000.0, "day_pnl": -3.84, "peak": 75_357.7, "kill": None,
            "exposure": {"gross": 42_581.0, "heat": 1_308.0}, "strategies": [strategy("momentum", -1_176.89), strategy("sciame", 65.47, disabled="perdita del giorno"), strategy("carry", 0.0, fills=0, net_bps=None)],
            "positions": [position("BTC-USD-PERP.HYPERLIQUID", -0.05, 78_000.0), position("xyz:NVDA-USD-PERP.HYPERLIQUID", 10.0, 190.0, "sciame"), position(EVIL + ":YES.POLYMARKET", 100.0, 0.27)],
            "orders": 5, "counts": {"orders": 9, "fills": 4, "rejects": 0, "quotes": 1200, "trades": 300}, "errors": 0, "latency_ms": 340, "feed": 0.1, "denials": {"STALE_QUOTE": 6}, "journal": []}


class Bench:
    """Tutto quello che c'è fra il desk e il telefono, su porte libere, e i comandi con cui il browser racconta alla prova cosa deve succedere."""

    def __init__(self, d: Path) -> None:
        self.d, self.c, self.me, self.sent, self.version, self.on, self.oops = d, Cloud(), Browser("https://fcm.googleapis.com/fcm/send/prova"), [], 1, True, []
        self.node = status()
        (d / "state").mkdir()
        (d / "journal").mkdir()
        self.write()
        now = time.time()
        with (d / "state/h.jsonl").open("w") as f:
            for i in range(720):                             # sei ore, con mezz'ora di buco
                if not 300 < i < 360:
                    f.write(json.dumps([now - 21_600 + 30 * i, 75_000 + 90 * math.sin(i / 60), 75_000.0, {"momentum": 60 * math.sin(i / 50), "sciame": 30 * math.cos(i / 70)}]) + "\n")
        fill = {"kind": "fill", "strategy": "momentum", "instrument": "SOL-USD-PERP.HYPERLIQUID", "side": 1, "qty": 2.0, "px": 150.0, "fee": 0.05, "reason": "eseguito"}
        rows = [{"ts": now - 400 + i, **fill} for i in range(3)] + [{"ts": now - 60, "kind": "signal", "strategy": "momentum", "instrument": EVIL, "reason": EVIL},
                                                                    {"ts": now - 30, "kind": "order", "strategy": "momentum", "instrument": "BTC-USD-PERP.HYPERLIQUID", "side": -1, "qty": 0.05, "px": 78_000.0, "reason": "il trend è negativo"}]
        (d / "journal" / f"hl-{time.strftime('%Y%m%d', time.gmtime(now))}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        (d / "alerts.log").write_text(time.strftime("%F %TZ", time.gmtime(now - 300)) + " [ATTENZIONE] il desk è rimasto fermo 27 minuti\n")

    def write(self, **k) -> None:
        f = self.d / "state/status-hl.json"
        self.node |= k
        f.with_suffix(".tmp").write_text(json.dumps(self.node))
        f.with_suffix(".tmp").rename(f)

    async def up(self) -> str:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            home = s.getsockname()[1]                        # la dashboard risponde solo a chi la chiama col suo indirizzo: la porta va decisa prima
        self.runs, urls = [], []
        for port, a in ((0, self.c.web()), (home, server.app(home)), (0, self.files())):
            r = web.AppRunner(a, access_log=None)
            await r.setup()
            await web.TCPSite(r, "127.0.0.1", port).start()
            self.runs.append(r)
            urls.append("http://127.0.0.1:%d" % r.addresses[0][1])
        self.bridge = urls[0]
        env = self.d / ".env"
        env.write_text(f"DESK_CLOUD_SECRET={SECRET}\n")
        self.c.sql(phone.prepare(self.bridge, "sb_publishable_prova", env))
        alerts.os.environ["DESK_APP_URL"] = urls[2] + "/"
        self.p = phone.Phone(phone.Bridge(self.bridge, "sb_publishable_prova", SECRET), alerts.Alerts(), self.d, home)
        self.task = asyncio.ensure_future(self.loop())
        return urls[2] + "/"

    async def loop(self) -> None:
        while True:
            if self.on:
                try:
                    await self.p.cycle()
                except Exception as e:                       # si vede nella prova, non si perde
                    self.oops.append(f"{type(e).__name__}: {e}")
            await asyncio.sleep(0.3)

    async def down(self) -> None:
        self.task.cancel()
        for r in self.runs:
            await r.cleanup()
        self.c.close()

    def files(self) -> web.Application:
        async def page(req):
            f = (APP / (req.match_info["f"] or "index.html")).resolve()
            if APP not in f.parents or not f.is_file():
                raise web.HTTPNotFound
            b = f.read_bytes()
            if f.name == "index.html":                       # l'unica differenza dall'app vera: l'indirizzo del ponte ammesso
                assert b.count(b"https://*.supabase.co") == 1
                b = b.replace(b"https://*.supabase.co", self.bridge.encode())
            if f.name == "sw.js":
                b = re.sub(rb"const V = '.*?'", f"const V = 'desk-{self.version}'".encode(), b)
            return web.Response(body=b, content_type=KIND[f.suffix], headers={"Cache-Control": "no-cache"})

        async def order(req):
            return web.json_response(await getattr(self, "do_" + req.match_info["what"])(**(await req.json())))
        a = web.Application()
        a.add_routes([web.post("/_prova/{what}", order), web.get("/{f:.*}", page)])
        return a

    # quello che il browser può chiedere alla prova
    async def do_invito(self):
        return await phone.invite(self.p.b)

    async def do_nodo(self, **k):
        self.write(**k)
        self.p.sent.pop("ora", None)

    async def do_posizioni(self, quali: list | None = None):
        await self.do_nodo(positions=[position(i, 10.0, 100.0 + k) for k, i in enumerate(quali)] if quali else status()["positions"])

    async def do_desk(self, acceso: bool, tace_da: int = 0):
        self.on = acceso
        await asyncio.sleep(0.4)                             # il giro in corso finisce
        if tace_da:
            await asyncio.to_thread(self.c.sql, f"update trading_desk.desk set beat = now() - interval '{int(tace_da)} seconds'")

    async def do_sql(self, q: str):
        return await asyncio.to_thread(self.c.sql, q)

    async def do_blocco(self):
        f = self.d / "KILL"
        return f.read_text() if f.exists() else None

    async def do_iscrizione(self):
        return self.me.sub

    async def do_consegnate(self):
        return [self.me.open(r["body"]) for r in self.sent]

    async def do_messaggio(self):
        return push.message("Segue la tendenza: ferma", "perdita del giorno", alerts.app("avvisi"), badge=3).decode()

    async def do_versione(self):
        self.version += 1


@pytest.fixture(scope="module")
def esiti(tmp_path_factory, request):
    scelte = [n for n in PROVE if any(getattr(i, "callspec", None) and i.callspec.params.get("nome") == n for i in request.session.items)]      # con -k si lanciano solo quelle
    node = shutil.which("node")
    if not node or subprocess.run([node, "-e", "require('playwright')"], capture_output=True).returncode:
        pytest.skip("servono Node e Playwright per provare l'app in un browser")
    if cloud.BIN is None:
        pytest.skip("serve PostgreSQL per provare il ponte (apt install postgresql)")
    d = tmp_path_factory.mktemp("var")
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    with pytest.MonkeyPatch.context() as mp:
        for k, v in {"VAR": d, "STATE": d / "state", "HIST": d / "state/h.jsonl", "Alerts": Quiet}.items():
            mp.setattr(server, k, v)
        for k, v in {"PHONES": d / "state/phones.json", "LOG": d / "alerts.log", "load_env": lambda: None}.items():
            mp.setattr(alerts, k, v)
        for k in ("TELEGRAM_BOT_TOKEN", "DISCORD_WEBHOOK_URL"):
            mp.delenv(k, raising=False)
        mp.setenv("DESK_CLOUD_SECRET", SECRET)
        mp.setenv("DESK_APP_URL", "")
        x = Bench(d)
        mp.setattr(push, "deliver", lambda r: x.sent.append(r) or 201)
        try:
            url = asyncio.run_coroutine_threadsafe(x.up(), loop).result(20)
            p = subprocess.run([node, str(Path(__file__).with_name("app.cjs")), url, x.bridge, ",".join(scelte)], capture_output=True, text=True, timeout=240)
        finally:
            asyncio.run_coroutine_threadsafe(x.down(), loop).result(20)
            loop.call_soon_threadsafe(loop.stop)
    assert p.returncode == 0, p.stderr[-2000:]
    out = {r["nome"]: r["errore"] for r in map(json.loads, p.stdout.splitlines())}
    assert set(out) == set(scelte)                            # nessuna prova sparisce in silenzio
    assert x.oops == []
    return out


@pytest.mark.parametrize("nome", PROVE)
def test_app(esiti, nome):
    assert esiti[nome] is None, esiti[nome]


def test_the_app_online_is_built_from_these_sources():
    """L'impronta scritta in app/ è quella dei sorgenti in web/: chi li cambia deve ricostruire (cd web && npm run build)."""
    web_, h = APP.parent / "web", hashlib.sha256()
    files = {"build.mjs", "package-lock.json"} | {f.relative_to(web_).as_posix() for f in (web_ / "src").rglob("*") if f.is_file()}
    for f in sorted(files, key=lambda x: x.encode("utf-16-be")):
        h.update(f.encode() + b"\0" + (web_ / f).read_bytes() + b"\0")
    for f in ("app.js", "app.css"):
        assert f"({h.hexdigest()[:16]})" in (APP / f).read_text()[:200], f"{f} non viene da questi sorgenti: cd web && npm run build"


def test_every_strategy_is_explained_in_plain_words():
    from desk.monitor import names
    t = (APP.parent / "web/src/core/plain.ts").read_text()
    about, guards = t[t.index("export const ABOUT"):t.index("const PART")], t[t.index("export const GUARDS"):t.index("export type Calm")]
    assert set(re.findall(r"^  (\w+): \{ line:", about, re.M)) == set(names.STRATEGIES) and set(re.findall(r"^  '([^']+)': \{", guards, re.M)) == set(names.LIMITS)


def test_the_two_manifests_differ_only_where_they_must():
    a, b = (json.loads((APP / f"manifest{x}.webmanifest").read_text()) for x in ("", "-altri"))
    assert "start_url" not in a and b == a | {"start_url": "./"}


def test_publishing_sends_the_app_and_nothing_else(tmp_path):
    far, here = tmp_path / "lontano.git", tmp_path / "desk"
    git = lambda *a, at=far: subprocess.run(["git", *a], cwd=at, check=True, capture_output=True, text=True).stdout.strip()
    publish = lambda *a: subprocess.run(["scripts/publish_app.sh", *a], cwd=here, check=True, capture_output=True, text=True).stdout
    far.mkdir()
    git("init", "-q", "--bare")
    (here / "scripts").mkdir(parents=True)
    shutil.copytree(APP, here / "app")
    shutil.copy(APP.parent / "scripts/publish_app.sh", here / "scripts")
    (here / ".env").write_text("DESK_CLOUD_SECRET=non deve uscire")
    for a in (("init", "-q"), ("config", "user.name", "prova"), ("config", "user.email", "prova@example.com"), ("remote", "add", "origin", str(far))):
        git(*a, at=here)
    assert "da pubblicare" in publish("prova") and git("branch", "--list") == ""
    assert "pubblicata" in publish()
    sent = {f.relative_to(APP).as_posix() for f in APP.rglob("*") if f.is_file()}
    assert set(git("ls-tree", "-r", "--name-only", "gh-pages").splitlines()) == sent | {".nojekyll"}
    first, v = git("rev-parse", "gh-pages"), lambda: re.search(r"const V = '(desk-[0-9a-f]{12})'", git("show", "gh-pages:sw.js"))[1]
    was = v()
    assert "già in linea" in publish() and git("rev-parse", "gh-pages") == first      # senza novità non si disturba nessuno
    with (here / "app/app.css").open("a") as f:
        f.write("/* */")
    publish()
    assert v() != was and git("rev-parse", "gh-pages^") == first                     # file cambiato: versione nuova, e i telefoni la scaricano
