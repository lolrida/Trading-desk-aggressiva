"""Pulizia oraria: tiene il disco sotto controllo su un desk acceso per mesi.

    python -m desk.ops.cleanup

Il nastro dei prezzi tiene i dati più recenti fino a DESK_TAPE_GB (4 GB se non detto altrimenti). Il registro delle decisioni non si
butta: dopo due giorni si comprime, e si cancella dopo un anno. Se il disco sta finendo il nastro è il primo a cedere spazio.
"""
from __future__ import annotations

import gzip
import os
import shutil
import time
from pathlib import Path

from ..core.env import dotenv

ROOT = Path(__file__).resolve().parents[2]
VAR = ROOT / "var"
DAY = 86400.0
LOW = 3e9            # sotto questi byte liberi il nastro si riduce a un quarto
HIST_MAX = 60_000    # righe dello storico che la dashboard sa mostrare


def tape(folder: Path, limit: float) -> float:
    """Cancella i file più vecchi del catalogo finché non rientra nel limite. Ritorna i byte liberati."""
    fs = []
    for f in (folder / "catalog").rglob("*"):
        try:
            s = f.stat()
        except OSError:                                      # promosso o rimosso proprio adesso
            continue
        if f.is_file():
            fs.append((s.st_mtime, s.st_blocks * 512, f))
    total, freed = sum(x[1] for x in fs), 0.0
    if total <= limit:
        return 0.0
    for _, size, f in sorted(fs, key=lambda x: x[0]):
        if total - freed <= 0.9 * limit:                     # un po' di margine, per non ripassare ogni ora per pochi file
            break
        f.unlink(missing_ok=True)
        freed += size
    return freed


def journal(folder: Path, now: float) -> int:
    n = 0
    for f in folder.glob("*.jsonl"):
        if now - f.stat().st_mtime > 2 * DAY:
            z, t = f.with_suffix(".jsonl.gz"), f.stat().st_mtime
            tmp = z.with_suffix(".tmp")
            with f.open("rb") as a, gzip.open(tmp, "wb") as b:
                shutil.copyfileobj(a, b)
            os.replace(tmp, z)
            os.utime(z, (t, t))
            f.unlink()
            n += 1
    return n + old(folder, "*.jsonl.gz", 365, now)


def old(folder: Path, pattern: str, days: float, now: float) -> int:
    n = 0
    for f in folder.glob(pattern):
        if now - f.stat().st_mtime > days * DAY:
            f.unlink()
            n += 1
    return n


def history(f: Path) -> None:
    """La dashboard ne mostra le ultime 60.000 righe, circa dieci giorni: oltre il doppio si taglia."""
    if f.exists() and f.stat().st_size > 5e6:
        x = f.read_bytes().splitlines(keepends=True)
        if len(x) > 2 * HIST_MAX:
            tmp = f.with_suffix(".tmp")
            tmp.write_bytes(b"".join(x[-HIST_MAX:]))
            os.replace(tmp, f)


def main() -> None:
    now, free = time.time(), shutil.disk_usage(VAR).free
    gb = float(dotenv(only=("DESK_TAPE_GB",)).get("DESK_TAPE_GB") or 4)
    freed = tape(VAR / "tape", gb * 1e9 * (0.25 if free < LOW else 1.0))
    n = journal(VAR / "journal", now) + old(VAR / "rewards", "*.parquet", 30, now)
    history(VAR / "state/history.jsonl")
    print(f"liberi {shutil.disk_usage(VAR).free / 1e9:.1f} GB, nastro ridotto di {freed / 1e6:.0f} MB, {n} file compressi o tolti")


if __name__ == "__main__":
    main()
