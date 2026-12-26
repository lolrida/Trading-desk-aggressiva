"""Portafogli a pesi: un calcolatore scrive i pesi in un file, qui si portano le posizioni a quei pesi.

Momentum, sciame e fabbrica non hanno fretta: si mettono in coda al miglior prezzo, dove la commissione è un terzo, e solo dopo
dieci minuti il resto va a mercato. Chi deve uscire (pesi scaduti, panchina, limiti di perdita, kill) va a mercato subito.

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
    patience = 0.0                                       # secondi in coda prima di andare a mercato. 0: subito a mercato
    chase = 15.0                                         # almeno questi secondi fra un ordine in coda e il successivo, sullo stesso strumento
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
        self.wait: dict[str, list[float]] = {}           # strumento -> [inizio, quantità da raggiungere, ultimo ordine]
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

    # ------------------------------------------------------------------ ordini pazienti
    def _hurry(self) -> None:
        """Niente più attese: si tolgono gli ordini in coda."""
        self.wait.clear()
        for o in self.d.working(self):
            if o.kind == "maker":
                self.d.cancel(o.oid, "non si aspetta più")

    def _work(self, i: str, now: float, why: str) -> None:
        """Un passo verso la quantità decisa: in coda al miglior prezzo, e a tempo scaduto a mercato."""
        t0, goal, last = self.wait[i]
        d, m = goal - self.pos(i), self.d.lg.marks[i]
        s = 1 if d > 0 else -1
        best = m.bid if s > 0 else m.ask
        late, small = now - t0 >= self.patience, abs(d) * m.mid < self.d.risk.D.min_order_usd
        mine = self.d.working(self, i)
        for o in mine:
            if o.kind != "maker":
                continue
            if late or small or o.side != s:
                self.d.cancel(o.oid, "tempo scaduto: il resto va a mercato" if late else "quantità già raggiunta")
            elif s * (best / o.px - 1) > 1e-9 and now - last >= self.chase:
                self.d.cancel(o.oid, "il prezzo si è allontanato: mi rimetto in coda")
        if mine:
            return                                       # finché l'ordine non è chiuso davvero non se ne manda un altro: si comprerebbe due volte
        if small:
            del self.wait[i]
            if not goal and d:                           # si sta uscendo: l'ultimo pezzetto si chiude subito, in coda non lo prenderebbero
                self.d.target(self, i, 0.0, f"{self.label}: chiudo il resto")
            return
        if late:
            if now - last >= 5:
                self.wait[i][2] = now
                self.d.target(self, i, goal, f"{self.label}: dopo {self.patience / 60:.0f} minuti in coda il resto va a mercato")
            return
        r = self.d.risk
        if now - last < self.chase or sum(now - x < 60 for x in r.order_ts) > r.D.max_orders_per_min / 2:      # chi aspetta non toglie spazio a chi deve chiudere
            return
        cur = self.pos(i)
        close = cur * s < 0                              # prima si chiude, poi al giro dopo si apre dall'altra parte
        self.wait[i][2] = now
        self.d.send(self, i, s, min(abs(d), abs(cur)) if close else abs(d), why, px=best, kind="maker", reduce_only=close)

    def on_second(self, now: float) -> None:
        if self.name in self.d.risk.disabled:            # fermata dal limite di perdita: a chiudere pensa il desk, a mercato
            self._hurry()
        for i in list(self.wait):
            self._work(i, now, f"{self.label}: in coda al miglior prezzo, verso {self.w.get(i, 0.0):+.1%} del budget")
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
            self._hurry()
            for (s, i), p in list(self.d.lg.pos.items()):
                if s == self.name and p.qty:
                    self.d.target(self, i, 0.0, "segnale scaduto")
            return
        self._warned = False
        B = self.budget()
        if B <= 0:                                       # in panchina si esce subito
            self._hurry()
        lg = self.d.lg
        self.goal = {i: g for i, g in self.goal.items() if self.w.get(i)}
        held = {i for (s, i), p in lg.pos.items() if s == self.name and p.qty}
        todo = 0
        for i in held | set(self.w) | set(self.wait):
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
            if i in self.wait:
                if abs(tgt - self.wait[i][1]) * m.mid < lim:      # si aspetta ancora la quantità decisa all'inizio: seguirla a ogni prezzo non finirebbe mai
                    todo += 1
                    continue
                self.wait[i][:2] = now, tgt              # decisione nuova: l'ordine in coda, se è dal lato sbagliato o troppo grande, si toglie
                for o in self.d.working(self, i):
                    self.d.cancel(o.oid, "è cambiata la quantità da raggiungere")
                todo += 1
                continue
            if gap < lim and not (tgt == 0 and cur):
                continue
            todo += 1
            if self.patience and B > 0 and self.name not in self.d.risk.disabled:
                self.wait[i] = [now, tgt, 0.0]
                continue
            self.d.target(self, i, tgt, f"{self.label}: peso {self.w.get(i, 0.0):+.1%} del budget di ${B:,.0f}")
        if not todo:
            self.done = self.decision


class Momentum(Portfolio):
    name = label = "momentum"
    patience = 600.0
    evidence = "holdout 2020-21: Sharpe 1,94, +75%/anno a leva 1; 2022-26: Sharpe 1,16, drawdown 36%"

    def __init__(self, path: Path = ROOT / "var/signals/momentum.json") -> None:
        super().__init__(path, max_age_h=36)


class Factory(Portfolio):
    name = label = "fabbrica"
    patience = 600.0
    evidence = "formule che hanno superato ricerca, validazione, costi di stress e holdout 2020-21 al netto del momentum"

    def __init__(self, path: Path = ROOT / "var/signals/fabbrica.json") -> None:
        super().__init__(path, max_age_h=12)


class Swarm(Portfolio):
    name = label = "sciame"
    patience = 600.0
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
