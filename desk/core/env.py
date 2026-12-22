"""Lettura del file .env del desk. Ogni processo prende solo le chiavi che gli servono."""
from __future__ import annotations

from pathlib import Path

ENV = Path(__file__).resolve().parents[2] / ".env"


def dotenv(path: Path | None = None, only: tuple[str, ...] = ()) -> dict[str, str]:
    """{nome: valore} delle righe compilate; `only` limita la lettura a quei nomi."""
    path = path or ENV
    e = {}
    if path.exists():
        for line in path.read_text().splitlines():
            k, s, v = line.strip().partition("=")
            if s and not k.startswith("#") and v.strip() and (not only or k.strip() in only):
                e[k.strip()] = v.strip().strip("'\"")
    return e
