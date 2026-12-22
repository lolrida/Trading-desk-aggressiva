"""Exchange Polymarket simulato sui book e sui trade veri. Implementa l'interfaccia `Broker` del desk.

Scelte prudenti, tutte contro di noi:
- un ordine passivo si mette in coda dietro a TUTTA la quantità visibile al suo prezzo;
- se un trade passa oltre il nostro prezzo siamo eseguiti per intero;
- le stampe contano su entrambi i token: chi compra NO a 0,40 colpisce chi compra SÌ a 0,60
  (sul websocket la stampa arriva una volta sola, dal lato di chi ha colpito);
- ordini e cancellazioni diventano effettivi solo dopo la latenza;
- la liquidità consumata da un nostro ordine a mercato non si riusa.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

from ..data.poly import Book, Market, fee

EPS = 1e-9
YES, NO = ":YES.POLYMARKET", ":NO.POLYMARKET"


@dataclass(slots=True)
class PaperOrder:
    oid: str
    iid: str
    side: int
    qty: float
    px: float
    kind: str
    live_at: float
    left: float
    ahead: float = 0.0
    live: bool = False
    cancel_at: float = 0.0
    born: float = 0.0


@dataclass
class Listing:
    """Un mercato quotabile: i suoi due token e le regole dei premi."""
    m: Market
    rate: float = 0.0              # premio in dollari al giorno
    v: float = 0.0                 # distanza massima dal mid che dà punti
    mn: float = 0.0                # quantità minima che dà punti
    event: str = ""
    meta: dict = field(default_factory=dict)

    @property
    def yes(self) -> str:
        return self.m.slug + YES

    @property
    def no(self) -> str:
        return self.m.slug + NO


def points(v: float, d: float) -> float:
    return ((v - d) / v) ** 2 if v > 0 and -EPS <= d < v else 0.0


def cutoff_mid(b: Book, mn: float) -> float:
    """Mid calcolato solo sui livelli con almeno la quantità minima (regola ufficiale), o sul book intero se non ce ne sono."""
    bid = max((p for p, s in b.bids.items() if s >= mn), default=0.0) or max(b.bids, default=0.0)
    ask = min((p for p, s in b.asks.items() if s >= mn), default=0.0) or min(b.asks, default=0.0)
    return (bid + ask) / 2 if bid > 0 and ask > 0 else 0.0


def qmin(q1: float, q2: float, mid: float) -> float:
    lo, hi = min(q1, q2), max(q1, q2)
    return max(lo, hi / 3) if 0.1 <= mid <= 0.9 else lo


def crowd(b: Book, v: float, mn: float, mid: float) -> float:
    """Massimo punteggio totale che gli altri possono avere col book visibile: il denominatore meno favorevole a noi."""
    q1 = sum(points(v, mid - p) * s for p, s in b.bids.items() if s >= mn)
    q2 = sum(points(v, p - mid) * s for p, s in b.asks.items() if s >= mn)
    lo, hi = min(q1, q2), max(q1, q2)
    return lo + (hi - lo) / 3 if 0.1 <= mid <= 0.9 else lo


class PolyPaper:
    def __init__(self, cash: float, *, latency: float = 0.6, clock=time.time) -> None:
        self.cash, self.lat, self.clock = float(cash), latency, clock
        self.desk = None
        self.books: dict[str, Book] = {}              # iid -> book vero
        self.ls: dict[str, Listing] = {}              # slug -> mercato
        self.by: dict[str, Listing] = {}              # iid -> mercato
        self.tok: dict[str, str] = {}                 # token -> iid
        self.hold: dict[str, float] = {}
        self.o: dict[str, PaperOrder] = {}
        self.on: dict[str, set[str]] = {}             # iid -> ordini vivi
        self.eaten: dict[tuple[str, float], tuple[float, float]] = {}
        self.accrued: dict[str, float] = {}           # slug -> premi maturati oggi, non ancora pagati
        self.paid = 0.0
        self.dropped = 0.0                            # maturato perso perché sotto il minimo di 1 $
        self.share: dict[str, float] = {}             # slug -> ultima quota campionata
        self.samples = 0

    # ------------------------------------------------------------------ anagrafica
    def add(self, l: Listing) -> None:
        self.ls[l.m.slug] = l
        for tok, iid in ((l.m.up, l.yes), (l.m.dn, l.no)):
            self.tok[tok] = iid
            self.by[iid] = l
            self.books.setdefault(iid, Book())
            self.on.setdefault(iid, set())

    def drop(self, slug: str) -> None:
        l = self.ls.pop(slug, None)
        if l:
            for tok, iid in ((l.m.up, l.yes), (l.m.dn, l.no)):
                self.tok.pop(tok, None)
                self.by.pop(iid, None)
                self.books.pop(iid, None)
                self.on.pop(iid, None)

    @staticmethod
    def twin(iid: str) -> str:
        return iid[:-len(YES)] + NO if iid.endswith(YES) else iid[:-len(NO)] + YES

    # ------------------------------------------------------------------ Broker
    def now(self) -> float:
        return self.clock()

    def quantize(self, iid: str, side: int, qty: float, px: float, kind: str) -> tuple[float, float]:
        l = self.by.get(iid)
        if l is None:
            return 0.0, 0.0
        t = l.m.tick
        n = px / t
        # un ordine passivo non deve mai diventare più aggressivo per colpa dell'arrotondamento
        k = math.floor(n + 1e-6) if (side > 0) == (kind == "maker") else math.ceil(n - 1e-6)
        p = round(min(1 - t, max(t, k * t)), 6)
        q = math.floor(qty * 100 + 1e-6) / 100
        return (q if q >= (l.m.min_size if kind == "maker" else 0.01) else 0.0), p

    def submit(self, oid: str, iid: str, side: int, qty: float, px: float, kind: str, reduce_only: bool) -> None:
        now = self.clock()
        self.o[oid] = PaperOrder(oid, iid, side, qty, px, kind, now + self.lat, qty, born=now)

    def cancel(self, oid: str) -> None:
        o = self.o.get(oid)
        if o and not o.cancel_at:
            o.cancel_at = self.clock() + self.lat

    # ------------------------------------------------------------------ mercato
    def _fill(self, o: PaperOrder, q: float, px: float, maker: bool) -> None:
        q = min(q, o.left)
        if q <= EPS:
            return
        l = self.by[o.iid]
        c = 0.0 if maker else q * fee(px, l.m.rate)
        o.left -= q
        self.cash -= o.side * q * px + c
        self.hold[o.iid] = self.hold.get(o.iid, 0.0) + o.side * q
        if abs(self.hold[o.iid]) < EPS:
            del self.hold[o.iid]
        if o.left <= EPS:
            self._gone(o)
        self.desk.on_fill(o.oid, q, px, c, maker)

    def _gone(self, o: PaperOrder) -> None:
        self.o.pop(o.oid, None)
        s = self.on.get(o.iid)
        if s:
            s.discard(o.oid)

    def _print(self, iid: str, side: int, px: float, sz: float) -> None:
        """Un taker ha scambiato `sz` a `px` sul token `iid` nel verso `side`: chi di noi sarebbe stato eseguito?"""
        for oid in list(self.on.get(iid, ())):
            o = self.o.get(oid)
            if o is None or o.side == side:
                continue
            thru = (o.px - px) * o.side                   # quanto la stampa è passata oltre il nostro prezzo
            if thru > EPS:
                self._fill(o, o.left, o.px, True)
            elif thru > -EPS:
                x = sz - o.ahead
                o.ahead = max(0.0, o.ahead - sz)
                if x > 0:
                    self._fill(o, x, o.px, True)

    def on_trade(self, tok: str, px: float, sz: float, side: int, ts: float) -> None:
        iid = self.tok.get(tok)
        if iid is None:
            return
        self._print(iid, side, px, sz)
        self._print(self.twin(iid), -side, round(1 - px, 6), sz)
        if self.desk is not None:
            self.desk.on_trade(iid, px, sz, side)

    def on_book(self, tok: str, b: Book) -> None:
        iid = self.tok.get(tok)
        if iid is None:
            return
        self.books[iid] = b
        for oid in list(self.on.get(iid, ())):
            o = self.o.get(oid)
            if o is None:
                continue
            opp = min(b.asks, default=0.0) if o.side > 0 else max(b.bids, default=0.0)
            if opp > 0:
                thru = (o.px - opp) * o.side
                if thru > EPS:
                    self._fill(o, o.left, o.px, True)
                    continue
                if thru > -EPS:                           # il book vero ci tocca: quel livello avrebbe scambiato con noi
                    self._fill(o, (b.asks if o.side > 0 else b.bids).get(opp, 0.0), o.px, True)
                    if o.oid not in self.o:
                        continue
            vis = (b.bids if o.side > 0 else b.asks).get(o.px, 0.0)
            o.ahead = min(o.ahead, vis)                   # chi era davanti e se n'è andato
        self.mark(iid)

    def mark(self, iid: str) -> None:
        """Passa al desk il prezzo a cui si potrebbe uscire. Lato vuoto = il token lì non vale nulla (o vale 1)."""
        b = self.books.get(iid)
        if b is None or not (b.bids or b.asks) or self.desk is None:
            return
        bid, bs, ask, az = b.top()
        self.desk.on_quote(iid, bid if bid == bid else 0.0005, ask if ask == ask else 0.9995, bs, az, b.ts or self.clock())

    # ------------------------------------------------------------------ tempo
    def step(self, now: float) -> None:
        for o in list(self.o.values()):
            if o.oid not in self.o:
                continue
            if not o.live and now >= o.live_at:
                self._arrive(o, now)
            if o.oid in self.o and o.cancel_at and now >= o.cancel_at:
                self._gone(o)
                self.desk.on_cancel(o.oid)
        if self.eaten:
            self.eaten = {k: x for k, x in self.eaten.items() if now - x[1] < 30}

    def _arrive(self, o: PaperOrder, now: float) -> None:
        o.live = True
        b = self.books.get(o.iid)
        if b is None:
            self._gone(o)
            self.desk.on_cancel(o.oid)
            return
        if o.kind == "maker":
            opp = min(b.asks, default=0.0) if o.side > 0 else max(b.bids, default=0.0)
            if opp > 0 and (o.px - opp) * o.side > -EPS:
                self._gone(o)
                self.desk.on_reject(o.oid, "post-only: incrocerebbe il book")
                return
            o.ahead = (b.bids if o.side > 0 else b.asks).get(o.px, 0.0)
            self.on[o.iid].add(o.oid)
            return
        lv = sorted(b.asks.items()) if o.side > 0 else sorted(b.bids.items(), reverse=True)
        for px, sz in lv:
            if (o.px - px) * o.side < -EPS or o.left <= EPS:
                break
            k = (o.iid, px)
            used = self.eaten.get(k, (0.0, 0.0))[0]
            q = min(o.left, max(0.0, sz - used))
            if q > EPS:
                self.eaten[k] = (used + q, now)
                self._fill(o, q, px, False)
        if o.oid in self.o:                               # IOC: il resto si cancella
            self._gone(o)
            self.desk.on_cancel(o.oid)

    # ------------------------------------------------------------------ coppie, premi, regolamento
    def merge(self, minimum: float = 5.0) -> None:
        """Una quota SÌ più una NO valgono sempre 1 dollaro: si fondono e il capitale torna libero."""
        for slug, l in list(self.ls.items()):
            q = min(self.hold.get(l.yes, 0.0), self.hold.get(l.no, 0.0))
            if q < minimum:
                continue
            for name in self.desk.alphas:
                a, b = (self.desk.lg.pos.get((name, i)) for i in (l.yes, l.no))
                k = min(a.qty, b.qty) if a and b else 0.0
                if k < minimum:
                    continue
                m = self.desk.lg.marks[l.yes].mid or 0.5
                for i in (l.yes, l.no):
                    self.hold[i] -= k
                    if self.hold[i] < EPS:
                        del self.hold[i]
                self.cash += k
                self.desk.convert(name, [(l.yes, -1, k, m), (l.no, -1, k, 1 - m)], f"fusione di {k:g} coppie SÌ+NO in ${k:g}")

    def sample(self) -> float:
        """Un campione al minuto, come fa Polymarket. Ritorna i dollari maturati nel minuto."""
        tot = 0.0
        self.samples += 1
        self.share.clear()
        for slug, l in self.ls.items():
            if l.rate <= 0:
                continue
            q = [0.0, 0.0]
            b = self.books.get(l.yes)
            mid = cutoff_mid(b, l.mn) if b else 0.0
            if mid <= 0:
                continue
            for k, iid in enumerate((l.yes, l.no)):
                for oid in self.on.get(iid, ()):
                    o = self.o[oid]
                    if o.left + EPS < l.mn:
                        continue
                    y = o.px if k == 0 else 1 - o.px      # prezzo in termini di SÌ
                    buy_yes = (o.side > 0) == (k == 0)
                    q[0 if buy_yes else 1] += points(l.v, (mid - y) if buy_yes else (y - mid)) * o.left
            mine = qmin(q[0], q[1], mid)
            if mine > 0:
                s = mine / (mine + crowd(b, l.v, l.mn, mid))
                self.share[slug] = s
                x = l.rate / 1440 * s
                self.accrued[slug] = self.accrued.get(slug, 0.0) + x
                tot += x
        return tot

    def payout(self, strat: str) -> float:
        """Mezzanotte UTC. Sotto 1 dollaro Polymarket non paga: qui la regola si applica mercato per mercato, il caso peggiore."""
        ok = {s: x for s, x in self.accrued.items() if x >= 1.0}
        self.dropped += sum(self.accrued.values()) - sum(ok.values())
        self.accrued = {}
        tot = sum(ok.values())
        if tot > 0:
            self.cash += tot
            self.paid += tot
            self.desk.income(strat, tot, f"premi di liquidità del giorno su {len(ok)} mercati")
        return tot

    def settle(self, slug: str, yes_value: float) -> None:
        l = self.ls[slug]
        for iid, v in ((l.yes, yes_value), (l.no, 1 - yes_value)):
            for oid in list(self.on.get(iid, ())):
                o = self.o.get(oid)
                if o:
                    self._gone(o)
                    self.desk.on_cancel(oid)
            q = self.hold.pop(iid, 0.0)
            self.cash += q * v
            if any(i == iid for _, i in self.desk.lg.pos):
                self.desk.settle(iid, v, f"mercato risolto: il token vale {v:g}")

    def equity(self) -> float:
        lg = self.desk.lg
        return self.cash + sum(q * lg.exit_px(i, q) for i, q in self.hold.items())

    # ------------------------------------------------------------------ persistenza
    def dump(self) -> dict:
        return {"cash": self.cash, "hold": self.hold, "accrued": self.accrued, "paid": self.paid, "dropped": self.dropped}

    def load(self, d: dict) -> None:
        self.cash, self.hold, self.accrued = d["cash"], dict(d["hold"]), dict(d["accrued"])
        self.paid, self.dropped = d["paid"], d["dropped"]
