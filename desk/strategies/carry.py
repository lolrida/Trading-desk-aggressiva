"""Funding dei perpetual azionari incassato senza scommettere sul prezzo: perpetual venduto su Hyperliquid, azione vera comprata su Alpaca.

Le due gambe vivono in due processi e si parlano solo attraverso i file di stato. Comanda sempre una sola gamba alla volta:
- nella mezz'ora dopo la decisione delle 15:50 di New York comanda il perpetual, e le azioni lo seguono;
- in ogni altro momento comandano le azioni, che di notte non si possono muovere, e il perpetual resta pari a loro;
- se l'altro nodo non risponde non si tocca nulla: le posizioni ci sono ancora, siamo noi a non vederle.
Senza le chiavi Alpaca l'altro nodo non esiste e la strategia resta ferma.
"""
from __future__ import annotations

import math
from pathlib import Path

import orjson

from ..core.desk import Alpha
from .momentum import ROOT, Portfolio

STATE = ROOT / "var/state"
SIGNAL = ROOT / "var/signals/carry.json"
WINDOW = 1800.0                                          # secondi dopo la decisione in cui si entra e si esce
FRESH = 30.0


def perp(i: str) -> str:
    return f"xyz:{i.removesuffix('.ALPACA')}-USD-PERP.HYPERLIQUID"


def share(i: str) -> str:
    return i.removeprefix("xyz:").removesuffix("-USD-PERP.HYPERLIQUID") + ".ALPACA"


def snapshot(path: Path, now: float) -> dict | None:
    """Stato dell'altro nodo, solo se è di adesso."""
    try:
        x = orjson.loads(path.read_bytes())
        return x if abs(now - x["ts"]) < FRESH else None
    except (OSError, ValueError, KeyError):
        return None


class Carry(Portfolio):
    """La gamba corta. È anche quella che tiene i conti della coppia: osservazioni e limiti di perdita guardano le due gambe insieme."""
    name = label = "carry"
    observe = "custom"                                   # un'osservazione per seduta, con tutte e due le gambe
    gross = 0.33                                         # a taglia piena è il capitale del nodo Alpaca
    evidence = "funding azionario coperto con l'azione: +11,9% annuo netto sul nozionale in cinque mesi mai guardati prima, +10,9% a costi doppi; a dicembre 4,7%"

    def __init__(self, path: Path = SIGNAL, other: Path = STATE / "status-alpaca.json") -> None:
        super().__init__(path, max_age_h=0)
        self.other = other
        self.seen: dict | None = None                    # ultimo stato visto dell'altro nodo
        self.raw = 0.0                                   # il guadagno delle azioni, com'è nei conti dell'altro nodo
        self.S: dict[str, dict] = {}                     # le azioni che abbiamo, col nome del loro perpetual
        self.k: dict[str, float] = {}                    # prezzo dell'azione diviso prezzo del perpetual, in media sull'ultimo minuto di borsa aperta

    def on_second(self, now: float) -> None:
        if now < self._next:
            return
        self._next = now + 3
        new, o = self.read(), snapshot(self.other, now)
        if o is None:
            return
        self.seen = o
        S = self.S = {perp(p["instrument"]): p for p in o["positions"] if p["strategy"] == self.name}
        px = {perp(i): x for i, x in o["venue"]["px"].items()}
        self.raw = next((s["pnl"] for s in o["strategies"] if s["name"] == self.name), 0.0)
        self.watch = sorted(S)
        for i, p in S.items():
            m = self.d.lg.marks.get(i)
            if m and m.mid > 0 and (i not in self.k or o["venue"]["open"] and i in px and o["ts"] - px[i][1] < 120):
                r = p["mark"] / m.mid
                self.k[i] = self.k.get(i, r) + 0.1 * (r - self.k.get(i, r))      # poco per volta: un salto arriva prima su un prezzo che sull'altro
        live = o["venue"]["open"] and o["venue"]["link"] and not o["kill"]
        lead = live and 0 <= now - self.ts < WINDOW
        if new:
            self.goal = {}
            self.d.j.log("signal", f"nuova decisione, {self.label}: {len(self.w)} titoli" + ("" if lead else ", borsa chiusa: nessun cambio"), strategy=self.name, weights=self.w)
            if lead:
                self.score(now)
        held = {i for (s, i), p in self.d.lg.pos.items() if s == self.name and p.qty}
        for i in held | set(S) | (set(self.w) if lead else set()):
            m, n = self.d.lg.marks.get(i), S[i]["qty"] if i in S else 0.0
            if m is None or m.mid <= 0:
                continue
            tgt, why = -n, "il perpetual resta pari alle azioni in portafoglio"
            if lead:
                if i not in self.goal:
                    q = 0.0
                    if self.w.get(i):                    # chi c'è già resta com'è; chi entra deve avere un'azione che costa come il suo perpetual
                        same = i in px and now - px[i][1] < 120 and abs(m.mid / px[i][0] - 1) < 0.05
                        q = n or (round(abs(self.w[i]) * self.budget() / m.mid) if same else 0.0)
                    self.goal[i] = (self.w.get(i, 0.0), -q)
                tgt = self.goal[i][1]
                why = f"{self.label}: vendo il perpetual, il funding rende più del 12% annuo" if tgt else f"{self.label}: il funding non rende più abbastanza, chiudo"
            if abs(tgt - self.pos(i)) > 1e-9:
                self.d.target(self, i, tgt, why)

    def hedge_pnl(self, now: float) -> float | None:
        """Guadagno delle azioni al prezzo di adesso, stimato da quello del perpetual: la borsa chiude, il perpetual no."""
        if self.seen is None:
            return None
        mk = self.d.lg.marks
        return self.raw + sum(p["qty"] * (mk[i].mid * self.k[i] - p["mark"]) for i, p in self.S.items() if i in self.k and mk[i].mid > 0)

    def score(self, now: float) -> None:
        """Una volta per seduta, a borsa aperta: di notte la differenza fra i due prezzi è solo rumore."""
        pnl, g = self.d.lg.strategy_pnl(self.name) + self.raw, self.d.risk.exposure()["strategy"].get(self.name, 0.0)
        p0 = self.d._hour_mark.get(self.name)
        if g > 0 and p0:
            self.d.alloc.observe(self.name, 1e4 * (pnl - p0[0]) / g, pnl - p0[0], self.d.risk.equity(now))
        self.d._hour_mark[self.name] = (pnl, 0.0)


class Shares(Alpha):
    """La gamba lunga, nel nodo Alpaca: tante azioni quanti sono i perpetual venduti. Non decide nulla da sola."""
    name, observe, max_mult = "carry", "custom", 1.0
    evidence = "copertura del funding azionario: tante azioni quanti perpetual venduti"
    GONE = 300.0                                         # secondi senza perpetual dopo i quali anche l'azione se ne va

    def __init__(self, path: Path = SIGNAL, other: Path = STATE / "status-hl.json") -> None:
        self.path, self.other = path, other
        self._next = 0.0
        self.wait: dict[str, tuple[float, int]] = {}     # strumento -> (non prima di, tentativi)
        self.gone: dict[str, float] = {}
        self.even = False                                # le due gambe sono pari

    def on_second(self, now: float) -> None:
        if now < self._next:
            return
        self._next = now + 3
        o = snapshot(self.other, now)
        if o is None or now - o["started"] < 90:         # chi riparte non ha ancora rimesso le sue posizioni
            return
        P = {share(p["instrument"]): -p["qty"] for p in o["positions"] if p["strategy"] == self.name}
        H = {i: p.qty for (s, i), p in self.d.lg.pos.items() if s == self.name and p.qty}
        mid = {i: self.d.lg.marks[i].mid for i in {*P, *H} if i in self.d.lg.marks}
        self.even = sum(abs(P.get(i, 0.0) - H.get(i, 0.0)) * x for i, x in mid.items()) <= 100 + 0.1 * sum(H.get(i, 0.0) * x for i, x in mid.items())
        if not (self.d.b.open and self.d.b.link) or self.d.kill.tripped:
            return
        try:
            lead = 0 <= now - orjson.loads(self.path.read_bytes())["ts"] < WINDOW
        except (OSError, ValueError, KeyError):
            lead = False
        for i in mid:
            tgt, cur = float(math.floor(max(0.0, P.get(i, 0.0)) + 1e-6)), H.get(i, 0.0)
            if tgt:
                self.gone.pop(i, None)
            if tgt == cur:
                self.wait.pop(i, None)
                continue
            if not lead and (tgt or now - self.gone.setdefault(i, now) < self.GONE):
                continue
            t, k = self.wait.get(i, (0.0, 0))
            if now >= t:
                self.wait[i] = (now + min(600, 5 * 2 ** k), k + 1)      # dopo un rifiuto si riprova sempre più di rado
                self.d.target(self, i, tgt, f"copertura: su Hyperliquid ci sono {P.get(i, 0.0):g} perpetual venduti")

    def hedge_pnl(self, now: float) -> float | None:
        """Finché le gambe sono pari i limiti di perdita li guarda l'altro nodo. Se si sfasano, da lì in poi ogni dollaro conta anche qui."""
        return -self.d.lg.strategy_pnl(self.name) if self.even else None
