"""Funding delle ore in cui il desk era fermo con posizioni aperte: sull'exchange si paga lo stesso, quindi si paga anche qui.

Il desk segna quanto deve in `Desk.owed`, che sta nello stato salvato: un altro riavvio non lo cancella. Qui un thread legge i tassi
storici veri, senza fretta perché il limite di richieste serve prima ai segnali. L'addebito avviene nel ciclo del desk.
"""
from __future__ import annotations

import asyncio
import threading
from collections import deque

from ..nt.universe import coin
from .hyperliquid import funding
from .net import Net


async def past_rates(net: Net, i: str, a: int, b: int) -> dict[int, float]:
    """Tassi pagati allo scoccare delle ore da `a` a `b` comprese. Le ore si contano dal 1970, in UTC."""
    r = {round(t / 3_600_000): x for t, x, _ in await funding(net, coin(i), a * 3_600_000 - 60_000)}
    return {k: x for k, x in r.items() if a <= k <= b}


class Collector:
    def __init__(self, read=past_rates, pause: float = 6.0, retry: float = 60.0, tries: int = 10) -> None:
        self.read, self.pause, self.retry, self.tries = read, pause, retry, tries
        self.out: deque = deque()
        self.job: threading.Thread | None = None
        self.t, self.n = 0.0, 0

    def tick(self, desk, now: float) -> None:
        while self.out:
            desk.pay_owed(*self.out.popleft())
        if not desk.owed:
            self.n = 0
        elif now - self.t >= self.retry and not (self.job and self.job.is_alive()):
            self.t, self.n = now, self.n + 1
            self.job = threading.Thread(target=lambda rows: asyncio.run(self.fetch(rows)), args=([list(r) for r in desk.owed],), daemon=True)
            self.job.start()

    async def fetch(self, rows: list[list]) -> None:
        got: dict[tuple, dict[int, float]] = {}
        async with Net(concurrency=1) as net:
            for row in rows:
                k = i, a, b = row[1], row[4], row[5]
                if k not in got:
                    try:
                        got[k] = await self.read(net, i, a, b)
                    except Exception as e:                    # la riga resta in conto e si riprova al giro dopo
                        print(f"funding arretrato di {i} non letto: {e!r}", flush=True)
                        got[k] = {}
                    await asyncio.sleep(self.pause)
                # l'ultima ora può non essere ancora pubblicata: si aspetta, ma non per sempre
                if len(got[k]) == b - a + 1 or (got[k] and self.n >= self.tries):
                    self.out.append((row, got[k]))
