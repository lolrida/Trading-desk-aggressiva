"""Journal append-only: ogni decisione finisce su disco con il suo motivo.

La scrittura avviene in un thread separato, così il percorso caldo paga solo un append in coda.
"""
from __future__ import annotations

import queue
import threading
import time
from collections import deque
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
