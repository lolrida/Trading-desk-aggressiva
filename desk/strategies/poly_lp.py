"""Quota i mercati Polymarket che pagano premi di liquidità, solo dove il premio supera la perdita attesa.

Il guadagno non viene dallo spread ma dal premio che Polymarket paga a chi tiene ordini vicino al mid. Il rischio è
essere eseguiti quando arriva una notizia: per questo la quantità è la minima che dà punti, l'inventario per mercato
è limitato, le quote spariscono quando il prezzo salta e tornano solo dopo un'ora di calma.
"""
from __future__ import annotations

import json
from collections import Counter, deque
from pathlib import Path
from statistics import median

from ..core.desk import Alpha
from ..data.poly import Market
from ..poly.paper import Listing, PolyPaper, cutoff_mid
from ..research.poly_lp_rules import LEFT, PER_THEME, RANGE, theme

ROOT = Path(__file__).resolve().parents[2]
SIGNAL = ROOT / "var/signals/poly_lp.json"
PAUSE = 600.0                  # secondi senza quote dopo un salto
MAX_INV = 2.0                  # inventario massimo, in multipli della quantità quotata


def invalid(s: dict) -> str:
    """Perché questa riga del segnale non si può usare, o stringa vuota. Un segnale rotto si scarta, non ferma il desk."""
    try:
        for k in ("slug", "cond", "up", "dn", "event"):
            if not isinstance(s[k], str) or not s[k]:
                return f"{k} non è un testo valido"
        if s["up"] == s["dn"]:
            return "i due token coincidono"
        for k, lo, hi in (("rate", 0, 1e6), ("v", 0.001, 0.5), ("min", 0, 1e6), ("q", 0, 1e6), ("d", 0, 0.5), ("cap", 1e-9, 1e7), ("net", 0, 1e6), ("reward", 0, 1e6),
                          ("loss", -1e6, 0), ("tick", 1e-4, 0.1), ("min_order", 0, 1e6), ("fee", 0, 0.2), ("end", 1e9, 1e11)):
            if isinstance(s[k], bool) or not lo <= float(s[k]) <= hi:
                return f"{k} fuori intervallo: {s[k]!r}"
    except (KeyError, TypeError, ValueError) as e:
        return f"campo mancante o non numerico: {e!r}"
    return ""


class PolyLP(Alpha):
    name = "poly_lp"
    observe = "custom"
    gross = 0.30
    max_mult = 1.0
    max_dd = 0.04
    evidence = "639 mercati risolti: con le regole di calma la perdita è circa 0,4 $/g per 20 azioni invece di 1,5; si quota solo dove il premio stimato la supera di 1,5 volte dopo un taglio del 40%"

    def __init__(self, paper: PolyPaper, path: Path = SIGNAL) -> None:
        self.x, self.path = paper, path
        self.tg: dict[str, dict] = {}                 # slug -> parametri di quota
        self.hist: dict[str, deque] = {}               # un campione ogni 5 secondi, per i salti
        self.slow: dict[str, deque] = {}               # una mediana al minuto, per l'escursione nell'ultima ora
        self.nervous: set[str] = set()
        self.pause: dict[str, float] = {}
        self.connected = lambda: True                 # il nodo la sostituisce con lo stato vero del websocket
        self._mt = 0.0
        self.sig: list[dict] = []
        self.sig_ts = 0.0
        self._h = 0
        self._p0: float | None = None
        self._cap: list[float] = []

    # ------------------------------------------------------------------ scelta dei mercati
    def read(self) -> None:
        try:
            mt = self.path.stat().st_mtime
            if mt != self._mt:
                d = json.loads(self.path.read_text())
                bad = [(x.get("slug"), why) for x in d["markets"] if (why := invalid(x))]
                if bad:
                    self.d.j.log("error", f"{len(bad)} righe del segnale scartate, la prima: {bad[0][0]}: {bad[0][1]}", strategy=self.name)
                self._mt, self.sig, self.sig_ts = mt, [x for x in d["markets"] if not invalid(x)], d["ts"]
        except (OSError, ValueError):
            pass

    def choose(self, now: float) -> tuple[list[Listing], list[str]]:
        """(mercati da aggiungere, slug da togliere). Il budget decide quanti mercati, non quanto grandi le quote."""
        self.read()
        if not self.sig or now - self.sig_ts > 4 * 3600:
            return [], list(self.tg)                  # segnale assente o vecchio: si ritira tutto
        B, want, used, ev = self.budget(), {}, 0.0, Counter()
        cur = set(self.tg)
        # chi è già in campo ha la precedenza: cambiare mercato costa la posizione in coda
        for s in sorted(self.sig, key=lambda s: -(s["net"] / s["cap"]) * (1.5 if s["slug"] in cur else 1.0)):
            if used + s["cap"] > B or s["end"] - now < LEFT * 86400 or ev[theme(s["event"])] >= PER_THEME:
                continue
            want[s["slug"]] = s
            used += s["cap"]
            ev[theme(s["event"])] += 1
        new = []
        for k, s in want.items():
            if k not in self.tg and k not in self.x.ls:
                m = Market(k, s["cond"], s["up"], s["dn"], 0.0, s["end"], s["fee"], s["tick"], s["min_order"], neg_risk=s["neg"])
                new.append(Listing(m, s["rate"], s["v"], s["min"], s["event"]))
            elif k in self.x.ls:
                l = self.x.ls[k]
                l.rate, l.v, l.mn = s["rate"], s["v"], s["min"]
            if k not in self.tg:
                self.d.j.log("market_in", f"premio ${s['rate']:g}/g, quota attesa ${s['reward']:.2f}/g, perdita attesa ${s['loss']:.2f}/g", strategy=self.name, instrument=k)
            self.tg[k] = s
        out = [k for k in cur if k not in want]
        for k in out:
            self.tg.pop(k)
            self.d.j.log("market_out", "non rende più abbastanza rispetto al rischio, o il budget va altrove", strategy=self.name, instrument=k)
        return new, out

    # ------------------------------------------------------------------ quote
    def pull(self, slug: str, why: str) -> None:
        l = self.x.ls.get(slug)
        if l:
            for o in self.working(self):
                if o.iid in (l.yes, l.no):
                    self.d.cancel(o.oid, why)

    def working(self, a, iid=None):
        return self.d.working(a, iid)

    def on_second(self, now: float) -> None:
        w: dict[str, list] = {}
        for o in self.d.orders.values():
            if o.alpha is self:
                w.setdefault(o.iid, []).append(o)
        if not self.connected():
            for v in w.values():
                for o in v:
                    self.d.cancel(o.oid, "collegamento muto: ritiro le quote")
            return
        for slug, l in list(self.x.ls.items()):
            self._market(slug, l, now, w)
        self._hourly(now)

    def _market(self, slug: str, l: Listing, now: float, w: dict) -> None:
        s = self.tg.get(slug)
        b = self.x.books.get(l.yes)
        mine = w.get(l.yes, []) + w.get(l.no, [])
        mid = cutoff_mid(b, l.mn) if b else 0.0
        inv = self.pos(l.yes) - self.pos(l.no)
        t = l.m.tick
        if mid <= 0 or not 0.05 < mid < 0.95:
            for o in mine:
                self.d.cancel(o.oid, "mid assente o troppo vicino a 0 o 1")
            return
        h = self.hist.setdefault(slug, deque(maxlen=40))
        if not h or now - h[-1][0] >= 5:
            h.append((now, mid))
        ref = next((m for ts, m in h if now - ts <= 90), mid)
        if abs(mid - ref) >= max(0.02, 3 * t) and now >= self.pause.get(slug, 0):
            self.pause[slug] = now + PAUSE
            h.clear()
            self.d.j.log("jump", f"il mid è saltato da {ref:.3f} a {mid:.3f}: quote ritirate per {PAUSE / 60:.0f} minuti", strategy=self.name, instrument=slug)
        if now < self.pause.get(slug, 0):
            for o in mine:
                self.d.cancel(o.oid, "pausa dopo un salto di prezzo")
            return
        c = self.slow.setdefault(slug, deque(maxlen=60))
        if not c or now - c[-1][0] >= 60:
            c.append((now, median(m for ts, m in h if now - ts <= 60)))
        hour = [m for ts, m in c if now - ts <= 3600]
        if s and max(hour) - min(hour) > RANGE + 1e-9:       # chi è in uscita chiude comunque l'inventario
            if slug not in self.nervous:
                self.nervous.add(slug)
                self.d.j.log("nervous", f"nell'ultima ora il prezzo si è mosso di {(max(hour) - min(hour)) * 100:.1f}c: niente quote finché non si calma", strategy=self.name, instrument=slug)
            for o in mine:
                self.d.cancel(o.oid, "prezzo instabile nell'ultima ora")
            return
        self.nervous.discard(slug)
        bb, ba = max(b.bids, default=0.0), min(b.asks, default=1.0)
        half = (ba - bb) / 2
        if abs((bb + ba) / 2 - mid) > 0.03:           # ordini minuscoli dentro lo spread: il prezzo vero non si sa
            for o in mine:
                self.d.cancel(o.oid, "mid ambiguo: il book sottile e quello pieno non concordano")
            return
        if s:
            q, v = s["q"], l.v
            d = max(s["d"], half if half < 0.6 * v else 0.5 * v, t)
        else:                                         # mercato in uscita: si quota solo il lato che chiude
            q, d = max(l.m.min_size, abs(inv)), max(half, t)
            if abs(inv) < l.m.min_size:
                for o in mine:
                    self.d.cancel(o.oid, "mercato in uscita")
                return
        cap = MAX_INV * q
        tol = max(t, 0.004)
        for iid, m, side_inv in ((l.yes, mid, inv), (l.no, 1 - mid, -inv)):
            top = ba if iid == l.yes else 1 - bb      # miglior offerta contraria, di qualunque quantità
            low = self.d.lg.marks[iid].mid - self.d.risk.C["prediction"].collar      # più giù il rischio rifiuta, e in un book quasi vuoto metà spread ci arriva
            px = min(max(int((m - d) / t + 1e-6), int(low / t + 1e-6) + 1), round(top / t) - 1) * t
            on = w.get(iid, [])
            stop = side_inv >= cap - 1e-6 if s else side_inv > 0
            if stop or px < t:
                for o in on:
                    self.d.cancel(o.oid, "inventario al massimo da questo lato")
                continue
            live = [o for o in on if not o.cancelling]
            for o in live:
                off = o.px - px
                if off > t / 2 or off < -tol - 1e-9:
                    self.d.cancel(o.oid, f"il mid si è spostato a {mid:.3f}: riposiziono")
            if not on:
                why = f"quota per premi: ${l.rate:g}/g, a {d * 100:.1f}c dal mid {mid:.3f}, inventario {inv:+.0f}" if s else f"chiudo l'inventario residuo {inv:+.0f} in modo passivo"
                self.d.send(self, iid, 1, q, why, px=px, kind="maker")

    # ------------------------------------------------------------------ evidenza
    def total(self) -> float:
        """P&L di trading più premi: pagati e maturati (questi ultimi solo dove si supera il minimo di 1 dollaro)."""
        return self.d.lg.strategy_pnl(self.name) + sum(x for x in self.x.accrued.values() if x >= 1.0)

    def _hourly(self, now: float) -> None:
        cap = sum(o.qty * o.px for o in self.d.orders.values() if o.alpha is self) + sum(
            p.qty * self.d.lg.marks[i].mid for (n, i), p in self.d.lg.pos.items() if n == self.name)
        self._cap.append(cap)
        h = int(now) // 3600
        if h != self._h:
            tot, c = self.total(), sum(self._cap) / max(len(self._cap), 1)
            if self._h and self._p0 is not None and c > 50 and len(self._cap) > 1800:
                self.d.alloc.observe(self.name, 1e4 * (tot - self._p0) / c, tot - self._p0, self.d.risk.equity(now))
            self._h, self._p0, self._cap = h, tot, []
