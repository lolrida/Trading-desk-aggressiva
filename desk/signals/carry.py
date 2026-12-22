"""Funding dei perpetual azionari: ogni giorno alle 15:50 di New York decide quali titoli conviene vendere lì e comprare come azioni.

    python -m desk.signals.carry             # scrive var/signals/carry.json

La regola è la stessa funzione usata nello studio (desk.research.equity_carry.pick). Qui non si manda nessun ordine:
le due gambe le muovono i nodi Hyperliquid e Alpaca (desk.strategies.carry).
"""
from __future__ import annotations

import asyncio
import json
import time

import numpy as np

from ..brokers.alpaca import UNIVERSE
from ..data.hyperliquid import every, funding
from ..data.net import Net
from ..research.equity_carry import TOP, pick
from ..strategies.carry import SIGNAL, perp


async def main() -> None:
    now = time.time()
    try:
        old = json.loads(SIGNAL.read_text())["weights"]
    except (OSError, ValueError, KeyError):
        old = {}
    async with Net(4) as net:
        r = await every(lambda n: funding(net, f"xyz:{n}", int((now - 168 * 3600) * 1000)), list(UNIVERSE))
    f = np.array([np.mean([x[1] for x in v]) * 8760 if len(v) >= 160 else np.nan for v in r])
    on = pick(f, np.array([perp(n) in old for n in UNIVERSE]), np.ones(len(f), bool))
    SIGNAL.parent.mkdir(parents=True, exist_ok=True)
    tmp = SIGNAL.with_suffix(".tmp")
    tmp.write_text(json.dumps({"decision": int(now), "ts": now, "weights": {perp(n): -1 / TOP for n, x in zip(UNIVERSE, on) if x},
                               "apr": {n: round(float(x), 4) for n, x in zip(UNIVERSE, f) if np.isfinite(x)}}))
    tmp.replace(SIGNAL)
    best = ", ".join(f"{UNIVERSE[j]} {f[j]:+.1%}" for j in np.argsort(-np.nan_to_num(f, nan=-9))[:4])
    print(f"{int(on.sum())} titoli sopra soglia; funding più alti, su base annua: {best}")


if __name__ == "__main__":
    asyncio.run(main())
