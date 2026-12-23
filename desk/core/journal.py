"""Journal append-only: ogni decisione finisce su disco con il suo motivo.

La scrittura avviene in un thread separato, così il percorso caldo paga solo un append in coda.
"""
from __future__ import annotations

import queue
import threading
import time
from collections import deque
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

import orjson

ROOT = Path(__file__).resolve().parents[2]


def recent(ring, important: int = 60, routine: int = 30) -> list[dict]:
    """Ultime voci per la dashboard: le quote passive sono centinaia al minuto e non devono coprire il resto."""
    a, b = [], []
    for e in reversed(ring):
        r = e["kind"] == "cancel" or (e["kind"] == "order" and e.get("order") == "maker")
        q, n = (b, routine) if r else (a, important)
        if len(q) < n:
            q.append(e)
        elif len(a) >= important and len(b) >= routine:
            break
    return sorted(a + b, key=lambda e: e["ts"])


class Tail:
    """Segue i journal su disco: a ogni chiamata, le righe intere arrivate nel frattempo. Parte dalla fine, o dagli ultimi `back` byte di ogni file."""

    def __init__(self, folder: Path | str, back: int = 0):
        self.dir, self.pos = Path(folder), {}
        for f in self.dir.glob("*.jsonl"):
            try:
                self.pos[f] = max(0, f.stat().st_size - back) if back else f.stat().st_size
            except OSError:                                  # compresso dalla pulizia proprio adesso
                pass

    def lines(self, most: int = 8_000_000) -> Iterator[tuple[str, bytes]]:
        """(nodo, riga). Le righe non sono ancora lette come JSON: una troncata deve poter essere saltata senza perdere le altre."""
        for f in sorted(self.dir.glob("*.jsonl")):
            try:
                a, b = self.pos.get(f, 0), f.stat().st_size
                if b <= a:
                    continue
                with f.open("rb") as h:
                    h.seek(a)
                    chunk = h.read(min(b - a, most))
            except OSError:                                  # compresso dalla pulizia proprio adesso
                self.pos.pop(f, None)
                continue
            cut = chunk.rfind(b"\n") + 1
            self.pos[f] = a + cut
            for line in chunk[:cut].splitlines():
                yield f.stem.split("-")[0], line


class Journal:
    def __init__(self, folder: Path | str = ROOT / "var/journal", name: str = "desk", ring: int = 4000):
        self.dir = Path(folder)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.name = name
        self.ring: deque = deque(maxlen=ring)
        self.q: queue.SimpleQueue = queue.SimpleQueue()
        self.counts: dict[str, int] = {}
        self._stop = False
        self._t = threading.Thread(target=self._run, daemon=True, name="journal")
        self._t.start()

    def log(self, kind: str, reason: str, **data) -> dict:
        if not reason:
            raise ValueError("ogni voce del journal richiede un motivo")
        rec = {"ts": time.time(), "kind": kind, "reason": reason, **data}
        self.ring.append(rec)
        self.counts[kind] = self.counts.get(kind, 0) + 1
        self.q.put(rec)
        return rec

    def _path(self) -> Path:
        return self.dir / f"{self.name}-{datetime.now(timezone.utc):%Y%m%d}.jsonl"

    def _run(self) -> None:
        while True:
            rec = self.q.get()
            if rec is None:
                return
            batch = [rec]
            while len(batch) < 500:
                try:
                    r = self.q.get_nowait()
                except queue.Empty:
                    break
                if r is None:
                    self._stop = True
                    break
                batch.append(r)
            with open(self._path(), "ab") as f:
                f.write(b"".join(orjson.dumps(r, default=str, option=orjson.OPT_SERIALIZE_NUMPY) + b"\n" for r in batch))
            if self._stop:
                return

    def close(self) -> None:
        self.q.put(None)
        self._t.join(timeout=5)
