"""Momentum di probabilità su Polymarket: dopo un movimento forte, il prezzo continua o torna indietro? E basta a pagare i costi?

    python -m desk.data.poly_hist resolved --pages 400      # mercati risolti con prezzo orario
    python -m desk.research.poly_momentum
    python -m desk.research.poly_momentum --tutti 480        # la controprova: secondi di download, oppure 0 se i dati ci sono già

A ogni ora, per ogni mercato con scadenza prevista entro 13 giorni: movimento nelle ultime k ore, ingresso all'ora dopo nel verso del
movimento, uscita dopo h ore o all'esito. Regole contro gli errori tipici:
- si guarda la scadenza PREVISTA, nota in anticipo: scegliere i mercati dalla chiusura effettiva farebbe vedere il futuro
  (chi chiude prima del tempo, di solito, ha già vinto);
- una scommessa per mercato e per episodio: finché è aperta non se ne apre un'altra;
- la significatività si calcola per evento, non per riga: cento mercati sulla stessa partita sono un'osservazione sola;
- soglie scelte sulla prima metà del periodo, confermate sulla seconda.

Esito (dicembre 2026). Seguire il movimento perde in tutte le 128 regole. Andare contro, nello sport, sembrava rendere 4,4 centesimi
ad azione (t 6,2 su 5.493 eventi). Era un inganno: i mercati erano scelti per volume FINALE, che al momento della scommessa non si
conosce. Dove il prezzo iniziale era sbagliato e qualcuno lo ha poi corretto, il volume è alto; dove non è successo, è basso. Su 36.000
mercati presi a caso, compresi quelli mai scambiati, la stessa regola perde 0,41 centesimi. Il volume finale spiegava tutto: +19 centesimi
sopra i 10.000 dollari, -1,7 dove non è passato nessuno.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import pickle
import random
import time
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import polars as pl

from ..data.net import Net
from ..data.poly import GAMMA, HDR, history, parse_market

ROOT = Path(__file__).resolve().parents[2]
D = ROOT / "data/poly"
HALF = 0.005                       # mezzo spread per lato: un centesimo è il minimo sui mercati attivi
KS, THR, HOLD = (1, 3, 6, 24), (0.03, 0.05, 0.10, 0.20), (1, 6, 24, 0)      # 0 = fino all'esito


def episodes(t: np.ndarray, p: np.ndarray, end: float, up: float, rate: float, k: int, thr: float, hold: int) -> list[tuple[float, float, float]]:
    """[(ora di ingresso, lordo, costo)] in dollari per azione comprata. t: ore intere; p: prezzo del SÌ."""
    out, i, n = [], 0, len(t)
    while i < n - 1:
        j = np.searchsorted(t, t[i] - k)
        if j < i and t[j] == t[i] - k and t[i + 1] == t[i] + 1 and 0 < end / 3600 - t[i] <= 312 and abs(d := p[i] - p[j]) >= thr:
            a, s = p[i + 1], 1 if d > 0 else -1                        # si entra un'ora dopo aver visto il movimento
            if 0.03 <= a <= 0.97:
                cost = HALF + rate * a * (1 - a)
                e = np.searchsorted(t, t[i + 1] + hold) if hold else n
                if e >= n:                                              # esito: si incassa 0 o 1, senza costi di uscita
                    out.append((t[i + 1], s * (up - a), cost))
                    break
                b = p[e]
                out.append((t[i + 1], s * (b - a), cost + HALF + rate * b * (1 - b)))
                i = e
                continue
        i += 1
    return out


def by_event(rows: list[tuple]) -> tuple[float, float, int]:
    """(media netta per scommessa, t per evento, eventi)."""
    ev: dict[str, list[float]] = {}
    for e, _, g, c in rows:
        ev.setdefault(e, []).append(g - c)
    x = np.array([np.mean(v) for v in ev.values()])
    return float(np.mean([g - c for _, _, g, c in rows])), float(x.mean() / x.std() * len(x) ** 0.5) if len(x) > 2 and x.std() > 0 else 0.0, len(x)


def when(s: str) -> float:
    return datetime.fromisoformat(s.replace(" ", "T").replace("Z", "+00:00") + (":00" if s.endswith("+00") else "")).timestamp()


async def fetch_all(budget: float, days: int = 24) -> list[tuple]:
    """Mercati risolti dei campionati americani, in ordine casuale e senza guardare il volume, coi prezzi fino all'inizio della partita."""
    now, t0 = time.time(), time.time()
    iso = lambda t: datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    async with Net(24) as net:
        ev: dict[str, dict] = {}

        async def span(tag, a, b):
            cur = ""
            while True:
                x = await net.json(f"{GAMMA}/events/keyset?closed=true&tag_slug={tag}&limit=100&end_date_min={iso(a)}&end_date_max={iso(b)}{cur}", headers=HDR)
                ev.update({e["slug"]: (tag, e) for e in x.get("events") or []})
                if not x.get("events") or not x.get("next_cursor"):
                    return
                cur = f"&after_cursor={x['next_cursor']}"
        await asyncio.gather(*(span(g, now - (k + 2) * 86400, now - k * 86400) for g in ("nba", "nfl", "nhl", "cfb") for k in range(0, days, 2)))
        M = [(g, s, when(x["gameStartTime"]), float(x.get("volumeNum") or 0), m) for s, (g, e) in ev.items() for x in e.get("markets", [])
             if x.get("gameStartTime") and (m := parse_market(x)) and m.resolved is not None]
        random.Random(0).shuffle(M)
        out = []
        for i in range(0, len(M), 480):
            if time.time() - t0 > budget:
                break
            B = M[i:i + 480]
            H = await asyncio.gather(*(history(net, m.up, int(g0 - 5 * 86400), int(g0), 3600) for _, _, g0, _, m in B), return_exceptions=True)
            out += [(g, s, m.slug, g0, v, m.resolved, m.rate, h) for (g, s, g0, v, m), h in zip(B, H) if not isinstance(h, Exception)]
        print(f"{len(out)} mercati su {len(M)}, presi a caso")
        return out


def check_all(budget: float) -> None:
    f = D / "us_all.pkl"
    if budget:
        f.write_bytes(pickle.dumps(asyncio.run(fetch_all(budget))))
    X, R = pickle.loads(f.read_bytes()), []
    for _, ev, _, g0, vol, up, rate, h in X:
        a = {int(t) // 3600: p for t, p in h if t <= g0 and 0 < p < 1}
        if len(a) > 3:
            R += [(ev, t, -g, c, vol) for t, g, c in episodes(np.array(list(a)), np.array(list(a.values())), g0, up, rate, 6, 0.20, 0)]
    print(f"{len(X)} mercati, {sum(x[4] == 0 for x in X)} mai scambiati. Contro un movimento di 20c in 6 ore, prima della partita, fino all'esito:")
    for lab, lo, hi in (("tutti", 0, 1e15), ("mai o quasi scambiati", 0, 1), ("fino a 10.000 $", 1, 1e4), ("oltre 10.000 $", 1e4, 1e15)):
        m, t, n = by_event([r[:4] for r in R if lo <= r[4] < hi])
        print(f"  volume finale: {lab:22s} {100 * m:+6.2f} centesimi netti, t {t:+.1f}, {n} eventi")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tutti", type=float, metavar="SECONDI")
    a = ap.parse_args()
    if a.tutti is not None:
        return check_all(a.tutti)
    m = pl.read_parquet(D / "resolved_markets.parquet").unique("slug")
    h = pl.read_parquet(D / "resolved_hist.parquet").with_columns((pl.col("t") // 3600).alias("h")).group_by(["slug", "h"]).agg(pl.col("p").last()).sort(["slug", "h"])
    X = {s[0]: (g["h"].to_numpy(), g["p"].to_numpy()) for s, g in h.group_by("slug", maintain_order=True)}
    M = []
    for r in m.iter_rows(named=True):
        if r["slug"] not in X or r["end"] <= 0:
            continue
        t, p = X[r["slug"]]
        k = t <= (r["closed"] - 60) // 3600                             # l'ultimo punto dopo la chiusura è già l'esito
        k &= ~((p <= 0.0) | (p >= 1.0))
        if k.sum() > 3:
            M.append((r["event"], bool(r["game_start"]), t[k], p[k], r["end"], r["up"], r["rate"]))
    cut = float(np.median([x[2][-1] for x in M]))
    print(f"{len(M)} mercati, {len({x[0] for x in M})} eventi; prima metà fino a {np.datetime64(int(cut), 'h')}")
    res = []
    for sport in (False, True):
        for k in KS:
            for thr in THR:
                for hold in HOLD:
                    R = [(e, *x) for e, sp, t, p, end, up, rate in M if sp == sport for x in episodes(t, p, end, up, rate, k, thr, hold)]
                    A, B = [x for x in R if x[1] <= cut], [x for x in R if x[1] > cut]
                    if min(len({x[0] for x in A}), len({x[0] for x in B})) < 30:
                        continue
                    ga, gb = (float(np.mean([x[2] for x in z])) for z in (A, B))
                    # verso contrario: stesso lordo col segno cambiato, stessi costi
                    ra, rb = ([(e, t, -g, c) for e, t, g, c in z] for z in (A, B))
                    res.append({"sport": sport, "k": k, "thr": thr, "hold": hold, "n": len(R), "lordo_a": ga, "lordo_b": gb, "seguire_a": by_event(A), "seguire_b": by_event(B), "contro_a": by_event(ra), "contro_b": by_event(rb)})
    lab = lambda r: f"{'sport' if r['sport'] else 'altro'}, movimento di {100 * r['thr']:.0f}c in {r['k']}h, {'fino all esito' if not r['hold'] else 'per ' + str(r['hold']) + 'h'}"
    for v in ("seguire", "contro"):
        q = sorted(res, key=lambda r: -r[v + "_a"][1])[:4]
        print(f"\n{v.upper()} il movimento, le 4 regole migliori della prima metà (centesimi netti per azione):")
        for r in q:
            a, b = r[v + "_a"], r[v + "_b"]
            print(f"  {lab(r):52s} A {100 * a[0]:+.2f} (t {a[1]:+.1f}, {a[2]} eventi)   B {100 * b[0]:+.2f} (t {b[1]:+.1f}, {b[2]} eventi)")
    ok = [(v, r) for r in res for v in ("seguire", "contro") if r[v + "_a"][1] > 3 and r[v + "_b"][1] > 2 and r[v + "_b"][0] > 0]
    print(f"\n{2 * len(res)} regole provate; positive in entrambe le metà con t oltre 3 e 2: {len(ok)}")
    for v, r in ok:
        print("  ", v, lab(r), r[v + "_a"], r[v + "_b"])
    g = np.array([[r["lordo_a"], r["lordo_b"]] for r in res if not r["sport"]])
    print(f"lordo medio nel verso del movimento, mercati non sportivi: {100 * g[:, 0].mean():+.2f}c e {100 * g[:, 1].mean():+.2f}c")
    (ROOT / "var/research/poly_momentum.json").write_text(json.dumps(res))


if __name__ == "__main__":
    main()
