"""Nodo per un broker con conto di prova: stesso desk, stessi limiti scritti nel codice, stesso kill-switch degli altri nodi.

    python -m desk.brokers.node alpaca [--minutes 0] [--capital 25000]
    python -m desk.brokers.node oanda

Il supervisore lo avvia da solo appena nel file .env compaiono le chiavi del conto di prova.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import signal
import sys
import time

import aiohttp
import orjson

from ..core import gate
from ..core.desk import Alpha, Desk
from ..core.env import dotenv
from ..core.journal import Journal, recent
from ..core.killswitch import KillSwitch
from ..core.types import Instrument
from ..data.net import Net
from ..poly.node import OPT, STATE, VAR, atomic, where
from ..strategies.carry import Shares
from .alpaca import Alpaca
from .oanda import Oanda
from .venue import Refused, Venue

VENUES: dict[str, type[Venue]] = {v.name: v for v in (Alpaca, Oanda)}


def alphas(venue: str) -> list[tuple[Alpha, str]]:
    """Solo strategie che hanno superato le prove. Sul forex nessuna ci è riuscita: il nodo OANDA ascolta e non apre posizioni."""
    return [(Shares(), "PROBATION")] if venue == "alpaca" else []


class Node:
    AUDIT = 30.0                                                  # secondi fra due controlli dei libri

    def __init__(self, v: Venue, capital: float, strategies: list[tuple[Alpha, str]] | None = None) -> None:
        self.v, self.f = v, STATE / f"desk-{v.name}.json"
        self.d = v.desk = Desk(capital, v, Journal(VAR / "journal", v.name), KillSwitch(VAR), prefix=v.name[0].upper())
        self.who, self.errors, self.bad, self.capital = "", 0, 0, capital
        self.stop = asyncio.Event()
        for a, stage in alphas(v.name) if strategies is None else strategies:
            self.d.add_alpha(a, stage)

    async def boot(self) -> None:
        self.who = await self.v.login()
        d, v = self.d, self.v
        s = orjson.loads(self.f.read_bytes()) if self.f.exists() else None
        u = {k + v.suffix: c for k, c in v.universe().items()}
        # ciò che è già aperto viene prima di tutto: senza prezzi non si può chiudere, nemmeno se il titolo è uscito dalla lista
        held = [i for _, i, p in s["desk"]["ledger"]["pos"] if p["qty"]] if s else []
        for i in dict.fromkeys([*held, *u]):
            d.add_instrument(Instrument(i, u.get(i, "equity"), 0.0, 0.0))
        if s:
            d.load(s["desk"])
            v.load(s["venue"])
            await v.recover(s["ts"])
            d.j.log("resume", "stato precedente ricaricato", equity=round(d.lg.equity(), 2), positions=len(d.lg.pos))
        else:
            v.base = await v.positions()
            if v.base:
                d.j.log("boot", f"il conto ha già {len(v.base)} posizioni non nostre: non le tocco", positions=v.base)
        d.j.log("boot", f"nodo in avvio: {self.who}", capital=self.capital)
        print(self.who, flush=True)

    def save(self) -> None:
        atomic(self.f, orjson.dumps({"ts": time.time(), "desk": self.d.dump(), "venue": self.v.dump()}, option=OPT))

    def status(self) -> None:
        s = self.d.status()
        s.update(name=self.v.name, pid=os.getpid(), errors=self.errors, mode="paper", journal=recent(self.d.j.ring),
                 venue={"account": self.who, "open": self.v.open, "link": self.v.link, "instruments": len(self.d.lg.instruments), "quoted": len(self.v.quote_ts),
                        "px": {i: [self.d.lg.marks[i].mid, t] for i, t in self.v.quote_ts.items()}})
        atomic(STATE / f"status-{self.v.name}.json", orjson.dumps(s, default=str, option=OPT))

    async def audit(self) -> None:
        """I nostri libri contro quelli del broker. Con ordini in volo non vuol dire nulla: si guarda quando è tutto fermo."""
        while not self.stop.is_set():
            await asyncio.sleep(self.AUDIT)
            if self.d.orders:
                continue
            n = self.d.counts["fills"]
            try:
                diff = await self.v.audit()
            except (aiohttp.ClientError, OSError, TimeoutError, RuntimeError):
                continue
            if self.d.orders or self.d.counts["fills"] != n:
                continue
            self.bad = self.bad + 1 if diff else 0
            if self.bad >= 3:
                self.d.risk.trip("LEDGER_MISMATCH", f"{self.v.name}: posizioni diverse da quelle del conto: " + ", ".join(f"{i} conto {a:g} libri {b:g}" for i, (a, b) in list(diff.items())[:5]))

    async def run(self, minutes: float = 0) -> None:
        d, v = self.d, self.v
        await self.boot()
        d.start()
        t0 = time.time()
        a = b = c = 0.0
        jobs = [asyncio.create_task(v.run(self.stop)), asyncio.create_task(self.audit())]
        try:
            while not self.stop.is_set() and not (minutes and time.time() - t0 > minutes * 60):
                now = time.time()
                try:
                    if v.link or not v.open:                      # a mercato chiuso il silenzio è normale
                        d.risk.on_feed(now)
                    if v.link and v.open and now - c >= 5:
                        c = now
                        v.refresh()
                    d.tick(now)
                    if now - a >= 2:
                        a = now
                        self.status()
                    if now - b >= 30:
                        b = now
                        self.save()
                except Exception as e:
                    self.errors += 1
                    d.j.log("error", "ciclo principale: " + where(e))
                    if self.errors > 50:
                        d.risk.trip("NODE_ERRORS", f"oltre 50 errori nel ciclo principale di {v.name}")
                for t in jobs:
                    if t.done() and not self.stop.is_set():
                        d.risk.trip("NODE_TASK_DEAD", f"un ciclo interno del nodo {v.name} è morto: " + where(t.exception()))
                        raise SystemExit(1)
                await asyncio.sleep(0.2)
        finally:
            for oid in list(d.orders):                            # nessun ordine resta in giro senza di noi
                d.cancel(oid, "nodo in chiusura")
            await asyncio.sleep(1)
            self.stop.set()
            for t in jobs:
                t.cancel()
            await asyncio.wait([*jobs, *v.tasks], timeout=5)
            self.save()
            self.status()
            d.j.log("shutdown", f"nodo {v.name} fermato", secs=round(time.time() - t0), equity=round(d.lg.equity(), 2))
            d.j.close()


async def go(name: str, minutes: float, capital: float) -> int:
    V = VENUES[name]
    k = dotenv(only=V.KEYS)
    if miss := [x for x in V.KEYS if x not in k]:
        print(f"mancano {', '.join(miss)} nel file .env: servono le chiavi del conto di prova")
        return 2
    async with Net(4, timeout=15) as net:
        n = Node(V(net, k), capital)
        for sg in (signal.SIGTERM, signal.SIGINT):
            asyncio.get_running_loop().add_signal_handler(sg, n.stop.set)
        try:
            await n.run(minutes)
        except Refused as e:
            n.d.j.log("error", str(e))
            print(e, flush=True)
            return 3
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("venue", choices=list(VENUES))
    ap.add_argument("--minutes", type=float, default=0)
    ap.add_argument("--capital", type=float, default=25_000)
    a = ap.parse_args()
    if gate.mode() == "live":
        raise SystemExit("DESK_MODE=live rifiutato: questo nodo sa operare solo su conti di prova")
    gate.scrub_live_secrets()
    STATE.mkdir(parents=True, exist_ok=True)
    return asyncio.run(go(a.venue, a.minutes, a.capital))


if __name__ == "__main__":
    sys.exit(main())
