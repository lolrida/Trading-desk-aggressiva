"""Sposta il desk su un'altra macchina senza perdere niente: posizioni, registro, ricerca, chiavi, telefoni collegati.

    python -m desk trasloco          # sulla macchina di adesso: prepara la copia e dà il codice
    python -m desk arriva            # su quella nuova: la riceve. Di solito lo fa deploy/server.sh

La copia passa dal ponte in cloud (cloud/ponte.sql), a pezzi cifrati con una chiave che si ricava dal codice: il ponte non li può aprire.
La copia si rinnova da sola: se una macchina sparisce, con lo stesso codice si riparte altrove dall'ultima.
Quando la macchina nuova è pronta il desk si ferma, manda le ultime cose e le lascia il posto. Se lei non parte, se lo riprende.
"""
from __future__ import annotations

import asyncio
import contextlib
import gzip
import hashlib
import hmac
import json
import os
import re
import shutil
import sqlite3
import stat
import sys
import time
from base64 import b64decode
from collections.abc import Iterator
from pathlib import Path, PurePosixPath

import aiohttp
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from ..monitor import phone, push
from ..monitor.phone import Bridge, Refused
from ..research import archive
from . import place

ROOT = Path(__file__).resolve().parents[2]
# Viaggia ciò che il desk ha imparato e non si può riscaricare, più le candele di Hyperliquid con cui i segnali ripartono subito.
# Restano dove sono il nastro dei prezzi e quello dei premi di Polymarket, i log, i dati storici (li riscarica scripts/bootstrap_data.sh) e ciò che riguarda solo questa macchina.
AREAS = (".env", "var", "data/hl", "data/swarm", "data/yahoo")
STAY = re.compile(r"^var/(tape\w*|logs|bridges|move)/|^var/state/((place|moved|arrived|services|go_live)\.json|off)$|\.(pid|tmp|npz|db-wal|db-shm|db-journal)$")
HOME = re.compile(r"^var/rewards/")                           # anche queste sono un nastro, e in un mese riempirebbero il ponte da sole. A parte, perché nelle copie già fatte ci sono
CHUNK = 1 << 20                                              # un file si divide in pezzi così: di un registro che cresce si rimanda solo la coda
BATCH = 1_500_000                                            # caratteri per chiamata
DAYS = 30                                                    # quanto vale il codice dopo l'ultima copia
BIG, SLOW = 8e6, 6 * 3600                                    # una base dati grossa cambia tutta ogni volta: di routine si rinnova ogni sei ore
SILENT = 180                                                 # secondi di silenzio dopo i quali il ponte dà il posto a chi lo chiede
STEP = 3.0


class Broken(Exception):
    """La copia non torna: rovinata per strada, o non fatta con questo codice."""


class Move:
    """Un codice, e quello che se ne ricava: il gettone verso il ponte, la chiave dei dati, quella con cui si dà il nome ai pezzi."""

    def __init__(self, url: str, key: str, secret: str) -> None:
        self.url, self.key, self.secret = url.rstrip("/"), key, secret
        self.token = push.b64(push.derive(secret, "trasloco gettone"))
        self.data, self.names = push.derive(secret, "trasloco dati"), push.derive(secret, "trasloco nomi")

    @property
    def code(self) -> str:
        return f"{phone.ref(self.url)}.{self.key}.{self.secret}"

    @classmethod
    def parse(cls, code: str) -> Move:
        where, _, rest = code.strip().partition(".")
        key, _, secret = rest.rpartition(".")
        try:
            url = push.unb64(where[1:]).decode() if where.startswith("~") else f"https://{where}.supabase.co"
            good = re.fullmatch(r"https://[a-z0-9.-]+|http://127\.0\.0\.1:\d+", url) and key.startswith(("sb_publishable_", "eyJ")) and len(push.unb64(secret)) == 32
        except ValueError:
            good = False
        if not good:
            raise ValueError("non è un codice di trasloco: lo dà python -m desk trasloco, sulla macchina dove gira il desk")
        return cls(url, key, secret)

    async def call(self, op: str, body: dict, most: float = 12) -> dict:
        return await phone.rpc(self.url, self.key, self.token, op, body, most)

    def name(self, raw: bytes) -> str:
        """Il nome di un pezzo dipende dal suo contenuto: due uguali viaggiano una volta sola. Senza il codice non dice niente."""
        return hmac.digest(self.names, raw, "sha256").hex()

    def seal(self, name: str, raw: bytes) -> str:
        return phone.box(self.data, name, gzip.compress(raw, 6))

    def open(self, name: str, text: str) -> bytes:
        try:
            b = b64decode(text)
            return gzip.decompress(AESGCM(self.data).decrypt(b[:12], b[12:], name.encode()))
        except (InvalidTag, ValueError, OSError, EOFError) as e:
            raise Broken(f"«{name[:12]}» non si apre") from e

    def read(self, text: str) -> dict:
        """L'elenco dei file di una copia. Fuori dalle cartelle del desk non si scrive, qualunque cosa dica."""
        x = json.loads(self.open("elenco", text))
        for f in x["files"]:
            p = f[0]
            if PurePosixPath(p).as_posix() != p or ".." in p.split("/") or STAY.search(p) or not any(p == a or p.startswith(a + "/") for a in AREAS):
                raise Broken(f"percorso non ammesso: {p}")
        return x

    async def fetch(self, files: list, folder: Path) -> bool:
        """Scarica i pezzi che mancano, e li controlla uno per uno. False se qualcuno non c'è più: nel frattempo la copia è cambiata."""
        folder.mkdir(exist_ok=True)
        todo = {i: n for f in files for i, n in f[5] if not (folder / i).exists()}
        lots, size = [[]], 0
        for i, n in todo.items():
            if lots[-1] and (size + n > BATCH or len(lots[-1]) >= 150):
                lots.append([])
                size = 0
            lots[-1].append(i)
            size += n
        gate = asyncio.Semaphore(4)

        def keep(i: str, text: str) -> None:
            raw = self.open(i, text)
            if self.name(raw) != i:
                raise Broken(f"«{i[:12]}» non è il pezzo che dice di essere")
            t = folder / f"{i}.tmp"
            t.write_bytes(raw)
            os.replace(t, folder / i)

        async def get(lot: list[str]) -> None:
            async with gate:
                r = await call(self, "fetch", {"ids": lot})
                for i in set(lot) & set(r):
                    await asyncio.to_thread(keep, i, r[i])
        await together(get(x) for x in lots if x)
        return all((folder / i).exists() for i in todo)


async def together(jobs) -> None:
    """Tutti insieme; al primo errore si fermano anche gli altri."""
    ts = [asyncio.create_task(j) for j in jobs]
    try:
        await asyncio.gather(*ts)
    finally:
        for t in ts:
            t.cancel()


async def call(who: Bridge | Move, op: str, body: dict, most: float = 60) -> dict:
    """La rete può mancare un momento: si insiste. Un no del ponte invece è un no."""
    for k in range(5):
        try:
            return await who.call(op, body, most)
        except Refused as e:
            if e.status < 500 or e.status == 507 or k == 4:
                raise
        except (aiohttp.ClientError, TimeoutError, OSError):
            if k == 4:
                raise
        await asyncio.sleep(STEP * 2 ** k)
    raise AssertionError


# ---------------------------------------------------------------------- la copia
def files(root: Path) -> dict[str, os.stat_result]:
    """{percorso: dati} di tutto ciò che viaggia."""
    out = {}
    for a in AREAS:
        if (root / a).is_file():
            out[a] = (root / a).lstat()
            continue
        for d, ds, fs in os.walk(root / a):
            rel = Path(d).relative_to(root).as_posix()
            ds[:] = sorted(x for x in ds if not STAY.search(f"{rel}/{x}/"))
            for x in sorted(fs):
                with contextlib.suppress(FileNotFoundError):
                    if not STAY.search(p := f"{rel}/{x}") and not HOME.search(p) and stat.S_ISREG((s := (root / p).lstat()).st_mode):
                        out[p] = s
    return out


@contextlib.contextmanager
def still(f: Path, folder: Path) -> Iterator[Path]:
    """Il file da copiare. Una base dati in uso si fa fotografare da SQLite: letta e basta, verrebbe a metà."""
    if f.suffix != ".db":
        yield f
        return
    t = folder / f"{f.name}.tmp"
    t.unlink(missing_ok=True)                                # rimasta da una copia interrotta di colpo
    try:
        if f.as_posix().endswith("/var/research/factory.db"):
            archive.lean(f, t)
            yield t
            return
        with contextlib.closing(sqlite3.connect(f"file:{f}?mode=rw", uri=True)) as a, contextlib.closing(sqlite3.connect(t)) as b:
            a.backup(b)
        yield t
    finally:
        t.unlink(missing_ok=True)


def workdir(var: Path) -> Path:
    d = var / "move"
    d.mkdir(parents=True, exist_ok=True)
    d.chmod(0o700)
    return d


async def copy(b: Bridge, m: Move, root: Path = ROOT, final: bool = False) -> dict | None:
    """Manda al ponte quello che è cambiato dall'ultima copia. None se il codice non vale più."""
    var, last = root / "var", workdir(root / "var") / "ultima.json"
    me = {"place": place.here(var)} | ({"final": True} if final else {})
    mine = place.read(last) or {"at": None, "files": []}
    old = await call(b, "move", me | {"days": DAYS, "at": mine["at"]})
    if old is None:
        (var / "state/move.json").unlink(missing_ok=True)
        return None
    if old["at"] and old["at"] == mine["at"] and not final:  # l'ultima l'abbiamo mandata noi: si sa già cosa c'è sul ponte, e non si riscarica niente
        have = {i: n for f in mine["files"] for i, n in f[5]}
    else:
        mine = {"files": m.read(old["list"])["files"] if old["list"] else mine["files"] if old["at"] else []}
        have = await call(b, "have", me)
    was = {f[0]: f for f in mine["files"]}
    keep = {i for f in mine["files"] for i, _ in f[5]}       # l'ultima copia buona: non si tocca finché non c'è quella nuova
    rows, lot, size, sent, jobs, freed = [], {}, 0, 0, {}, False

    async def room(t: asyncio.Task) -> None:
        """Il ponte è pieno. Se ci sono avanzi di copie interrotte si buttano, e si rimanda ciò che era rimasto fuori."""
        nonlocal freed
        full = t.exception()
        if freed or not isinstance(full, Refused) or full.status != 507:
            raise full
        freed = True
        await asyncio.wait(jobs)
        again = [x for j, x in jobs.items() if j.exception()]
        jobs.clear()
        for i in [i for i in have if i not in keep]:
            del have[i]
        try:
            while (await call(b, "drop", me | {"keep": sorted(keep)}))["left"]:
                pass
        except Refused as e:                                 # un ponte che non lo sa ancora fare
            raise full from e
        for x in again:
            await call(b, "part", me | {"parts": x})

    async def send(rest: int) -> None:
        """Manda ciò che è pronto e aspetta che le chiamate in viaggio scendano a `rest`."""
        nonlocal lot, size
        if lot:
            last.unlink(missing_ok=True)                     # se ci si ferma a metà, la prossima volta si chiede al ponte cos'ha davvero e si riparte da lì
            jobs[asyncio.create_task(call(b, "part", me | {"parts": lot}))] = lot
            lot, size = {}, 0
        while len(jobs) > rest:
            done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
            if bad := next((t for t in done if t.exception()), None):
                await room(bad)
                return
            for t in done:
                del jobs[t]

    try:
        for path, s in files(root).items():
            e = was.get(path)
            if e and not final and path.endswith(".db") and s.st_size > BIG and time.time() - e[4] < SLOW and all(i in have for i, _ in e[5]):
                rows.append(e)
                keep.update(i for i, _ in e[5])
                continue
            ids, n, at = [], 0, time.time()
            try:
                with still(root / path, workdir(var)) as f, f.open("rb") as h:
                    while raw := h.read(CHUNK):
                        i = m.name(raw)
                        keep.add(i)
                        if i not in have:
                            lot[i] = await asyncio.to_thread(m.seal, i, raw)
                            have[i] = len(lot[i]) * 3 // 4
                            size += len(lot[i])
                            sent += 1
                            if size >= BATCH:
                                await send(3)
                        ids.append([i, have[i]])
                        n += len(raw)
            except FileNotFoundError:                        # sparito mentre si copiava: era un file di passaggio
                continue
            rows.append([path, stat.S_IMODE(s.st_mode), s.st_mtime, n, at, ids])
        await send(0)
    finally:
        for t in jobs:
            t.cancel()
    last.unlink(missing_ok=True)
    r = await call(b, "copy", me | {"list": m.seal("elenco", json.dumps({"files": rows}).encode()), "ids": sorted({i for f in rows for i, _ in f[5]})})
    place.write(last, {"at": r["at"], "files": rows})
    return {"files": len(rows), "bytes": sum(f[3] for f in rows), "sent": sent, "at": r["at"]}


def known(root: Path = ROOT) -> Move | None:
    """Il codice già preparato su questa macchina."""
    x = place.read(root / "var/state/move.json")
    return Move.parse(x["code"]) if x else None


async def prepare(b: Bridge, root: Path = ROOT) -> Move:
    """Il codice per spostare il desk: quello di prima se vale ancora, altrimenti uno nuovo."""
    me, m = place.here(root / "var"), known(root)
    if m is None or await call(b, "move", {"place": me}) is None:
        m = Move(b.url, b.key, push.b64(os.urandom(32)))
        place.write(root / "var/state/move.json", {"code": m.code})
    await call(b, "move", {"place": me, "hash": hashlib.sha256(m.token.encode()).hexdigest(), "days": DAYS})
    return m


# ---------------------------------------------------------------------- la consegna
def install(m: list, box: Path, root: Path) -> None:
    """Mette i file al loro posto. Quello che c'era prima finisce in var/move/prima: della vita di un altro desk qui non deve restare niente, nemmeno un vecchio blocco."""
    new, old, mark = box / "nuovo", box / "prima", place.arriving(root / "var")
    shutil.rmtree(new, ignore_errors=True)
    if mark.read_text() != "installo":                       # se era stato interrotto a metà, quello già messo da parte non si butta
        shutil.rmtree(old, ignore_errors=True)
    for path, mode, mtime, size, _, ids in m:
        f = new / path
        f.parent.mkdir(parents=True, exist_ok=True)
        with f.open("wb") as h:
            for i, _ in ids:
                h.write((box / "pezzi" / i).read_bytes())
        if f.stat().st_size != size:
            raise Broken(f"{path} non è intero")
        f.chmod(mode)
        os.utime(f, (mtime, mtime))
    mark.write_text("installo")

    def put(a: Path, b: Path) -> None:
        with contextlib.suppress(FileNotFoundError):
            b.parent.mkdir(parents=True, exist_ok=True)
            os.replace(a, b)
    for path in files(root):
        for x in ("", "-wal", "-shm", "-journal") if path.endswith(".db") else ("",):      # accanto a una base dati nuova, le code di quella vecchia la rovinerebbero
            if not (old / (path + x)).exists():              # c'è già se la volta prima si è interrotto a metà: qui allora c'è quello nuovo
                put(root / (path + x), old / (path + x))
    for path, *_ in m:
        put(new / path, root / path)


async def arrive(m: Move, root: Path = ROOT, wait: float = 3600, replace: bool = False) -> int:
    """Sulla macchina nuova: prende la copia, chiede al desk di consegnarsi, e quando ha il posto mette tutto al suo. 0 se il desk ora è qui."""
    var, me = root / "var", place.here(root / "var")
    workdir(var)
    mark, how, t0 = place.arriving(var), "consegna", time.monotonic()

    async def tell(text: str) -> None:
        print(text, flush=True)
        with contextlib.suppress(aiohttp.ClientError, TimeoutError, OSError, Refused):
            await m.call("say", {"text": text})              # così chi segue il trasloco da fuori sa a che punto è

    if place.awake(var / "state/supervisor.pid"):
        print("Qui il desk è già in funzione: prima va fermato, con python -m desk down")
        return 1
    try:
        s = await call(m, "look", {"place": me})
        if s["mine"] and not mark.exists():
            print("Il desk è già su questa macchina")
            return 0
        if not (s["mine"] or replace or place.moved(var)) and any((var / "state").glob("desk-*.json")):
            print("Qui c'è già un desk con la sua storia, e questo ne prenderebbe il posto. Se va bene: python -m desk arriva --sostituisci")
            return 1
        if not mark.exists():
            mark.write_text("aspetto")
        lst, at, whole, ready = None, None, False, False
        while True:
            s = await call(m, "look", {"place": me, "ready": ready, "at": at})
            if s["list"]:
                lst, at = m.read(s["list"])["files"], s["at"]
            if lst is not None and not whole or s["list"]:
                if not (whole := await m.fetch(lst, var / "move/pezzi")):
                    at = None                                # la copia è appena cambiata: si riprende l'elenco
            if s["mine"] and whole:
                break
            if whole and not ready:                          # si chiede solo con una copia intera e controllata in mano
                ready = True
                await tell(f"Copia ricevuta: {len(lst)} file, {sum(f[3] for f in lst) / 1e6:.0f} MB. Chiedo al desk di passare qui")
                continue
            if whole and not s["mine"] and (s["beat"] is None or s["now"] - s["beat"] > SILENT):
                with contextlib.suppress(Refused):           # si è risvegliato proprio adesso: si torna ad aspettarlo
                    await m.call("take", {"place": me})
                    how = "copia"
                    await tell(f"Il desk di prima non risponde: riparto dalla sua ultima copia, delle {time.strftime('%H:%M del %d/%m', time.gmtime(at))} UTC")
                    continue
            if time.monotonic() - t0 > wait:
                await tell("Il desk di prima non si è consegnato in tempo" if ready else "La copia non è ancora completa: riprova più tardi")
                mark.unlink()
                return 1
            await asyncio.sleep(STEP)
        await asyncio.to_thread(install, lst, var / "move", root)
    except Broken as e:
        await tell(f"La copia è rovinata ({e}): non ho toccato niente")
        return 1
    except Refused as e:
        print("Il codice non vale: è scaduto, è stato annullato, o manca un pezzo" if e.status == 401 else f"Il ponte ha detto di no: {e}")
        return 1
    except (aiohttp.ClientError, TimeoutError, OSError) as e:
        print(f"Il ponte non risponde, o il disco non scrive: {type(e).__name__}")
        return 1
    place.write(var / "state/arrived.json", {"ts": time.time(), "at": at, "how": how})
    (var / "state/moved.json").unlink(missing_ok=True)
    mark.unlink()
    for x in ("pezzi", "nuovo"):
        shutil.rmtree(var / "move" / x, ignore_errors=True)
    await tell("Il desk è su questa macchina, pronto a ripartire")
    return 0


async def deliver(b: Bridge, m: Move, root: Path = ROOT, wait: float = 600) -> int:
    """Sulla macchina vecchia, a desk fermo: ultima copia e consegna del posto. 0 quando il desk è ripartito di là; altrimenti resta, o torna, qui."""
    var, me = root / "var", place.here(root / "var")
    s = await call(b, "move", {"place": me})
    if not s or not s["asked"]:
        print("nessuna macchina sta aspettando il desk")
        return 1
    r = await copy(b, m, root, final=True)
    print(f"ultima copia: {r['files']} file, {r['sent']} pezzi mandati", flush=True)
    try:
        await call(b, "give", {"place": me, "to": s["asked"]})
    except Refused as e:                                     # la conferma si era persa per strada: il posto era già ceduto
        if e.status != 409:
            raise
    t0, given = time.monotonic(), None
    while (late := time.monotonic() - t0 - wait) < 300:
        with contextlib.suppress(aiohttp.ClientError, TimeoutError, OSError):
            s = await m.call("look", {"place": me})
            given = given or s["beat"]
            if s["beat"] > given and not s["mine"]:
                place.leave(var, "consegnato")
                print("consegnato: il desk è in funzione sulla macchina nuova", flush=True)
                return 0
            if late > 0:
                with contextlib.suppress(Refused):           # si è fatta viva proprio adesso, o tace da troppo poco: si guarda ancora
                    await b.call("take", {"place": me})
                    break
        await asyncio.sleep(STEP)
    print("la macchina nuova non è partita: il desk riprende da qui", flush=True)
    return 1


async def check(b: Bridge, root: Path = ROOT) -> int:
    """Prima di partire: il desk è ancora di questa macchina?"""
    try:
        await b.call("move", {"place": place.here(root / "var")}, 8)
        return 0
    except Refused as e:
        return place.MOVED if e.status == 409 else 1
    except (aiohttp.ClientError, TimeoutError, OSError, ValueError):
        return 1


# ---------------------------------------------------------------------- comandi
GET = "curl -fsSL https://raw.githubusercontent.com/lolrida/Trading-desk-aggressiva/master/deploy/server.sh -o server.sh && sudo bash server.sh"


def command(show: bool, cancel: bool) -> int:
    """python -m desk trasloco"""
    b = phone.bridge()
    if b is None:
        print("Per spostarsi il desk ha bisogno del ponte in cloud: python -m desk telefono --prepara INDIRIZZO CHIAVE (vedi README, «L'app sul telefono»)")
        return 2
    try:
        return asyncio.run(_command(b, show, cancel))
    except Refused as e:
        print("Il ponte non conosce ancora i traslochi: incolla di nuovo cloud/ponte.sql nel suo SQL Editor" if "sconosciuta" in str(e) else f"Il ponte ha detto di no: {e}")
    except (aiohttp.ClientError, TimeoutError, OSError) as e:
        print(f"Il ponte non risponde: {type(e).__name__}")
    return 1


async def _command(b: Bridge, show: bool, cancel: bool) -> int:
    me = place.here(ROOT / "var")
    if cancel:
        (ROOT / "var/state/move.json").unlink(missing_ok=True)
        await call(b, "move", {"place": me, "off": True})
        print("Annullato: il codice non vale più e la copia sul ponte non c'è più")
        return 0
    if show:
        def day(t: float) -> str:
            return time.strftime("%d/%m alle %H:%M", time.gmtime(t)) + " UTC"
        if place.moved() and (m := known()):                 # il desk non è più qui, ma chi l'ha fatto partire vuole vedere come va a finire
            s = await call(m, "look", {"place": me, "said": True})
            print(f"Il desk {"risulta di questa macchina" if s["mine"] else "è in funzione sull'altra macchina"}: ultimo segno di vita {s['now'] - s['beat']:.0f} secondi fa. Ultima copia: {day(s['at'])}.")
        elif s := await call(b, "move", {"place": me, "at": 0}):
            print(f"Il codice vale fino al {day(s['expires'])}. " + (f"Ultima copia: {day(s['at'])}, {s['bytes'] / 1e6:.0f} MB sul ponte." if s["at"] else "La copia non è ancora partita."))
        else:
            print("Nessun trasloco preparato: python -m desk trasloco")
            return 1
        for t, text in s["said"]:
            print(f"  {day(t)}  {text}")
        return 0
    m = await prepare(b)
    print("Preparo la copia: la prima volta ci vuole circa un minuto...", flush=True)
    r = await copy(b, m)
    print(f"""Pronta: {r['files']} file, {r['bytes'] / 1e6:.0f} MB. Si rinnova da sola ogni quarto d'ora.

Sulla macchina nuova, una Ubuntu 24.04 appena creata:

{GET}

Quando chiede il codice, incolla questo. Chi ce l'ha può portarsi via il desk con tutte le sue chiavi: trattalo come una password.

{m.code}

Il desk si ferma qui e riparte là da solo, appena la macchina nuova è pronta. Per seguirlo: python -m desk trasloco --stato
Conserva il codice anche dopo: se una macchina sparisce, con questo il desk riparte altrove dall'ultima copia. Vale finché il desk la rinnova, e per altri {DAYS} giorni.
Per annullarlo: python -m desk trasloco --annulla""")
    return 0


def receive(replace: bool) -> int:
    """python -m desk arriva. Il codice arriva da DESK_CODICE o da chi lo incolla: scritto nel comando, resterebbe nella cronologia."""
    m = known() if place.moved() else None
    if m is None:
        code = os.environ.get("DESK_CODICE") or (input("Codice del trasloco: ") if sys.stdin.isatty() else sys.stdin.read())
        try:
            m = Move.parse(code)
        except ValueError as e:
            print(e)
            return 2
    return asyncio.run(arrive(m, replace=replace))


async def _job(what: str) -> int:
    b, m = phone.bridge(), known()
    if b is None or m is None:
        print("nessun trasloco preparato")
        return 0 if what == "copia" else 1
    if what == "posto":
        return await check(b)
    if what == "consegna":
        return await deliver(b, m)
    if place.moved():
        print("il desk non è più qui")
        return 0
    r = await copy(b, m)
    print(f"copia rinnovata: {r['files']} file, {r['sent']} pezzi nuovi" if r else "il codice è scaduto: la copia non serve più")
    return 0


def main() -> int:
    try:
        return asyncio.run(_job(sys.argv[1]))
    except (Refused, aiohttp.ClientError, TimeoutError, OSError, Broken) as e:
        print(f"non riuscito: {e if isinstance(e, Refused | Broken) else type(e).__name__}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
