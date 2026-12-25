"""Portafogli a pesi: un calcolatore scrive i pesi in un file, qui si portano le posizioni a quei pesi con ordini a mercato.

Momentum: Sharpe 1,94 sul 2020-2021 (campione tenuto da parte e dichiarato prima), 1,16 sul 2022-2026. A leva piena
però il drawdown storico è del 36%: per questo la base è 0,8x, il moltiplicatore non supera 1 e la panchina scatta
al 12% di perdita.
Sciame: il comitato di sei agenti (desk.swarm), una decisione al giorno su BTC ed ETH.
Ombra: gli agenti che non si possono verificare sul passato, solo dopo che i voti dal vivo li hanno promossi.
Rimbalzo: compra i crolli estremi e aspetta che l'RSI torni a metà (desk.research.crash). Quasi sempre ferma.
Fabbrica: le formule che hanno superato tutte le prove di desk.research.factory, a pesi uguali.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from ..core.desk import Alpha

ROOT = Path(__file__).resolve().parents[2]


class Portfolio(Alpha):
    observe = "daily"
    gross = 0.8
    max_mult = 1.0
    max_dd = 0.12
    gap = 0.02                                           # scostamento dal peso, in frazione del budget, sotto cui non si tocca nulla
    fixed = False                                        # True: la quantità si decide quando cambia il peso, poi resta ferma
    label = "portafoglio"

    def __init__(self, path: Path, *, max_age_h: float) -> None:
        self.path, self.max_age = path, max_age_h * 3600
        self.w: dict[str, float] = {}
        self.watch: list[str] = []                       # da ascoltare anche senza posizione
        self.goal: dict[str, tuple[float, float]] = {}   # (peso, quantità) decisi al cambio di segnale, quando la quantità è ferma
        self.decision = 0
        self.ts = 0.0
        self.done = 0                                    # decisione già portata a termine
        self._mt = 0.0
        self._next = 0.0
        self._warned = False
        self.read()
        self.instruments = tuple(self.w)

    def read(self) -> bool:
        try:
            mt = self.path.stat().st_mtime
            if mt == self._mt:
                return False
            x = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return False
        new = x["decision"] != self.decision
        self._mt, self.w, self.decision, self.ts, self.watch = mt, x["weights"], x["decision"], x["ts"], x.get("watch", [])
        return new

    def on_second(self, now: float) -> None:
        if now < self._next:
            return
        self._next = now + 5
        if self.read():
            self.d.j.log("signal", f"nuovi pesi, {self.label}: {len(self.w)} posizioni", strategy=self.name, weights=self.w)
        if not self.decision:                            # nessun segnale mai letto. Pesi vuoti invece vogliono dire: chiudi tutto
            return
        if time.time() - self.ts > self.max_age:
            if not self._warned:
                self._warned = True
                self.d.j.log("stale_signal", f"pesi vecchi, {self.label}: chiudo, meglio fermi che ciechi", strategy=self.name)
            for (s, i), p in list(self.d.lg.pos.items()):
                if s == self.name and p.qty:
                    self.d.target(self, i, 0.0, "segnale scaduto")
            return
        self._warned = False
        B = self.budget()
        lg = self.d.lg
        self.goal = {i: g for i, g in self.goal.items() if self.w.get(i)}
        held = {i for (s, i), p in lg.pos.items() if s == self.name and p.qty}
        todo = 0
        for i in held | set(self.w):
            m = lg.marks.get(i)
            if m is None or m.mid <= 0:
                todo += 1
                continue
            w, cur = self.w.get(i, 0.0), self.pos(i)
            tgt = w * B / m.mid
            if self.fixed and w:                         # mai comprare ancora solo perché il prezzo è sceso
                g = self.goal.get(i)
                if g is None or g[0] != w:               # dopo un riavvio la posizione c'è già: si tiene quella
                    g = self.goal[i] = (w, cur if g is None and cur else tgt)
                tgt = g[1]
            gap = abs(tgt - cur) * m.mid
            # si ribilancia una volta per decisione; fuori orario si corregge solo uno scostamento grosso
            lim = max(25.0, self.gap * B) if self.done != self.decision else max(100.0, 0.10 * B)
            if gap < lim and not (tgt == 0 and cur):
                continue
            todo += 1
            self.d.target(self, i, tgt, f"{self.label}: peso {self.w.get(i, 0.0):+.1%} del budget di ${B:,.0f}")
        if not todo:
            self.done = self.decision


class Momentum(Portfolio):
    name = label = "momentum"
    evidence = "holdout 2020-21: Sharpe 1,94, +75%/anno a leva 1; 2022-26: Sharpe 1,16, drawdown 36%"

    def __init__(self, path: Path = ROOT / "var/signals/momentum.json") -> None:
        super().__init__(path, max_age_h=36)


class Factory(Portfolio):
    name = label = "fabbrica"
    evidence = "formule che hanno superato ricerca, validazione, costi di stress e holdout 2020-21 al netto del momentum"

    def __init__(self, path: Path = ROOT / "var/signals/fabbrica.json") -> None:
        super().__init__(path, max_age_h=12)


class Swarm(Portfolio):
    name = label = "sciame"
    evidence = "comitato di 6 agenti su BTC ed ETH, netto: Sharpe 1,22 nel 2020-23 e 1,46 nel 2024-26 (1,20 a costi doppi), correlazione 0,2 col trend e zero con Bitcoin, drawdown 33%, 2025 in lieve perdita"

    def __init__(self, path: Path = ROOT / "var/signals/sciame.json") -> None:
        super().__init__(path, max_age_h=36)


class Shadow(Portfolio):
    name = label = "ombra"
    gross = 0.3
    max_dd = 0.02
    evidence = "agenti promossi solo dai voti dal vivo, al netto dei costi: finché nessuno convince non apre posizioni"

    def __init__(self, path: Path = ROOT / "var/signals/ombra.json") -> None:
        super().__init__(path, max_age_h=0.5)


class Rebound(Portfolio):
    name = label = "rimbalzo"
    # Sempre 0,2 volte il capitale, in ogni stadio. Di più è peggio: nei crolli il prezzo scende ancora prima di risalire, e il
    # limite del 2% sulla perdita di giornata chiuderebbe tutto sul minimo. Il 10/10/2025 a 0,5 volte un +32% diventava una perdita.
    gross = 0.8
    max_mult = 0.25
    gap = 0.005
    max_dd = 0.03
    fixed = True
    evidence = ("compra i crolli estremi delle 13 monete più scambiate, scelte mese per mese e delistate comprese: Sharpe 1,13 nel 2020-22 e 0,86 nel 2023-26. "
                "A 0,2 volte il capitale il limite di perdita di giornata non sarebbe mai scattato: circa +5% l'anno. "
                "Il 69% del guadagno viene da 5 giorni; con esecuzione lenta e cara resta quasi zero fuori dai crolli più grandi")

    def __init__(self, path: Path = ROOT / "var/signals/rimbalzo.json") -> None:
        super().__init__(path, max_age_h=3)              # in un crollo l'API può tacere: chiudere subito sarebbe il momento peggiore
        self.instruments = tuple(self.watch)             # già sottoscritti: in un crollo non c'è tempo
