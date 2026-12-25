"""Freno sul rischio totale: se le strategie insieme oscillano troppo, tutte le taglie scendono in proporzione. Non le alza mai.

L'oscillazione del desk si stima dai rendimenti giornalieri delle strategie nell'ultimo anno, presi alle taglie di adesso:
quando una strategia sale di stadio, o due cominciano a muoversi insieme, il freno se ne accorge subito. All'inizio l'anno
viene dallo storico (config/freno.json, scritto da desk.research.brake); poi lo sostituiscono i giorni veri del desk.
La soglia è in limits.py. I limiti di perdita restano com'erano: il freno serve ad arrivarci più di rado.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

DAYS = 365
MIN_DAYS = 90


class Brake:
    def __init__(self, target: float, seed: dict[str, dict[int, float]] | None = None) -> None:
        self.target = target
        self.r = {k: dict(v) for k, v in (seed or {}).items()}      # strategia -> giorno -> rendimento sul nozionale a disposizione
        self.live: dict[str, dict[int, float]] = {}                 # la parte vissuta dal desk: è quella che si salva
        self._cov: dict[tuple[str, str], float] | None = None

    @classmethod
    def from_file(cls, target: float, f: Path) -> Brake:
        d = json.loads(f.read_text())
        return cls(target, {k: {x["dal"] + i: v for i, v in enumerate(x["r"])} for k, x in d["strategie"].items()})

    def add(self, name: str, day: int, r: float) -> None:
        if name in self.r and math.isfinite(r):                     # chi non ha uno storico resta fuori dalla stima: pochi giorni non dicono quanto oscilla
            self.r[name][day] = self.live.setdefault(name, {})[day] = r
            for d in (self.r[name], self.live[name]):
                for k in [k for k in d if k <= day - DAYS]:
                    del d[k]
            self._cov = None

    def cov(self) -> dict[tuple[str, str], float]:
        if self._cov is None:
            self._cov, names = {}, sorted(self.r)
            for i, a in enumerate(names):
                for b in names[i:]:
                    k = self.r[a].keys() & self.r[b].keys()
                    if len(k) < MIN_DAYS:
                        continue
                    x, y = [self.r[a][d] for d in k], [self.r[b][d] for d in k]
                    mx, my = sum(x) / len(k), sum(y) / len(k)
                    self._cov[a, b] = self._cov[b, a] = sum((u - mx) * (v - my) for u, v in zip(x, y)) / len(k)
        return self._cov

    def vol(self, size: dict[str, float]) -> float:
        """Oscillazione giornaliera del desk, in frazione dell'equity. size: nozionale / equity di ogni strategia, prima del freno."""
        c = self.cov()
        return math.sqrt(max(0.0, sum(u * v * c.get((a, b), 0.0) for a, u in size.items() for b, v in size.items())))

    def scale(self, size: dict[str, float]) -> float:
        v = self.vol(size)
        return min(1.0, self.target / v) if v > 0 else 1.0

    def dump(self) -> dict:
        return {k: list(v.items()) for k, v in self.live.items()}

    def load(self, d: dict) -> None:
        for k, v in d.items():
            for day, r in sorted(v):
                self.add(k, int(day), float(r))
