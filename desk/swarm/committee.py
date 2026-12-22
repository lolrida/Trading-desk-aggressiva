"""Il comitato degli agenti, dal vivo: una decisione al giorno su BTC ed ETH, con lo stesso codice della verifica storica.

    python -m desk.swarm.committee      # aggiorna le fonti, scrive var/signals/sciame.json e registra i pareri

Rilanciarlo nella stessa giornata dà gli stessi pesi: usa solo dati già chiusi a mezzanotte UTC.
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import numpy as np

from .agents import AGENTS, Ctx, View, committee
from .book import record
from .sources import JOBS, D, derive, load, update

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "var/signals/sciame.json"
HISTORY = 900                      # giorni ricostruiti: più della finestra più lunga (365) e del suo riscaldamento
IID = {"BTC": "BTC-USD-PERP.HYPERLIQUID", "ETH": "ETH-USD-PERP.HYPERLIQUID"}


def decide(raw: dict, today: int) -> tuple[dict[str, float], list[View]]:
    """Pesi (0,5 per moneta alla massima convinzione) e pareri di oggi."""
    c = Ctx(np.arange(today - HISTORY, today + 1), raw)
    S, com = committee(c)
    views = []
    for g in AGENTS:
        for a in com:
            x = float(S[g.name][a][-1])
            if np.isfinite(x):
                views.append(View(g.name, a, round(x, 4), 24.0, f"{g.hypothesis} (punteggio {x:+.2f})", today * D, float(c.series(f"px_{a.lower()}")[-1])))
    w = {IID[a]: round(0.5 * float(x[-1]), 5) for a, x in com.items() if np.isfinite(x[-1])}
    return w, views


def main() -> None:
    t0 = time.time()
    msg = asyncio.run(update())
    bad = {k: v for k, v in msg.items() if v.startswith("non aggiornata")}
    today = int(time.time()) // D
    w, views = decide(derive({k: load(k) for k in JOBS}), today)
    if not w:
        raise SystemExit(f"meno di 4 agenti hanno dati freschi: nessuna decisione. Fonti: {bad}")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps({"ts": time.time(), "decision": today * D * 1000, "weights": w, "views": [[v.agent, v.asset, v.score] for v in views]}))
    tmp.replace(OUT)
    record(views)
    s = {}
    for v in views:
        s.setdefault(v.agent, []).append(f"{v.asset} {v.score:+.2f}")
    print(f"comitato: {' '.join(f'{k[:3]} {x:+.3f}' for k, x in w.items())} in {time.time() - t0:.0f}s; " + "; ".join(f"{k}: {', '.join(x)}" for k, x in s.items()) + (f"; fonti mancanti: {bad}" if bad else ""))


if __name__ == "__main__":
    main()
