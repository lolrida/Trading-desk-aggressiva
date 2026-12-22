"""Registro dei pareri: ogni parere prende un voto quando scade, e solo chi dimostra di guadagnare può muovere denaro.

Il voto è il rendimento realizzato nella direzione indicata, pesato col punteggio e al netto dei costi di entrata e uscita.
La prova è una sequenza di confidenza sempre valida: si può guardare a ogni voto senza gonfiare i falsi positivi.
"""
from __future__ import annotations

import json
import math
import sqlite3
import time
from pathlib import Path

from ..core.allocator import cs_radius

ROOT = Path(__file__).resolve().parents[2]
DB = ROOT / "var/swarm/views.db"
COST_BPS = 12.0                    # entrata più uscita a mercato
ALPHA = 0.05
MIN_N = 60                         # sotto questo numero di voti indipendenti non si promuove nessuno


def db(path: Path | None = None) -> sqlite3.Connection:
    p = path or DB
    p.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(p, timeout=30)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("""CREATE TABLE IF NOT EXISTS views(agent TEXT, asset TEXT, ts REAL, score REAL, horizon_h REAL, px REAL, why TEXT,
                 px1 REAL, net_bps REAL, gross_bps REAL, PRIMARY KEY(agent, asset, ts))""")
    return c


def record(views: list, path: Path | None = None) -> int:
    """Un parere non si riscrive mai: il primo resta, altrimenti ci si potrebbe correggere dopo aver visto il prezzo."""
    c = db(path)
    n = c.executemany("INSERT OR IGNORE INTO views(agent, asset, ts, score, horizon_h, px, why) VALUES(?,?,?,?,?,?,?)",
                      [(v.agent, v.asset, v.ts, v.score, v.horizon_h, v.px, v.why[:600]) for v in views if v.px > 0 and math.isfinite(v.score)]).rowcount
    c.commit()
    c.close()
    return n


def mark(price, now: float | None = None, path: Path | None = None) -> int:
    """Dà il voto ai pareri scaduti. `price(asset, ts)` è il prezzo a quell'istante, o None se non si sa ancora."""
    now = now or time.time()
    c = db(path)
    k = 0
    for a, s, ts, sc, h, px in c.execute("SELECT agent, asset, ts, score, horizon_h, px FROM views WHERE net_bps IS NULL AND ts + horizon_h * 3600 <= ?", (now,)).fetchall():
        p1 = price(s, ts + h * 3600)
        if p1:
            g = sc * (p1 / px - 1) * 1e4
            c.execute("UPDATE views SET px1=?, gross_bps=?, net_bps=? WHERE agent=? AND asset=? AND ts=?", (p1, g, g - abs(sc) * COST_BPS, a, s, ts))
            k += 1
    c.commit()
    c.close()
    return k


def report(path: Path | None = None) -> dict[str, dict]:
    """Bilancio per agente. I pareri dati nello stesso istante contano come uno: le monete si muovono insieme."""
    c = db(path)
    by: dict[str, dict[float, list]] = {}
    H = {}
    for a, ts, n, g, h in c.execute("SELECT agent, ts, net_bps, gross_bps, horizon_h FROM views WHERE net_bps IS NOT NULL AND score != 0 ORDER BY ts"):
        by.setdefault(a, {}).setdefault(ts, []).append((n, g))
        H[a] = h
    tot = dict(c.execute("SELECT agent, COUNT(*) FROM views GROUP BY agent"))
    c.close()
    out = {}
    for a, n in tot.items():
        net, gross, last = [], [], -1e18
        for ts, v in by.get(a, {}).items():
            if ts >= last + H[a] * 3600 - 1:                 # orizzonti sovrapposti non sono prove in più
                last = ts
                net.append(sum(x for x, _ in v) / len(v))
                gross.append(sum(x for _, x in v) / len(v))
        k = len(net)
        m = sum(net) / k if k else 0.0
        sd = math.sqrt(sum((x - m) ** 2 for x in net) / (k - 1)) if k > 1 else 0.0
        lo = m - cs_radius(k, sd, ALPHA / len(tot))          # più agenti si provano, più ognuno deve essere convincente
        out[a] = {"views": n, "scored": len(net), "net_bps": round(m, 2), "gross_bps": round(sum(gross) / len(gross), 2) if gross else 0.0,
                  "lower": round(lo, 2) if math.isfinite(lo) else None, "promoted": bool(len(net) >= MIN_N and lo > 0)}
    return out


if __name__ == "__main__":
    print(json.dumps(report(), indent=1))
