"""Base comune ai broker con un conto di prova. L'esecuzione è loro; limiti, conti e kill-switch restano del desk.

Regole che valgono per tutti:
- ogni ordine porta un nome nostro, `desk-<avvio>-<numero>-<strategia>`: si riconosce anche dopo un riavvio;
- la contabilità si porta al totale eseguito che il broker comunica: lo stesso messaggio due volte non cambia nulla;
- le posizioni che il conto aveva già non sono nostre e non si toccano.
"""
from __future__ import annotations

import asyncio
import random
import re
import time

import aiohttp

from ..core.desk import Desk
from ..core.types import Fill
from ..data.net import Net

CID = re.compile(r"^desk-[0-9a-f]+-(\w+)-(\w+)$")
KEEP = 5 * 86400                                          # quanto si ricordano gli ordini conclusi


class Refused(Exception):
    """Il conto non si può usare: chiave non di prova, conto bloccato."""


class Venue:
    name = cls = suffix = ""
    KEYS: tuple[str, ...] = ()
    MAX = 30                                              # strumenti ascoltabili insieme

    def __init__(self, net: Net, k: dict[str, str]) -> None:
        self.net, self.k = net, k
        self.desk: Desk = None                            # assegnato dal nodo
        self.boot = format(int(time.time()), "x")
        self.sent: dict[str, dict] = {}                   # nome dell'ordine -> {q, v, ts, end}: quantità e controvalore già in contabilità, concluso o no
        self.cid: dict[str, str] = {}                     # numero del desk -> nome dell'ordine
        self.ref: dict[str, str] = {}                     # nome dell'ordine -> codice del broker
        self.base: dict[str, float] = {}                  # posizioni trovate al primo avvio
        self.link = False                                 # il flusso dei prezzi è collegato
        self.open = False                                 # il mercato accetta ordini adesso
        self.tasks: set[asyncio.Task] = set()
        self.quote_ts: dict[str, float] = {}

    # ------------------------------------------------------------------ da scrivere per ogni broker
    async def login(self) -> str:
        """Verifica che il conto sia di prova e utilizzabile. Ritorna una riga di descrizione."""
        raise NotImplementedError

    async def run(self, stop: asyncio.Event) -> None:
        """Prezzi ed eventi degli ordini, finché non si chiede di fermarsi."""
        raise NotImplementedError

    async def positions(self) -> dict[str, float]:
        raise NotImplementedError

    async def recover(self, since: float) -> None:
        """Contabilizza ciò che è successo mentre il nodo era spento."""
        raise NotImplementedError

    def universe(self) -> dict[str, str]:
        """{simbolo: classe di rischio} da ascoltare."""
        raise NotImplementedError

    def fee(self, side: int, qty: float, px: float) -> float:
        return 0.0

    # ------------------------------------------------------------------ comune
    def now(self) -> float:
        return time.time()

    def go(self, coro) -> None:
        t = asyncio.create_task(coro)
        self.tasks.add(t)
        t.add_done_callback(self._end)

    def _end(self, t: asyncio.Task) -> None:
        self.tasks.discard(t)
        if not t.cancelled() and t.exception():
            self.desk.j.log("error", f"{self.name}: {t.exception()!r}")

    async def keep(self, f, stop: asyncio.Event) -> None:
        k = 0
        while not stop.is_set():
            t0 = time.time()
            try:
                await f(stop)
            except (aiohttp.ClientError, OSError, TimeoutError, RuntimeError, ValueError, KeyError) as e:
                self.desk.j.log("reconnect", f"{self.name}: {f.__name__} interrotto: {e!r}"[:300])
            k = 0 if time.time() - t0 > 60 else k + 1
            try:
                await asyncio.wait_for(stop.wait(), min(30, 0.5 * 2 ** k) * (0.7 + 0.6 * random.random()))
            except TimeoutError:
                pass

    def label(self, oid: str) -> str:
        c = self.cid[oid] = f"desk-{self.boot}-{oid}-{self.desk.orders[oid].alpha.name}"
        self.sent[c] = {"q": 0.0, "v": 0.0, "ts": time.time(), "end": False}
        return c

    def later(self, f, *a) -> None:
        """Fuori dalla chiamata in corso: chi ha mandato l'ordine deve prima ricevere il suo numero."""
        asyncio.get_running_loop().call_soon(f, *a)

    def book(self, cid: str, iid: str, side: int, filled: float, avg: float) -> None:
        m = CID.match(cid)
        if m is None or iid not in self.desk.lg.instruments:
            return
        oid, strat = m.groups()
        e = self.sent.setdefault(cid, {"q": 0.0, "v": 0.0, "ts": time.time(), "end": False})
        dq, dv = filled - e["q"], filled * avg - e["v"]
        if dq <= 1e-9:
            return
        e.update(q=filled, v=filled * avg)
        px = dv / dq
        if self.cid.get(oid) == cid and oid in self.desk.orders:
            self.desk.on_fill(oid, dq, px, self.fee(side, dq, px), False)
        else:                                             # eseguito mentre il nodo era spento
            self.desk.lg.on_fill(Fill(strat, iid, side, dq, px, self.fee(side, dq, px), time.time()))
            self.desk.risk.invalidate()
            self.desk.j.log("fill", "eseguito mentre il nodo era spento, recuperato dal broker", strategy=strat, instrument=iid, side=side, qty=dq, px=round(px, 6), oid=cid)

    def done(self, cid: str, *, rejected: bool = False, why: str = "") -> None:
        m = CID.match(cid)
        oid = m and m[1]
        if cid in self.sent:
            self.sent[cid]["end"] = True
        if oid and self.cid.get(oid) == cid and oid in self.desk.orders:
            self.desk.on_reject(oid, why or "rifiutato dal broker") if rejected else self.desk.on_cancel(oid)

    def quote(self, iid: str, bid: float, ask: float, ts: float) -> None:
        if 0 < bid <= ask and iid in self.desk.lg.instruments:
            self.quote_ts[iid] = time.time()
            self.desk.on_quote(iid, bid, ask, 1.0, 1.0, ts)

    def refresh(self) -> None:
        """Un prezzo fermo su un collegamento vivo è comunque quello attuale."""
        now = time.time()
        for i in self.quote_ts:
            m = self.desk.lg.marks[i]
            self.desk.lg.on_mark(i, m.bid, m.ask, now)

    async def audit(self) -> dict[str, tuple[float, float]]:
        """{strumento: (nel conto, nei nostri libri)} dove non coincidono."""
        p, mine = await self.positions(), self.desk.lg.net
        return {i: (p.get(i, 0.0) - self.base.get(i, 0.0), mine.get(i, 0.0)) for i in {*p, *mine}
                if i in self.desk.lg.instruments and abs(p.get(i, 0.0) - self.base.get(i, 0.0) - mine.get(i, 0.0)) > 1e-6}

    def dump(self) -> dict:
        old = time.time() - KEEP
        self.sent = {k: v for k, v in self.sent.items() if v["ts"] > old or not v["end"]}
        self.cid = {o: c for o, c in self.cid.items() if o in self.desk.orders}
        return {"sent": self.sent, "base": self.base}

    def load(self, d: dict) -> None:
        self.sent, self.base = d["sent"], d["base"]
