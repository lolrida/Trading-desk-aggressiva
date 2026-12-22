"""Nodo paper di Polymarket: book e trade veri dal websocket pubblico, esecuzione in desk/poly/paper.py. Nessuna chiave.

    python -m desk.poly.node [--fresh] [--capital 25000] [--minutes 0]

È un desk separato con il proprio capitale e gli stessi limiti hard-coded; condivide il kill-switch con il resto.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import random
import signal
import time
import traceback
from dataclasses import asdict
from pathlib import Path

import orjson

from ..core import gate
from ..core.desk import Desk
from ..core.journal import Journal, recent
from ..core.killswitch import KillSwitch
from ..core.types import Instrument
from ..data.net import Net
from ..data.poly import GAMMA, HDR, Market, PolyFeed, parse_market
from ..strategies.poly_lp import PolyLP
from .paper import Listing, PolyPaper

ROOT = Path(__file__).resolve().parents[2]
VAR = ROOT / "var"
STATE = VAR / "state"
TRIES = 5            # errori di fila prima di fermare tutto
OPT = orjson.OPT_NON_STR_KEYS | orjson.OPT_SERIALIZE_NUMPY


def where(e: BaseException | None) -> str:
    """Errore con il punto del codice in cui è nato: senza, un guasto notturno non si capisce."""
    if e is None:
        return "senza errore, ma non doveva finire"
    f = traceback.extract_tb(e.__traceback__)
    return f"{e!r} in " + " < ".join(f"{Path(x.filename).name}:{x.lineno}" for x in reversed(f[-3:]))


def atomic(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


class Node:
    def __init__(self, capital: float, fresh: bool, latency: float) -> None:
        if gate.mode() == "live":
            raise SystemExit("DESK_MODE=live rifiutato: questo nodo sa operare solo in paper")
        gate.scrub_live_secrets()
        STATE.mkdir(parents=True, exist_ok=True)
        self.x = PolyPaper(capital, latency=latency)
        self.d = Desk(capital, self.x, Journal(VAR / "journal", "poly"), KillSwitch(VAR), prefix="P")
        self.x.desk = self.d
        self.lp = PolyLP(self.x)
        self.d.add_alpha(self.lp, "PROBATION")
        self.feeds: list[PolyFeed] = []
        self.where: dict[str, PolyFeed] = {}              # token -> connessione
        self.stop = asyncio.Event()
        self.tasks: list[asyncio.Task] = []
        self.errors = 0
        self.net: Net | None = None
        self.minute, self.day = 0, int(time.time()) // 86400
        self.lp.connected = self.alive
        self.f = STATE / "desk-poly.json"
        if self.f.exists() and not fresh:
            s = orjson.loads(self.f.read_bytes())
            for l in s["listings"]:
                self.register(Listing(Market(**l["m"]), l["rate"], l["v"], l["mn"], l["event"]))
            self.d.load(s["desk"])
            self.x.load(s["paper"])
            self.day = s.get("day", self.day)             # spento a mezzanotte: i premi di quel giorno si pagano adesso, da soli
            self.d.j.log("resume", "stato precedente ricaricato", equity=round(self.d.lg.equity(), 2), positions=len(self.d.lg.pos))
        self.d.j.log("boot", "nodo Polymarket paper in avvio: dati reali, ordini simulati", capital=capital, latency=latency)

    # ------------------------------------------------------------------ connessioni
    def alive(self) -> bool:
        now = time.time()
        return bool(self.feeds) and all(now - f.last < 12 for f in self.feeds if f.want)

    def register(self, l: Listing) -> None:
        self.x.add(l)
        for i in (l.yes, l.no):
            self.d.add_instrument(Instrument(i, "prediction", l.m.rate, 0.0, "", int(l.m.end * 1e9)))

    async def watch(self, ls: list[Listing]) -> None:
        """Al massimo 200 token per connessione: se una cade non trascina le altre."""
        for l in ls:
            f = next((f for f in self.feeds if len(f.want) + 2 <= 200), None)
            if f is None:
                f = PolyFeed(lambda tok, px, sz, side, ts: self.x.on_trade(tok, px, sz, side, ts), self.x.on_book)
                self.feeds.append(f)
                f.want.update((l.m.up, l.m.dn))
                from ..data.poly import Book
                f.books[l.m.up], f.books[l.m.dn] = Book(), Book()
                f.last = time.time()
                self.tasks.append(asyncio.create_task(f.run(self.stop)))
            else:
                await f.subscribe([l.m.up, l.m.dn])
            self.where[l.m.up] = self.where[l.m.dn] = f

    async def unwatch(self, l: Listing) -> None:
        f = self.where.pop(l.m.up, None)
        self.where.pop(l.m.dn, None)
        if f:
            await f.unsubscribe([l.m.up, l.m.dn])

    # ------------------------------------------------------------------ cicli
    async def loop(self, name: str, step, every: float) -> None:
        """Ripete `step`. Un errore passeggero si registra e si riprova; se ne arrivano cinque di fila il desk si ferma."""
        bad = 0
        while not self.stop.is_set():
            try:
                await step()
                bad = 0
            except Exception as e:
                bad += 1
                self.errors += 1
                self.d.j.log("error", f"{name}, errore {bad} di {TRIES}: {where(e)}")
                if bad >= TRIES:
                    raise
            await self.sleep(every)

    async def select(self) -> None:
        new, _ = self.lp.choose(time.time())
        for l in new:
            self.register(l)
        await self.watch([l for l in self.x.ls.values() if l.m.up not in self.where])
        busy = {i for _, i in self.d.lg.pos} | {o.iid for o in self.d.orders.values()} | {o.iid for o in self.x.o.values()}
        for slug, l in list(self.x.ls.items()):
            if slug not in self.lp.tg and l.yes not in busy and l.no not in busy:
                await self.unwatch(l)
                self.x.drop(slug)
                self.d.forget(l.yes)
                self.d.forget(l.no)
                self.lp.hist.pop(slug, None)
        self.x.merge()

    async def resolve(self) -> None:
        """Un mercato con posizioni si regola quando Polymarket pubblica l'esito."""
        held = {self.x.by[i].m.slug for _, i in self.d.lg.pos if i in self.x.by}
        for slug in held:
            try:
                r = await self.net.json(f"{GAMMA}/markets?slug={slug}", headers=HDR) or await self.net.json(f"{GAMMA}/markets?slug={slug}&closed=true", headers=HDR)
            except Exception:
                self.errors += 1
                continue
            m = parse_market(r[0]) if r else None
            if m and m.resolved is not None and slug in self.x.ls:
                self.x.settle(slug, m.resolved)

    async def rewards(self) -> None:
        """Un campione al minuto in un istante casuale, pagamento a mezzanotte UTC."""
        self.minute = max(self.minute, int(time.time()) // 60) + 1
        await self.sleep(self.minute * 60 + random.random() * 59 - time.time())
        day = int(time.time()) // 86400
        if day != self.day:
            self.day = day
            self.x.payout(self.lp.name)
        if self.alive() and not self.d.kill.tripped:
            self.x.sample()

    async def sleep(self, s: float) -> None:
        if s > 0:
            try:
                await asyncio.wait_for(self.stop.wait(), s)
            except TimeoutError:
                pass

    def save(self) -> None:
        held = {self.x.by[i].m.slug for i in self.x.hold if i in self.x.by}
        ls = [{"m": asdict(l.m), "rate": l.rate, "v": l.v, "mn": l.mn, "event": l.event} for s, l in self.x.ls.items() if s in held]
        atomic(self.f, orjson.dumps({"desk": self.d.dump(), "paper": self.x.dump(), "listings": ls, "day": self.day}, option=OPT))

    def status(self) -> None:
        s = self.d.status()
        acc = self.x.accrued
        s.update(name="polymarket", pid=os.getpid(), errors=self.errors, mode="paper", journal=recent(self.d.j.ring),
                 rewards={"accrued": round(sum(acc.values()), 2), "accrued_ok": round(sum(x for x in acc.values() if x >= 1), 2), "paid": round(self.x.paid, 2),
                          "dropped": round(self.x.dropped, 2), "markets": len(self.lp.tg), "scoring": len(self.x.share), "samples": self.x.samples,
                          "rate_day": round(sum(self.x.ls[k].rate * v for k, v in self.x.share.items() if k in self.x.ls), 2),
                          "expected_day": round(sum(t["reward"] for t in self.lp.tg.values()), 2), "expected_loss": round(sum(t["loss"] for t in self.lp.tg.values()), 2),
                          "top": sorted(((k, round(v, 3), round(self.x.ls[k].rate * v, 2)) for k, v in self.x.share.items() if k in self.x.ls), key=lambda z: -z[2])[:25]},
                 feeds=[{"tokens": len(f.want), "reconnects": f.reconnects, "errors": f.errors, "why": f.why} for f in self.feeds])
        atomic(STATE / "status-poly.json", orjson.dumps(s, default=str, option=OPT))

    async def run(self, minutes: float) -> None:
        loop = asyncio.get_running_loop()
        for sg in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sg, self.stop.set)
        self.d.start()
        t0 = time.time()
        a = b = c = h = 0.0
        async with Net(6) as self.net:
            # prima di tutto i prezzi di ciò che è già aperto: senza book non si può chiudere, nemmeno col kill-switch
            await self.watch(list(self.x.ls.values()))
            self.tasks += [asyncio.create_task(self.loop(*x)) for x in (("scelta dei mercati", self.select, 20), ("esiti", self.resolve, 60), ("premi", self.rewards, 0))]
            try:
                while not self.stop.is_set() and not (minutes and time.time() - t0 > minutes * 60):
                    now = time.time()
                    try:
                        self.x.step(now)
                        self.d.tick(now)
                        if now - h >= 5 and self.alive():         # un book fermo su un collegamento vivo è comunque attuale
                            h = now
                            for i in list(self.x.by):
                                self.x.mark(i)
                        if now - a >= 2:
                            a = now
                            self.status()
                        if now - b >= 30:
                            b = now
                            self.save()
                        if now - c >= 10:
                            c = now
                            self.d.reconcile(self.x.equity())
                    except Exception as e:                        # un errore non deve lasciare le quote incustodite
                        self.errors += 1
                        self.d.j.log("error", "ciclo principale: " + where(e))
                        if self.errors > 50:
                            self.d.risk.trip("NODE_ERRORS", "oltre 50 errori nel ciclo principale")
                    for t in list(self.tasks):
                        if t.done() and not self.stop.is_set():
                            self.tasks.remove(t)
                            self.errors += 1
                            self.d.j.log("error", "attività annullata" if t.cancelled() else "attività terminata: " + where(t.exception()))
                            self.d.risk.trip("NODE_TASK_DEAD", "un ciclo interno del nodo Polymarket è morto")
                    await asyncio.sleep(0.2)
            finally:
                self.stop.set()
                await asyncio.wait(self.tasks, timeout=5)
        self.save()
        self.status()
        self.d.j.log("shutdown", "nodo Polymarket fermato", secs=round(time.time() - t0), equity=round(self.d.lg.equity(), 2))
        self.d.j.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=0)
    ap.add_argument("--capital", type=float, default=25_000)
    ap.add_argument("--latency", type=float, default=0.6)
    ap.add_argument("--fresh", action="store_true")
    a = ap.parse_args()

    async def go():
        await Node(a.capital, a.fresh, a.latency).run(a.minutes)
    asyncio.run(go())


if __name__ == "__main__":
    main()
