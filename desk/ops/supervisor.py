"""Tiene in vita tutti i processi del desk, 24 ore su 24. Un processo che muore riparte, con attese crescenti.

    python -m desk up            # in primo piano: è quello che lancia systemd o Docker
    python -m desk down
"""
from __future__ import annotations

import contextlib
import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import orjson

from ..core.env import ENV, dotenv
from . import place

ROOT = Path(__file__).resolve().parents[2]
VAR = ROOT / "var"
LOGS = VAR / "logs"
PID = VAR / "state/supervisor.pid"
STATE = VAR / "state/services.json"
MAX_LOG = 20e6
LATE = 40.0                                                  # secondi senza notizie di un nodo con posizioni aperte: il controllore al 45º blocca tutto (desk.monitor.watchdog.MUTE)
DESK, NT = str(ROOT / "envs/desk/bin/python"), str(ROOT / "envs/nautilus/bin/python")
CLOUD = ("DESK_CLOUD_URL", "DESK_CLOUD_KEY", "DESK_CLOUD_SECRET")
CHECK, DELIVER = ([DESK, "-m", "desk.ops.move", x] for x in ("posto", "consegna"))


@dataclass
class Service:
    name: str
    cmd: list[str]
    essential: bool = True
    needs: tuple[str, ...] = ()                              # chiavi del file .env senza le quali non parte
    p: subprocess.Popen | None = None
    starts: int = 0
    falls: int = 0                                           # quante volte di fila è caduto poco dopo la partenza
    t0: float = 0.0
    wait: float = 1.0
    next: float = 0.0
    log: object = field(default=None, repr=False)
    refused: bool = False                                    # le chiavi ci sono, ma il broker non le accetta

    def rotate(self) -> None:
        """Un log non deve riempire il disco: si copia e si svuota sul posto, così il processo continua a scriverci."""
        f = LOGS / f"{self.name}.log"
        if f.exists() and f.stat().st_size > MAX_LOG:
            shutil.copyfile(f, f.with_suffix(".log.1"))
            os.truncate(f, 0)

    def start(self) -> None:
        self.rotate()
        self.log = open(LOGS / f"{self.name}.log", "ab")
        cmd = self.cmd if self.essential else ["nice", "-n", "15", *self.cmd]      # la ricerca usa solo la CPU che avanza
        self.p = subprocess.Popen(cmd, cwd=ROOT, stdout=self.log, stderr=subprocess.STDOUT, start_new_session=True)
        try:                                                 # se manca memoria il sistema sacrifica la ricerca, mai chi ha posizioni
            Path(f"/proc/{self.p.pid}/oom_score_adj").write_text("-500" if self.essential else "900")
        except OSError:                                      # senza privilegi un valore negativo non è ammesso: resta quello normale
            pass
        self.starts += 1
        self.t0 = time.time()

    def missing(self) -> list[str]:
        """Le chiavi che aspetta, o che ha ma non valgono."""
        e = dotenv(only=self.needs) if self.needs else {}
        return [k for k in self.needs if k not in e or self.refused]


def factories(cores: int, gb: float) -> int:
    """Quanti processi di ricerca regge la macchina: usano la CPU che avanza, ma ciascuno tiene in memoria quasi due gigabyte di storia."""
    return max(0, min(2, cores - 1, int((gb - 3) // 2)))


def services(only: list[str] | None = None) -> list[Service]:
    n = factories(len(os.sched_getaffinity(0)), os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1e9)
    s = [
        Service("node", [NT, "-m", "desk.nt.node"]),
        Service("poly", [DESK, "-m", "desk.poly.node"]),
        Service("alpaca", [DESK, "-m", "desk.brokers.node", "alpaca"], needs=("ALPACA_PAPER_KEY", "ALPACA_PAPER_SECRET")),
        Service("oanda", [DESK, "-m", "desk.brokers.node", "oanda"], needs=("OANDA_PRACTICE_TOKEN", "OANDA_PRACTICE_ACCOUNT")),
        Service("signals", [DESK, "-m", "desk.signals.scheduler"]),
        Service("monitor", [DESK, "-m", "desk.monitor.server"]),
        Service("watchdog", [DESK, "-m", "desk.monitor.watchdog"]),
        Service("telefono", [DESK, "-m", "desk.monitor.phone"], needs=CLOUD),
        *(Service(x, [DESK, "-m", "desk.research.factory"], essential=False) for x in ("factory", "factory2")[:n]),
        Service("tape", [NT, "-m", "desk.nt.recorder", "--minutes", "720"], essential=False),
    ]
    return [x for x in s if not only or x.name in only]


def OFF() -> Path:
    return VAR / "state/off"


def halt(svc: list[Service]) -> None:
    """Ferma tutto, dando a ciascuno il tempo di salvare."""
    for s in svc:
        if s.p and s.p.poll() is None:
            s.p.terminate()
    end = time.time() + 20
    for s in svc:
        if s.p:
            try:
                s.p.wait(max(0.1, end - time.time()))
            except subprocess.TimeoutExpired:
                s.p.kill()
                s.p.wait()


def ask(cmd: list[str], most: float, until=lambda: False) -> int:
    """Un comando breve del trasloco: il suo codice di uscita, o -1 se ci mette troppo o se intanto il desk viene spento."""
    with open(LOGS / "move.log", "ab") as log:
        p, end = subprocess.Popen(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, start_new_session=True), time.time() + most
        while p.poll() is None:
            if until() or time.time() > end:
                p.kill()
                p.wait()
                return -1
            time.sleep(0.1)
        return p.returncode


def run(only: list[str] | None = None) -> int:
    LOGS.mkdir(parents=True, exist_ok=True)
    PID.parent.mkdir(parents=True, exist_ok=True)
    if pid := place.awake(PID):
        sys.exit(f"il desk è già in funzione (pid {pid}): fermalo prima con `python -m desk down`")
    if (VAR / "state/place.json").exists() and not place.moved(VAR) and len(dotenv(only=CLOUD)) == 3 and ask(CHECK, 15) == place.MOVED:
        place.leave(VAR, "preso")                            # mentre questa macchina era spenta il desk è ripartito altrove
    if text := place.farewell(VAR):
        print(text, flush=True)
        return place.MOVED
    PID.write_text(str(os.getpid()))
    OFF().unlink(missing_ok=True)
    svc = services(only)
    stop, seen, looked, left, fails = False, 0.0, 0.0, 0, 0

    def bye(*_):
        nonlocal stop
        stop = True
    signal.signal(signal.SIGTERM, bye)
    signal.signal(signal.SIGINT, bye)
    try:
        while not stop:
            now = time.time()
            mt = ENV.stat().st_mtime if ENV.exists() else 0.0
            if mt != seen:                                   # chiavi nuove: chi le aspettava riprova subito
                seen = mt
                for s in svc:
                    s.next = 0.0 if s.needs else s.next
            if now - looked > 60:
                looked = now
                for s in svc:
                    s.rotate()
            for s in svc:
                if s.p is None:
                    if now >= s.next:
                        s.refused = False                    # passata l'ora, o cambiate le chiavi: si prova di nuovo
                        if s.missing():
                            s.next = now + 3600
                            continue
                        s.start()
                        print(f"{time.strftime('%F %T')} avviato {s.name} (pid {s.p.pid}, avvio n. {s.starts})", flush=True)
                elif s.p.poll() is not None:
                    if s.name == "telefono" and s.p.returncode in (place.MOVED, place.GIVE):
                        left = s.p.returncode
                        break
                    up = now - s.t0
                    s.falls, s.wait = (0, 1.0) if up > 300 else (s.falls + 1, min(120.0, s.wait * 2))
                    if s.needs and s.p.returncode in (2, 3):  # chiavi rifiutate: insistere non serve
                        s.wait, s.refused = 3600.0, True
                    s.next = now + s.wait
                    print(f"{time.strftime('%F %T')} {s.name} terminato con codice {s.p.returncode} dopo {up:.0f}s, riparte fra {s.wait:.0f}s", flush=True)
                    s.p = None
            if left:
                print(f"{time.strftime('%F %T')} " + ("il desk è in funzione su un'altra macchina: qui si ferma" if left == place.MOVED else "consegno il desk alla macchina nuova"), flush=True)
                halt(svc)
                if left == place.MOVED:
                    place.leave(VAR, "preso")
                if left == place.MOVED or ask(DELIVER, 1800, lambda: stop) == 0:
                    return place.MOVED
                left, fails = 0, fails + 1                   # non è partita: si riprende da qui, e per un po' non ci si riprova
                os.environ["DESK_STAY"] = str(time.time() + min(86400, 900 * 4 ** (fails - 1)))
                for s in svc:
                    s.p, s.next, s.wait = None, 0.0, 1.0
                continue
            tmp = STATE.with_suffix(".tmp")
            tmp.write_bytes(orjson.dumps({"ts": now, "pid": os.getpid(), "services": [
                {"name": s.name, "pid": s.p.pid if s.p else None, "up": round(now - s.t0) if s.p else 0, "starts": s.starts, "falls": s.falls, "missing": [] if s.p else s.missing()} for s in svc]}))
            os.replace(tmp, STATE)
            time.sleep(1)
    finally:
        halt(svc)
        PID.unlink(missing_ok=True)
        print("desk fermato", flush=True)
    return 0


def health() -> tuple[int, list[str]]:
    """Come sta il desk: 0 tutto in funzione da almeno un minuto, 10 sta partendo, 11 qualcosa continua a cadere o tace, 1 è spento. Chi aspetta una chiave non conta.
    Lo chiede chi aggiorna un server: se la versione nuova non va, tornare indietro serve prima che il controllore, sentendo un nodo muto, fermi tutto."""
    now = time.time()
    try:
        s = orjson.loads(STATE.read_bytes())
    except (OSError, ValueError):
        s = {"pid": 0, "ts": 0}
    if s["pid"] != place.awake(PID) or now - s["ts"] > 30:   # appena dopo un riavvio il file è ancora quello del desk di prima, e diceva che andava tutto bene
        return 1, ["il supervisore non è in funzione"]
    on = [x for x in s["services"] if not x["missing"]]
    bad = [f"{x['name']}: caduto {x['falls']} volte di fila" for x in on if x["up"] < 60 and x.get("falls", 0) > 2]      # una volta può essere la rete
    if max((x["up"] for x in on), default=0) > LATE:
        for f in sorted(STATE.parent.glob("status-*.json")):
            x = orjson.loads(f.read_bytes())
            if x["positions"] and now - x["wall"] > LATE:
                bad.append(f"{x['name']}: tace da {now - x['wall']:.0f} secondi")
    if bad:
        return 11, bad
    new = [f"{x['name']}: " + (f"acceso da {x['up']} secondi" if x["pid"] else "caduto, sta ripartendo") for x in on if x["up"] < 60]
    return (10 if new else 0), new


def down() -> bool:
    """Lo chiede una persona: il segno che lascia evita l'allarme «il desk non dà segni di vita»."""
    pid = place.awake(PID)
    if pid is None:
        return False
    OFF().touch()
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, signal.SIGTERM)
    for _ in range(300):
        if not place.is_desk(pid):
            return True
        time.sleep(0.1)
    return False
