"""Su quale macchina gira il desk. Una sola alla volta: due farebbero ogni operazione due volte.

Ogni installazione ha un nome inventato a caso, che non viaggia con il desk. Il ponte in cloud ricorda di chi è il turno, e chi non lo ha si ferma.
Lo usano anche il supervisore e la riga di comando: qui basta la libreria standard.
"""
from __future__ import annotations

import contextlib
import json
import os
import secrets
import time
from pathlib import Path

VAR = Path(__file__).resolve().parents[2] / "var"
MOVED, GIVE = 4, 5                                           # codici di uscita: «il desk è di un'altra macchina», «una macchina nuova lo aspetta»


def read(f: Path) -> dict | None:
    try:
        return json.loads(f.read_text())
    except FileNotFoundError:
        return None


def write(f: Path, x: dict, new: bool = False) -> None:
    """Un file di stato che legge solo chi fa girare il desk: c'è tutto o non c'è. Con `new`, se esiste già resta com'è."""
    f.parent.mkdir(parents=True, exist_ok=True)
    t = f.with_suffix(f".{os.getpid()}.tmp")
    t.touch(mode=0o600)
    t.write_text(json.dumps(x))
    if new:
        with contextlib.suppress(FileExistsError):
            os.link(t, f)
        t.unlink()
    else:
        os.replace(t, f)


def is_desk(pid: int) -> bool:
    """Se quel processo è un desk acceso. Il numero da solo non basta: dopo un blackout può essere già di un altro programma."""
    try:
        return b"\0desk\0up" in Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False


def awake(f: Path) -> int | None:
    """Il processo principale del desk che ha scritto il proprio numero in questo file, se è ancora acceso."""
    try:
        pid = int(f.read_text())
    except (OSError, ValueError):
        return None
    return pid if pid != os.getpid() and is_desk(pid) else None


def here(var: Path = VAR) -> str:
    f = var / "state/place.json"
    if read(f) is None:
        write(f, {"id": secrets.token_hex(8)}, new=True)     # due processi insieme devono finire con lo stesso nome
    return read(f)["id"]


def moved(var: Path = VAR) -> dict | None:
    return read(var / "state/moved.json")


def arriving(var: Path = VAR) -> Path:
    """C'è mentre il desk arriva da un'altra macchina: finché c'è qui non si parte, perché i file possono essere al loro posto solo a metà."""
    return var / "move/arriving"


def leave(var: Path, why: str) -> None:
    """Il desk è altrove: da qui non riparte più, finché qualcuno non ce lo riporta."""
    write(var / "state/moved.json", {"ts": time.time(), "why": why})


def farewell(var: Path = VAR) -> str:
    """Cosa dire a chi dà un comando a un desk che qui non c'è più, o non c'è ancora. Vuoto se c'è."""
    if m := moved(var):
        return f"Questo desk si è spostato su un'altra macchina il {time.strftime('%d/%m alle %H:%M', time.gmtime(m['ts']))} UTC, e qui è spento. " \
               "I comandi vanno dati là, o dal telefono. Per riportarlo qui: python -m desk arriva"
    if arriving(var).exists():
        return f"Il trasloco del desk su questa macchina non è finito: python -m desk arriva. Per rinunciare si cancella {arriving(var)}"
    return ""
