"""Market making cross-dex: si quota dove lo spread è largo, leggendo il prezzo equo dove è stretto.

Lo stesso titolo è quotato su due dex HIP-3. Su `io` lo spread è di 3-13 bps, su `xyz` di mezzo punto base. Si mettono
quote passive su `io` attorno al prezzo di `xyz` (corretto per la differenza media fra i due), e quando l'inventario
supera una soglia lo si copre su `xyz` da taker, dove costa circa 1,2 bps.
"""
from __future__ import annotations

import math

from ..core.desk import Alpha
from ..core.types import Fill


class Pair:
    __slots__ = ("m", "h", "basis", "n", "t", "oid", "px", "at", "fills", "hedges", "off", "edge", "mids")

    def __init__(self, m: str, h: str) -> None:
        self.m, self.h = m, h
        self.basis, self.n, self.t = 0.0, 0, 0.0
        self.oid = {1: None, -1: None}          # lato -> ordine attivo
        self.px = {1: 0.0, -1: 0.0}
        self.at = {1: 0.0, -1: 0.0}             # ultima azione per lato
        self.fills = self.hedges = 0
        self.off = 0.0
        self.edge = 0.0                         # distanza minima di adesso, in bps
        self.mids: list[tuple[float, float]] = []       # il dex liquido, una volta al minuto


class CrossMM(Alpha):
    name = "xmm"
    observe = "hourly"
    gross = 0.8
    evidence = ("non dimostrato: con la distanza che cresce nei minuti agitati è circa in pari su due nastri di poche ore; ferma a 6 bps perdeva su entrambi. "
                "A 3 bps ha perso in paper (-3,1 bps a 60s, t -4,6): ci colpiva chi è più veloce")

    def __init__(self, pairs: list[tuple[str, str]], *, edge: float = 2.0, size: float = 1500.0, max_inv: float = 3.0, hedge: float = 1.0,
                 skew: float = 1.0, life: float = 2.0, tol: float = 0.7, half: float = 300.0, reach: float = 3.0, storm: float = 0.0) -> None:
        """edge: distanza minima dal prezzo equo (bps). size: dollari per quota. max_inv e hedge: in multipli di size.
        skew: quanto l'inventario sposta le quote, in multipli di edge. tol: di quanto deve muoversi la quota ideale per rifarla.
        storm: quando il prezzo corre ci si allontana, ad almeno `storm` volte il movimento medio al minuto degli ultimi dieci."""
        self.p = [Pair(m, h) for m, h in pairs]
        self.by = {}
        for p in self.p:
            self.by[p.m] = self.by[p.h] = p
        self.instruments = tuple(self.by)
        self.edge, self.size, self.max_inv, self.hedge, self.skew = edge, size, max_inv, hedge, skew
        self.life, self.tol, self.half, self.reach, self.storm = life, tol, half, reach, storm
        for p in self.p:
            p.edge = edge
        self.req = 0
        self.params = f"{edge:g}/{hedge:g}/{life:g}/{tol:g}" + (f"/{storm:g}" if storm else "")

    # ------------------------------------------------------------------ prezzo equo
    def fair(self, p: Pair) -> float:
        h = self.d.lg.marks[p.h]
        return h.mid * math.exp(p.basis) if p.n >= 60 and h.mid > 0 else 0.0

    def _basis(self, p: Pair, now: float) -> bool:
        a, b = self.d.lg.marks[p.m], self.d.lg.marks[p.h]
        if a.mid <= 0 or b.mid <= 0 or now - b.ts > 15 or now - a.ts > 30:
            return False
        x = math.log(a.mid / b.mid)
        if p.n and abs(x - p.basis) > 0.01:      # salto: split, cambio di contratto o book vuoto. Si riparte da capo
            p.off = now + 600
            p.n, p.basis = 0, x
        dt = min(5.0, now - p.t) if p.t else 1.0
        p.t = now
        # media semplice nel primo periodo, esponenziale a regime
        k = max(1.0 / (p.n + 1), 1 - 0.5 ** (dt / self.half))
        p.basis += k * (x - p.basis)
        p.n += 1
        return now > p.off

    def _distance(self, p: Pair, now: float) -> None:
        """Nei minuti agitati chi è più veloce ci colpisce prima che si riesca a ritirare la quota: lì si sta più lontani."""
        h = p.mids
        if not h or now - h[-1][0] >= 60:
            h.append((now, self.d.lg.marks[p.h].mid))
            del h[:-11]
            if len(h) > 3:
                v = sum(abs(b[1] / a[1] - 1) for a, b in zip(h, h[1:])) / (len(h) - 1) * 1e4
                p.edge = max(self.edge, self.storm * v)

    # ------------------------------------------------------------------ quote
    def on_quote(self, iid, m, now) -> None:
        p = self.by[iid]
        if iid != p.h or p.n < 60:
            return
        f = self.fair(p)
        for s in (1, -1):                        # il prezzo equo si è mosso contro: si ritira subito la quota
            if p.oid[s] and s * (p.px[s] / f - 1) * 1e4 > -0.35 * p.edge:
                self.d.cancel(p.oid[s])

    def on_second(self, now: float) -> None:
        live = [p for p in self.p if self._basis(p, now)]
        cap = self.budget() / max(1, 2 * len(self.p))     # due gambe per coppia
        size = min(self.size, cap / self.max_inv) if cap > 0 else 0.0
        for p in self.p:
            if p not in live or size < 20:
                for s in (1, -1):
                    if p.oid[s]:
                        self.d.cancel(p.oid[s])
                if size < 20:                                 # in panchina: l'inventario non resta lì
                    for i in (p.m, p.h):
                        if self.pos(i):
                            self.d.target(self, i, 0.0, "strategia in panchina: chiudo l'inventario")
                continue
            self._hedge(p, size, now)
            self._distance(p, now)
            self._quote(p, size, now)

    def _hedge(self, p: Pair, size: float, now: float) -> None:
        a, b = self.d.lg.marks[p.m], self.d.lg.marks[p.h]
        net = self.pos(p.m) * a.mid + self.pos(p.h) * b.mid
        flat = abs(self.pos(p.m) * a.mid) < 10 and self.pos(p.h)
        if abs(net) > self.hedge * size or flat and abs(net) > 10:
            q = self.pos(p.h) - net / b.mid
            self.d.target(self, p.h, 0.0 if flat else q, f"copro l'inventario netto di {net:+,.0f} USD sul dex liquido")

    def _quote(self, p: Pair, size: float, now: float) -> None:
        f, mk = self.fair(p), self.d.lg.marks[p.m]
        if f <= 0 or mk.bid <= 0 or mk.ask <= mk.bid:
            return
        inv = self.pos(p.m) * mk.mid / (size * self.max_inv)
        for s in (1, -1):
            lim = f * (1 - s * (p.edge + self.skew * p.edge * max(0.0, s * inv)) / 1e4)     # il lato che accumula arretra
            best = mk.bid if s > 0 else mk.ask
            other = mk.ask if s > 0 else mk.bid
            room = s * (lim / best - 1) * 1e4                     # >0: si può migliorare il miglior prezzo e restare in utile
            full = s * inv >= 1.0 - 1e-9
            if full or room < -self.reach:
                if p.oid[s]:
                    self.d.cancel(p.oid[s])
                continue
            px = lim
            if room > 0:                                          # basta stare un passo davanti: non si regala margine
                step = best * (1 + s * 0.3 / 1e4)
                px = min(lim, step) if s > 0 else max(lim, step)
            if s * (px / other - 1) >= 0:
                px = best
            n, held = size / px, -s * self.pos(p.m)
            if held > 0 and abs(held - n) * px < self.d.risk.D.min_order_usd:      # chiude: tutta, senza un resto troppo piccolo da chiudere dopo
                n = held
            _, tgt = self.d.b.quantize(p.m, s, n, px, "maker")
            o = p.oid[s]
            if o:
                gap = abs(p.px[s] / tgt - 1) * 1e4
                bad = s * (p.px[s] / lim - 1) * 1e4 > 0.5 * p.edge
                if bad or gap > self.tol and now - p.at[s] > self.life:
                    self.d.cancel(o)                              # si rimette al giro dopo, a cancellazione confermata
                continue
            if now - p.at[s] < 0.9:
                continue
            p.at[s] = now
            oid = self.d.send(self, p.m, s, n, f"quota a {abs(px / f - 1) * 1e4:.1f} bps dal prezzo equo {f:.6g}, inventario {inv:+.0%}",
                              px=px, kind="maker", stop=0.01)
            if oid:
                p.oid[s], p.px[s] = oid, tgt
                self.req += 1

    # ------------------------------------------------------------------ esecuzioni
    def on_order_done(self, oid: str) -> None:
        for p in self.p:
            for s in (1, -1):
                if p.oid[s] == oid:
                    p.oid[s] = None

    def on_fill(self, f: Fill, episode) -> None:
        p = self.by.get(f.instrument)
        if p:
            if f.instrument == p.m:
                p.fills += 1
            else:
                p.hedges += 1
