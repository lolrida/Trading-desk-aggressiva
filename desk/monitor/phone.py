"""L'app sul telefono: le porta i dati del desk attraverso il ponte in cloud (cloud/ponte.sql) e ne riceve il comando di fermarsi.

    python -m desk.monitor.phone

È un processo a parte: se cade, o se manca la rete, nodi, dashboard e controllore non se ne accorgono.
I dati li chiede alla dashboard locale, così telefono e PC mostrano gli stessi numeri. Escono cifrati: sul ponte non li può leggere nessuno.
Dal telefono il desk si può soltanto fermare. Il riarmo resta sul terminale, e nessun comando può mandare ordini.
"""
from __future__ import annotations

import asyncio
import base64
import calendar
import gzip
import hashlib
import json
import os
import re
import signal
import sys
import time
from collections import deque
from pathlib import Path

import aiohttp
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from ..core.env import ENV, dotenv
from ..core.journal import Tail
from ..data.net import PROXY, ssl_ctx
from ..ops import place
from . import alerts, markets, names, push
from .alerts import Alerts, app

VAR = Path(__file__).resolve().parents[2] / "var"
NEEDS = ("DESK_CLOUD_URL", "DESK_CLOUD_KEY", "DESK_CLOUD_SECRET")
FAST, SLOW = 2.5, 5.0                                        # secondi fra due giri: con un telefono che guarda, e senza
PLAN = {"ora": (2, 60), "avvisi": (2, 60), "registro": (8, 120), "grafico": (60, 300), "ricerca": (60, 900), "nomi": (3600, 3600)}      # ogni quanto si rimanda ciascun documento, se è cambiato
RANGES = (1, 6, 24, 168)                                     # ore dei grafici
WILL = 6 * 3600                                              # ogni quanto si rinnova l'avviso di silenzio lasciato sul ponte: la firma vale un giorno
SHARE = {"operazioni": 160, "quotazioni": 60, "rischio": 90, "segnali": 90, "mercati": 60, "sistema": 50, "routine": 30}       # voci del registro tenute per gruppo
TICKETS = 5                                                  # per quanti dispositivi vale un invito. Sull'iPhone Safari e l'icona sulla schermata Home non si parlano: contano come due
TEST = ("Funziona", "Le notifiche del desk arrivano su questo dispositivo.")
FIELDS = ("ts", "kind", "strategy", "instrument", "reason", "side", "qty", "px", "fee", "maker", "order", "code", "net", "bps", "usd", "paid", "old", "new", "stage", "intent", "equity", "positions")


class Refused(Exception):
    """Il ponte ha risposto di no."""

    def __init__(self, status: int, why: str) -> None:
        super().__init__(f"{status} {why}")
        self.status = status


def box(key: bytes, name: str, raw: bytes) -> str:
    """AES-256-GCM. Il nome fa parte della cifratura: un documento non si può spacciare per un altro."""
    iv = os.urandom(12)
    return base64.b64encode(iv + AESGCM(key).encrypt(iv, raw, name.encode())).decode()


def ref(url: str) -> str:
    """L'indirizzo del ponte dentro un codice: di un progetto Supabase basta il nome."""
    m = re.fullmatch(r"https://([a-z0-9]+)\.supabase\.co", url)
    return m[1] if m else "~" + push.b64(url.encode())


async def rpc(url: str, key: str, token: str, op: str, body: dict, most: float = 12) -> dict:
    """Una chiamata alla porta del ponte."""
    proxy = None if url.startswith("http://127.0.0.1") else PROXY
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=most), connector=aiohttp.TCPConnector(ssl=ssl_ctx())) as s, \
            s.post(f"{url}/rest/v1/rpc/trading_desk", json={"op": op, "token": token, "body": body}, headers={"apikey": key}, proxy=proxy) as r:
        t = await r.text()
        if r.status >= 300:
            try:
                t = json.loads(t)["message"]
            except (ValueError, KeyError, TypeError):
                t = "risposta non riconosciuta"
            raise Refused(r.status, t)
        return json.loads(t)


class Bridge:
    """Le chiamate all'unica porta del ponte. Il segreto non esce mai: il gettone e la chiave dei dati ne sono ricavati."""

    def __init__(self, url: str, key: str, secret: str) -> None:
        self.url, self.key, self.secret = url.rstrip("/"), key, secret
        self.token, self.data = push.b64(push.derive(secret, "gettone")), push.derive(secret, "dati")

    def seal(self, name: str, raw: bytes) -> str:
        return box(self.data, name, gzip.compress(raw, 6))

    async def call(self, op: str, body: dict, most: float = 12) -> dict:
        return await rpc(self.url, self.key, self.token, op, body, most)

    def link(self, code: str) -> str:
        """Quello che serve a un dispositivo per collegarsi: indirizzo e codice. Usato o scaduto il codice, il link non apre più niente."""
        return f"{app()}?c=" + ".".join((ref(self.url), self.key, code))


# ---------------------------------------------------------------------- documenti
def trim(x):
    """Meno cifre di quante ne servono a schermo non si perdono; diciotto pesano e basta."""
    if isinstance(x, float):
        return round(x, 1) if abs(x) >= 1e9 else float(f"{x:.8g}")
    if isinstance(x, dict):
        return {k: trim(v) for k, v in x.items()}
    return [trim(v) for v in x] if isinstance(x, list | tuple) else x


def overview(s: dict) -> dict:
    return trim({k: s.get(k) for k in ("ts", "equity", "capital", "day_pnl", "kill", "asked", "limits", "nodes", "strategies", "positions", "rewards", "channels")}
                | {"services": (s.get("services") or {}).get("services", [])})


def thin(rows: list, n: int = 240) -> list:
    """Al massimo n punti, scelti dove la linea piega di più (LTTB): prenderne uno ogni tanto nasconderebbe proprio i crolli."""
    if len(rows) <= n:
        return rows
    step, out, a = (len(rows) - 2) / (n - 2), [rows[0]], rows[0]
    for i in range(n - 2):
        here, nxt = rows[int(i * step) + 1:int((i + 1) * step) + 1], rows[int((i + 1) * step) + 1:int((i + 2) * step) + 1] or rows[-1:]
        t, e = sum(r[0] for r in nxt) / len(nxt), sum(r[1] for r in nxt) / len(nxt)
        a = max(here, key=lambda r: abs((a[0] - t) * (r[1] - a[1]) - (a[0] - r[0]) * (e - a[1])))
        out.append(a)
    return [*out, rows[-1]]


def curve(rows: list) -> dict | None:
    rows = thin(rows)
    if len(rows) < 2:
        return None
    ks = [k for k in names.STRATEGIES if any(r[3].get(k) for r in rows)]
    return {"t0": round(rows[0][0]), "t": [round(r[0] - rows[0][0]) for r in rows], "e": [round(r[1], 2) for r in rows], "s": {k: [r[3].get(k) for r in rows] for k in ks}}


def group(e: dict) -> str:
    k = e["kind"]
    if k == "cancel" or k == "order" and e.get("order") == "maker" or k == "signal" and e.get("weights") == {}:      # anche chi ricalcola e resta fermo, ogni pochi minuti
        return "routine"
    if k in ("order", "fill", "episode", "settle", "convert", "income"):
        return "quotazioni" if e.get("strategy") in names.MAKERS else "operazioni"
    if k in ("KILL", "risk_deny", "strategy_stop", "flatten", "reject", "error", "orphan", "brake"):
        return "rischio"
    if k in ("signal", "stale_signal", "allocator", "alpha_start", "universe", "missing_instruments"):
        return "segnali"
    return "mercati" if k in ("market_in", "market_out", "jump", "nervous") else "sistema"


class Log:
    """Le decisioni recenti, un tanto per gruppo: le quote passive sono decine di migliaia e coprirebbero il resto."""

    def __init__(self, tail: Tail) -> None:
        self.tail = tail
        self.ring = {g: deque(maxlen=n) for g, n in SHARE.items()}
        self.fresh: list[dict] = []
        self.read()
        self.fresh.clear()                                   # quello che è successo prima di partire non è una notizia

    def read(self) -> None:
        for node, line in self.tail.lines(24_000_000):
            try:
                e = json.loads(line)
                e["node"], e["kind"] = node, str(e["kind"])
                self.ring[group(e)].append(e)
            except (ValueError, KeyError, TypeError):        # una riga troncata non ferma le altre
                continue
            if e["kind"] in ("fill", "episode"):
                self.fresh.append(e)

    def doc(self) -> list[dict]:
        out = [{k: e[k] for k in FIELDS if e.get(k) is not None} | {"g": g, "node": e["node"]} for g, r in self.ring.items() for e in r]
        return trim(sorted(out, key=lambda e: -e["ts"]))


class Trades:
    """Le operazioni delle strategie direzionali. Un ribilanciamento sono quaranta eseguiti in pochi secondi: una notifica, non quaranta."""

    QUIET, MOST = 20.0, 90.0                                 # si aspetta che finiscano di arrivare, ma non oltre

    def __init__(self) -> None:
        self.open: dict[str, dict] = {}

    def add(self, e: dict, now: float) -> None:
        if e.get("strategy") in names.MAKERS:
            return
        g = self.open.setdefault(e.get("strategy") or "", {"first": now, "last": now, "n": 0, "usd": {}, "net": {}})
        g["last"], i = now, names.instrument(e.get("instrument", ""))
        if e["kind"] == "fill":
            g["n"] += 1
            g["usd"][i] = g["usd"].get(i, 0.0) + e["side"] * e["qty"] * e["px"]
        else:
            g["net"][i] = g["net"].get(i, 0.0) + e["net"]

    def ready(self, now: float) -> list[tuple[str, str]]:
        """(titolo, testo) dei gruppi che si sono conclusi."""
        def some(xs, f):
            xs = sorted(xs, key=lambda x: -abs(x[1]))
            return ", ".join(f"{i} {f(v)}" for i, v in xs[:5]) + (f" e altri {len(xs) - 5}" if len(xs) > 5 else "")
        out = []
        for s, g in list(self.open.items()):
            if now - g["last"] < self.QUIET and now - g["first"] < self.MOST:
                continue
            del self.open[s]
            buy, sell = [x for x in g["usd"].items() if x[1] >= 0.5], [x for x in g["usd"].items() if x[1] <= -0.5]
            t = [f"{w}: {some(xs, lambda v: names.usd(abs(v)))}" for w, xs in (("Comprati", buy), ("Venduti", sell)) if xs]
            if g["net"]:
                t.append("Chiuse: " + some(g["net"].items(), lambda v: names.usd(v, 2, True)))
            if t:
                out.append((f"{names.strategy(s)}: {g['n']} operazion{'e' if g['n'] == 1 else 'i'}", "\n".join(t)))
        return out


def notices(n: int = 120) -> list[list]:
    """[ora, livello, testo] degli ultimi avvisi, il più recente per primo. Un testo può occupare più righe."""
    out: list[list] = []
    try:
        with alerts.LOG.open("rb") as f:
            f.seek(max(0, f.seek(0, 2) - 80_000))
            text = f.read().decode(errors="replace")
    except OSError:
        return out
    for s in text.splitlines():
        if m := re.match(r"(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d)Z \[(\w+)\] (.*)", s):
            out.append([calendar.timegm(time.strptime(f"{m[1]} {m[2]}", "%Y-%m-%d %H:%M:%S")), m[3], m[4]])
        elif out:
            out[-1][2] += "\n" + s
    return out[::-1][:n]


# ---------------------------------------------------------------------- il collegamento
class Phone:
    def __init__(self, bridge: Bridge, al: Alerts, var: Path | None = None, port: int | None = None) -> None:
        self.b, self.al, self.var = bridge, al, (var := var or VAR)
        self.home = f"http://127.0.0.1:{port or os.environ.get('DESK_PORT', 8787)}"
        self.log, self.trades = Log(Tail(var / "journal", back=6_000_000)), Trades()
        self.sent: dict[str, tuple[float, str]] = {}         # documento: (quando è partito, impronta)
        self.phones: list[dict] = []
        self.known = remembered()                            # chi era già collegato: gli altri si annunciano
        self.rev, self.watch, self.wills_at = None, False, 0.0
        self.taken: dict[str, None] = {}                     # comandi eseguiti, da confermare al ponte
        self.dead: set[str] = set()                          # indirizzi scaduti, da togliere dal ponte
        self.state: dict | None = None
        self.tick = self.born = time.time()
        self.asked = False                                   # una macchina nuova aspetta che il desk le si consegni
        self.stay = float(os.environ.get("DESK_STAY") or 0)  # l'ultima consegna è fallita: fino a quest'ora non si riprova
        self.gap = 0.0                                       # la pausa più lunga fra due giri: se è grande, a dormire era la macchina e non la rete

    async def local(self, path: str):
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as s, s.get(self.home + path) as r:
            r.raise_for_status()
            return await r.json()

    async def make(self, name: str):
        if name == "ora":
            self.state = await self.local("/api/state")
            return overview(self.state)
        if name == "grafico":
            return {str(h): curve(await self.local(f"/api/history?h={h}")) for h in RANGES} | {"giorni": await self.local("/api/days")}
        if name == "ricerca":
            return trim({k: self.state.get(k) for k in ("factory", "swarm", "ideas")}) if self.state else None
        if name == "registro":
            return self.log.doc()
        if name == "avvisi":
            return notices()
        return {k.lower(): getattr(names, k) for k in ("STRATEGIES", "AGENTS", "KINDS", "VERDICTS", "STAGES", "FACTORY", "TOPICS", "SERVICES", "LIMITS", "CODES")} | {"markets": markets.MARKETS}

    async def docs(self, now: float) -> dict[str, tuple[str, str]]:
        """{documento: (impronta, cifrato)} di ciò che va rimandato adesso. Uno che non si riesce a preparare non ferma gli altri, e soprattutto non ferma i comandi."""
        out = {}
        for name, every in PLAN.items():
            at, old = self.sent.get(name, (0.0, ""))
            if now - at < every[0 if self.watch else 1]:
                continue
            try:
                x = await self.make(name)
            except (aiohttp.ClientError, TimeoutError, OSError, ValueError, KeyError, TypeError) as e:
                print(f"{time.strftime('%F %T')} documento «{name}» saltato: {type(e).__name__}", flush=True)
                continue
            if x is None:
                continue
            raw = json.dumps(x, ensure_ascii=False, separators=(",", ":")).encode()
            h = hashlib.sha256(raw).hexdigest()
            if h == old:
                self.sent[name] = now, h
            else:
                out[name] = h, self.b.seal(name, raw)
        return out

    def wills(self, now: float) -> list[dict]:
        """«Il desk non dà segni di vita», già cifrato e firmato per ogni telefono: se il desk muore, lo spedisce il ponte. Lui non potrebbe scriverlo da sé, non ha le chiavi."""
        out = []
        for p in self.phones:
            if p["sub"] and p["prefs"].get("silenzio", True):
                text = push.message("Il desk non dà segni di vita", "Da qualche minuto non arrivano più dati. Finché non riparte, stop e kill-switch non possono agire.", app("oggi"), badge=1)
                try:
                    q = push.request(p["sub"], text, push.key(self.b.secret), now, urgent=True, valid=23.5 * 3600)
                except (ValueError, KeyError, TypeError):    # iscrizione malformata: quel telefono non avrà l'avviso, gli altri sì
                    continue
                out.append({"phone": p["id"], "url": q["url"], "headers": q["headers"], "body": base64.b64encode(q["body"]).decode(), "expires": q["expires"]})
        return out

    async def cycle(self) -> float:
        """Un giro: manda ciò che è cambiato, riceve i comandi, li esegue. Torna i secondi da aspettare."""
        now = time.time()
        self.gap, self.tick = max(self.gap, now - self.tick), now
        self.log.read()
        for e in self.log.fresh:
            self.trades.add(e, now)
        self.log.fresh.clear()
        for title, text in self.trades.ready(now):
            self.al.send(text, topic="operazioni", title=title, dedup=0, wide=False)

        docs = await self.docs(now)
        body: dict = {"place": place.here(self.var), "rev": self.rev, "push": push.public(push.key(self.b.secret)), "docs": {k: v[1] for k, v in docs.items()}, "taken": list(self.taken)}
        self.dead |= alerts.expired()
        if gone := [p["sub"]["endpoint"] for p in self.phones if p["sub"] and alerts.mark(p) in self.dead]:
            body["gone"] = gone                              # così il telefono, alla prossima apertura, se ne fa dare uno nuovo
        if now - self.wills_at > WILL:
            body["wills"] = self.wills(now)
        r = await self.b.call("sync", body)
        self.sent |= {k: (now, v[0]) for k, v in docs.items()}
        if "wills" in body:
            self.wills_at = now
        for k in body["taken"]:
            self.taken.pop(k, None)
        self.asked = bool(r.get("asked")) and now > self.stay and (self.var / "state/move.json").exists()
        self.obey(r, set(body["taken"]), self.landed())
        self.gap = 0.0
        return 0.0 if self.taken else FAST if self.watch else SLOW

    def landed(self) -> bool:
        """La prima volta che il desk parla dalla macchina su cui si è spostato, lo dice."""
        f = self.var / "state/arrived.json"
        x = place.read(f)
        if not x or x.get("told"):
            return False
        place.write(f, x | {"told": True})
        self.al.send("Da adesso gira sulla macchina nuova, con le stesse posizioni e la stessa storia." if x["how"] == "consegna" else
                     f"La macchina di prima non rispondeva: è ripartito su quella nuova dall'ultima copia, delle {time.strftime('%H:%M del %d/%m', time.gmtime(x['at']))} UTC.",
                     topic="silenzio", title="Il desk si è spostato", dedup=0)
        return True

    def obey(self, r: dict, done: set[str], new: bool = False) -> None:
        if r["phones"] is not None:                          # un dispositivo in più, in meno o con altre scelte
            for p in r["phones"] if self.known is not None else []:
                if p["id"] not in self.known:                # l'invito vale più volte: se lo usa qualcun altro, si deve sapere
                    self.al.send(f"Si è collegato al desk: {p['name']}. Se non lo riconosci, scollegalo dalle Impostazioni dell'app.", topic="emergenze", title="Dispositivo nuovo", dedup=0)
            self.known = {p["id"] for p in r["phones"]}
            self.phones, self.rev, self.wills_at = r["phones"], r["rev"], 0.0
        if self.watch != r["watch"]:
            self.watch = r["watch"]
        self.save(r["seen"], force=r["phones"] is not None)
        if r["told"] and not new:
            t, awake = names.span(r["now"] - r["beat"]), self.born < r["beat"] and self.gap < 90
            self.al.send(f"Per {t} è mancato solo il collegamento: il desk ha continuato a lavorare." if awake else f"È rimasto fermo {t}. In quel tempo stop e kill-switch non potevano agire.",
                         topic="silenzio", title="Il desk è di nuovo raggiungibile" if awake else "Il desk è tornato in funzione", dedup=0, wide=False)
        for c in r["commands"]:
            i = str(c["id"])
            if i in done or i in self.taken:
                continue
            if c["kind"] == "stop":
                try:
                    (self.var / "KILL").write_text(f"dal telefono ({c['name']})")
                except OSError as e:                         # non si conferma: il telefono continua a dire che il blocco non è arrivato
                    self.al.send(f"NON sono riuscito a chiedere il blocco arrivato dal telefono ({type(e).__name__}). Fermalo dal terminale: python -m desk kill", "ERRORE", title="Blocco non riuscito")
                    continue
                self.al.send(f"Blocco chiesto dal telefono ({c['name']}): chiudo tutto.", "KILL", dedup=0, topic="servizio")      # sul telefono lo conferma il controllore, a blocco avvenuto
            else:
                self.test(c["phone"])
            self.taken[i] = None

    def test(self, phone: str | None) -> None:
        for p in self.phones:
            if p["id"] == phone and p["sub"]:
                self.al.to(p, *TEST)

    def save(self, seen: dict[str, float], force: bool = False) -> None:
        """Il file che leggono gli altri processi quando hanno qualcosa da dire. Si riscrive solo se cambia davvero qualcosa."""
        for p in self.phones:
            t = seen.get(p["id"], 0.0)
            force |= abs(t - p.get("seen", 0.0)) > 20
            p["seen"] = t if force else p.get("seen", 0.0)
        if force:
            f = alerts.PHONES.with_suffix(".tmp")
            f.touch(mode=0o600)
            f.write_text(json.dumps(self.phones))
            os.replace(f, alerts.PHONES)


def remembered() -> set[str] | None:
    """I dispositivi collegati l'ultima volta che il desk ha guardato. None se non ha mai guardato."""
    try:
        return {p["id"] for p in json.loads(alerts.PHONES.read_text())}
    except (OSError, ValueError, KeyError, TypeError):
        return None


# ---------------------------------------------------------------------- comandi da terminale
def bridge(env: Path | None = None) -> Bridge | None:
    e = dotenv(env, NEEDS)
    return Bridge(*(e[k] for k in NEEDS)) if all(k in e for k in NEEDS) else None


def ticket(n: int) -> str:
    """Il nome dell'ennesimo biglietto di un invito. app.js li prova in quest'ordine, finché ne trova uno buono."""
    return f"codice {n}" if n else "codice"


async def invite(b: Bridge, ttl: int = 3600) -> str:
    """Il link da aprire sul telefono. Fa entrare TICKETS dispositivi, e scade.

    Il codice non passa mai dal ponte: a lui arrivano i biglietti che se ne ricavano, buoni una volta ciascuno, e la chiave dei dati chiusa in una busta che non può aprire."""
    code = push.b64(os.urandom(16))
    env = box(push.derive(code, "busta"), "chiave", b.data)
    for n in range(TICKETS):
        seek = push.b64(push.derive(code, ticket(n)))
        await b.call("code", {"hash": hashlib.sha256(seek.encode()).hexdigest(), "ttl": ttl, "box": env})
    return b.link(code)


def prepare(url: str, key: str, env: Path) -> str:
    """Scrive in .env l'indirizzo del ponte e un segreto nuovo. Torna la riga SQL che fa riconoscere questo desk: contiene solo un'impronta."""
    old = env.read_text() if env.exists() else ""
    secret = dotenv(env, ("DESK_CLOUD_SECRET",)).get("DESK_CLOUD_SECRET") or push.b64(os.urandom(32))
    lines = [x for x in old.splitlines() if x.partition("=")[0].strip() not in NEEDS]
    env.touch(mode=0o600)
    env.chmod(0o600)
    env.write_text("\n".join([*lines, *(f"{k}={v}" for k, v in zip(NEEDS, (url.rstrip("/"), key, secret)))]) + "\n")
    h = hashlib.sha256(Bridge(url, key, secret).token.encode()).hexdigest()
    return f"insert into trading_desk.desk (hash) values ('\\x{h}') on conflict (one) do update set hash = excluded.hash, place = null;"


def command(setup: list[str] | None, show: bool, drop: str | None, test: bool) -> int:
    """python -m desk telefono"""
    if setup:
        if not re.fullmatch(r"https://[a-z0-9.-]+", setup[0].rstrip("/")) or not setup[1].startswith(("sb_publishable_", "eyJ")):
            print("servono l'indirizzo del progetto (https://….supabase.co) e la sua chiave pubblicabile, che comincia con sb_publishable_. Mai quella segreta")
            return 1
        line = prepare(*setup, ENV)
        print(f"Fatto: indirizzo e segreto sono in .env. Restano due incollate nel SQL Editor del progetto:\n\n1. tutto il file cloud/ponte.sql\n2. questa riga, che contiene solo un'impronta:\n\n{line}\n\nPoi: python -m desk telefono")
        return 0
    b = bridge()
    if b is None:
        print("Il desk non è ancora collegato al ponte in cloud: python -m desk telefono --prepara INDIRIZZO CHIAVE (vedi README, «L'app sul telefono»)")
        return 2
    try:
        return asyncio.run(_command(b, show, drop, test))
    except (aiohttp.ClientError, TimeoutError, OSError, Refused) as e:
        print(f"il ponte non risponde: {e if isinstance(e, Refused) else type(e).__name__}")
        return 1


async def _command(b: Bridge, show: bool, drop: str | None, test: bool) -> int:
    if not (show or drop or test):
        link = await invite(b)
        import segno
        segno.make(link, error="l").terminal(compact=True, border=2)
        print(f"\n{link}\n\nInquadra il codice con la fotocamera dell'iPhone, o apri il link in Safari. Vale per {TICKETS} dispositivi e scade fra un'ora.")
        return 0
    ps = await b.call("phones", {})
    if show:
        for p in ps:
            print(f"{p['name']:24s} notifiche {'accese' if p['sub'] else 'spente'}, visto {time.strftime('%d/%m alle %H:%M', time.localtime(p['seen']))}   {p['id'][:8]}")
        print(f"{len(ps)} dispositiv{'o' if len(ps) == 1 else 'i'}")
        return 0
    if test:
        al, on = Alerts(), [p for p in ps if p["sub"]]
        for p in on:
            al.to(p, *TEST).join()
        print(f"mandata a {len(on)} dispositiv{'o' if len(on) == 1 else 'i'}" if on else "nessun dispositivo ha acceso le notifiche: si accendono dall'app, negli Avvisi")
        return 0 if on else 1
    hit = [p for p in ps if p["name"].lower() == drop.lower() or p["id"].startswith(drop.lower())]
    if len(hit) != 1:
        print("nessun dispositivo con quel nome" if not hit else "più dispositivi con quel nome: usa le otto cifre che vedi con --elenco")
        return 1
    await b.call("forget", {"id": hit[0]["id"]})
    print(f"{hit[0]['name']} scollegato: non vede più niente e non può comandare niente")
    return 0


async def run() -> int:
    b = bridge()
    if b is None:
        print("mancano le chiavi del ponte: vedi README, «L'app sul telefono»")
        return 2
    p, stop, fails, code = Phone(b, Alerts()), asyncio.Event(), 0, 0
    for s in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(s, stop.set)
    while not stop.is_set():
        try:
            wait = await p.cycle()
            if fails:
                print(f"{time.strftime('%F %T')} di nuovo collegato dopo {fails} tentativi", flush=True)
            fails = 0
            if p.asked:
                print(f"{time.strftime('%F %T')} una macchina nuova è pronta: il desk si ferma e le si consegna", flush=True)
                code = place.GIVE
                break
        except (aiohttp.ClientError, TimeoutError, OSError, Refused, ValueError) as e:
            fails += 1
            wait = min(30.0, 2.0 ** min(fails, 5))
            if fails in (1, 10) or fails % 100 == 0:         # mai l'indirizzo né il gettone
                print(f"{time.strftime('%F %T')} il ponte non risponde ({type(e).__name__}{f' {e}' if isinstance(e, Refused) else ''}), tentativo {fails}", flush=True)
            if isinstance(e, Refused) and e.status == 401:
                return 3                                     # gettone rifiutato: il supervisore riprova dopo un'ora, o appena cambia .env
            if isinstance(e, Refused) and e.status == 409:
                return place.MOVED                           # il posto è di un'altra macchina: si esce senza salutare, il saluto spetta a lei
        try:
            await asyncio.wait_for(stop.wait(), wait)
        except TimeoutError:
            pass
    off = (p.var / "state/off").exists()                     # lo ha spento una persona: nessun allarme. Se invece si riavvia la macchina e lui non torna, l'allarme deve partire
    try:
        await b.call("sync", {"place": place.here(p.var), "rev": p.rev, "bye": off, "taken": list(p.taken)}, most=4)
    except (aiohttp.ClientError, TimeoutError, OSError, Refused, ValueError):
        pass
    return code


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))
