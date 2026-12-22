"""Tiene in vita tutti i processi del desk, 24 ore su 24. Un processo che muore riparte, con attese crescenti.

    python -m desk up            # in primo piano: è quello che lancia systemd o Docker
    python -m desk down
"""
from __future__ import annotations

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

ROOT = Path(__file__).resolve().parents[2]
VAR = ROOT / "var"
LOGS = VAR / "logs"
PID = VAR / "state/supervisor.pid"
STATE = VAR / "state/services.json"
MAX_LOG = 20e6
DESK, NT = str(ROOT / "envs/desk/bin/python"), str(ROOT / "envs/nautilus/bin/python")


@dataclass
class Service:
    name: str
    cmd: list[str]
    essential: bool = True
    needs: tuple[str, ...] = ()                              # chiavi del file .env senza le quali non parte
    p: subprocess.Popen | None = None
    starts: int = 0
    t0: float = 0.0
    wait: float = 1.0
    next: float = 0.0
    log: object = field(default=None, repr=False)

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
        e = dotenv(only=self.needs) if self.needs else {}
        return [k for k in self.needs if k not in e]


def services(only: list[str] | None = None) -> list[Service]:
    s = [
        Service("node", [NT, "-m", "desk.nt.node"]),
        Service("poly", [DESK, "-m", "desk.poly.node"]),
        Service("alpaca", [DESK, "-m", "desk.brokers.node", "alpaca"], needs=("ALPACA_PAPER_KEY", "ALPACA_PAPER_SECRET")),
        Service("oanda", [DESK, "-m", "desk.brokers.node", "oanda"], needs=("OANDA_PRACTICE_TOKEN", "OANDA_PRACTICE_ACCOUNT")),
        Service("signals", [DESK, "-m", "desk.signals.scheduler"]),
        Service("monitor", [DESK, "-m", "desk.monitor.server"]),
        Service("watchdog", [DESK, "-m", "desk.monitor.watchdog"]),
        Service("telefono", [DESK, "-m", "desk.monitor.phone"], needs=("DESK_CLOUD_URL", "DESK_CLOUD_KEY", "DESK_CLOUD_SECRET")),
        Service("factory", [DESK, "-m", "desk.research.factory"], essential=False),
        Service("factory2", [DESK, "-m", "desk.research.factory"], essential=False),
        Service("tape", [NT, "-m", "desk.nt.recorder", "--minutes", "720"], essential=False),
    ]
    return [x for x in s if not only or x.name in only]


def run(only: list[str] | None = None) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    PID.parent.mkdir(parents=True, exist_ok=True)
    if PID.exists():
        try:
            os.kill(int(PID.read_text()), 0)
            sys.exit(f"il desk è già in funzione (pid {PID.read_text()}): fermalo prima con `python -m desk down`")
        except (ProcessLookupError, ValueError):
            pass
    PID.write_text(str(os.getpid()))
    svc = services(only)
    stop, seen, looked = False, 0.0, 0.0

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
                        if s.missing():
                            s.next = now + 3600
                            continue
                        s.start()
                        print(f"{time.strftime('%F %T')} avviato {s.name} (pid {s.p.pid}, avvio n. {s.starts})", flush=True)
                elif s.p.poll() is not None:
                    up = now - s.t0
                    s.wait = 1.0 if up > 300 else min(120.0, s.wait * 2)
                    if s.needs and s.p.returncode in (2, 3):  # chiavi rifiutate: insistere non serve
                        s.wait = 3600.0
                    s.next = now + s.wait
                    print(f"{time.strftime('%F %T')} {s.name} terminato con codice {s.p.returncode} dopo {up:.0f}s, riparte fra {s.wait:.0f}s", flush=True)
                    s.p = None
            tmp = STATE.with_suffix(".tmp")
            tmp.write_bytes(orjson.dumps({"ts": now, "pid": os.getpid(), "services": [
                {"name": s.name, "pid": s.p.pid if s.p else None, "up": round(now - s.t0) if s.p else 0, "starts": s.starts, "missing": [] if s.p else s.missing()} for s in svc]}))
            os.replace(tmp, STATE)
            time.sleep(1)
    finally:
        for s in svc:                                        # il nodo per primo: deve salvare lo stato
            if s.p and s.p.poll() is None:
                s.p.terminate()
        end = time.time() + 20
        for s in svc:
            if s.p:
                try:
                    s.p.wait(max(0.1, end - time.time()))
                except subprocess.TimeoutExpired:
                    s.p.kill()
        PID.unlink(missing_ok=True)
        print("desk fermato", flush=True)


def down() -> bool:
    try:
        pid = int(PID.read_text())
        os.kill(pid, signal.SIGTERM)
    except (OSError, ValueError):
        return False
    for _ in range(300):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.1)
    return False
