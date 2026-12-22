"""Fa girare i calcolatori di segnali ai loro orari, ognuno in un processo a parte: se uno si rompe gli altri vanno avanti."""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from ..monitor.alerts import Alerts

ROOT = Path(__file__).resolve().parents[2]
PY = str(ROOT / "envs/desk/bin/python")
LOUD = 4                          # errori di fila prima di avvisare: uno o due, all'avvio, sono normali


@dataclass
class Job:
    name: str
    cmd: list[str]
    every: float = 0.0            # secondi, oppure
    offset: float = -1.0          # con every: secondi dopo ogni multiplo esatto (per le candele appena chiuse)
    hourly: int = -1              # minuto di ogni ora, oppure
    at: tuple[int, int] | None = None   # ora e minuto, una volta al giorno
    tz: str = "UTC"               # fuso di `at`: la borsa di New York cambia ora due volte l'anno
    timeout: float = 900.0
    out: str = ""                 # file prodotto: se è recente non si ricalcola all'avvio
    last: float = 0.0
    fails: int = 0
    msg: str = ""                 # ultima riga dell'ultimo giro
    p: subprocess.Popen | None = None
    t0: float = 0.0
    tmp: object = None


JOBS = [
    Job("momentum", [PY, "-m", "desk.signals.momentum"], at=(0, 2), out="var/signals/momentum.json"),
    Job("fabbrica", [PY, "-m", "desk.signals.factory"], hourly=1, timeout=900, out="var/signals/fabbrica.json"),
    Job("poly_lp", [PY, "-m", "desk.signals.poly_lp"], every=1200, timeout=240, out="var/signals/poly_lp.json"),
    Job("sciame", [PY, "-m", "desk.swarm.committee"], at=(0, 25), timeout=900, out="var/signals/sciame.json"),
    Job("carry", [PY, "-m", "desk.signals.carry"], at=(15, 50), tz="America/New_York", timeout=480, out="var/signals/carry.json"),
    Job("rimbalzo", [PY, "-m", "desk.signals.crash"], every=300, offset=4, timeout=120, out="var/signals/rimbalzo.json"),
    Job("ombra", [PY, "-m", "desk.swarm.shadow"], every=300, timeout=200, out="var/signals/ombra.json"),
    Job("consulenti", [PY, "-m", "desk.bridges.advisors"], at=(0, 40), timeout=2400),
    Job("poly_arb", [PY, "-m", "desk.data.poly_arb"], every=180, timeout=120),
    Job("pulizia", [PY, "-m", "desk.ops.cleanup"], hourly=40, timeout=600),
    Job("copia", [PY, "-m", "desk.ops.move", "copia"], every=900, timeout=800),       # solo se è pronto un codice per spostare il desk
]


def due(j: Job, now: float) -> bool:
    if j.fails:                                          # dopo un errore si riprova dopo 1, 2, 4... minuti, senza aspettare il turno e senza martellare
        return now - j.last >= min(max(300, j.every) if j.every else 3600, 30 * 2 ** j.fails)
    if j.hourly >= 0:
        mark = now // 3600 * 3600 + j.hourly * 60
        return j.last < (mark if mark <= now else mark - 3600)
    if j.every and j.offset >= 0:
        return j.last < (now - j.offset) // j.every * j.every + j.offset
    if j.every:
        return now - j.last >= j.every
    t = datetime.fromtimestamp(now, ZoneInfo(j.tz))
    mark = t.replace(hour=j.at[0], minute=j.at[1], second=0, microsecond=0).timestamp()
    if mark > now:
        mark -= 86400
    return j.last < mark


def start(j: Job) -> None:
    j.t0 = time.time()
    j.tmp = tempfile.TemporaryFile("w+")
    j.p = subprocess.Popen(["nice", "-n", "5", *j.cmd], cwd=ROOT, stdout=j.tmp, stderr=subprocess.STDOUT, text=True, start_new_session=True)


def finish(j: Job, now: float) -> bool | None:
    """None se sta ancora lavorando. Chi supera il tempo massimo viene fermato con tutti i suoi figli."""
    rc = j.p.poll()
    late = rc is None and now - j.t0 > j.timeout
    if rc is None and not late:
        return None
    if late:
        os.killpg(j.p.pid, signal.SIGKILL)
        j.p.wait()
    j.tmp.seek(0)
    msg = f"oltre {j.timeout:.0f}s" if late else (j.tmp.read().strip().splitlines()[-1:] or [""])[0]
    j.tmp.close()
    ok = rc == 0 and not late
    j.p, j.last, j.fails, j.msg = None, now, 0 if ok else j.fails + 1, msg[:300]
    print(f"{time.strftime('%F %T')} {j.name} {'ok' if ok else 'ERRORE'} {now - j.t0:.0f}s: {j.msg}", flush=True)
    return ok


def news(j: Job, before: int) -> tuple[str, str] | None:
    """(livello, testo) se un segnale si è rotto davvero o è guarito. `before` sono gli errori di fila prima di questo giro."""
    if j.fails == LOUD:
        return "ATTENZIONE", f"segnale {j.name}: {LOUD} errori di fila, continuo a riprovare. Ultimo: {j.msg[:200]}"
    if not j.fails and before >= LOUD:
        return "INFO", f"segnale {j.name}: funziona di nuovo dopo {before} errori"
    return None


def main() -> None:
    for j in JOBS:
        f = ROOT / j.out if j.out else None
        if f and f.exists():
            j.last = f.stat().st_mtime
    stop, al = [], Alerts()
    signal.signal(signal.SIGTERM, lambda *_: stop.append(1))
    while not stop:
        now = time.time()
        for j in JOBS:                                       # in parallelo: un lavoro lungo non fa aspettare gli altri
            if j.p is not None:
                before = j.fails
                if finish(j, now) is not None and (m := news(j, before)):
                    al.send(m[1], m[0])
            elif due(j, now):
                start(j)
        time.sleep(1)
    for j in JOBS:
        if j.p is not None and j.p.poll() is None:
            os.killpg(j.p.pid, signal.SIGTERM)


if __name__ == "__main__":
    sys.exit(main())
