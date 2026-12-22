"""Funding dei perpetual azionari di Hyperliquid, incassato senza rischio di mercato: vendi il perpetual, compri l'azione vera.

    python -m desk.research.equity_carry --fetch     # circa mezz'ora: l'API ha un limite di richieste
    python -m desk.research.equity_carry

Il primo studio (90 giorni, dal 23 settembre) ignorava la differenza di prezzo fra perpetual e azione. Qui la regola è la stessa,
scritta il 2026-12-22 prima di scaricare i mesi precedenti, che nessuno qui ha guardato:

  decisione = alla chiusura di New York, con la media del funding dei 7 giorni prima (l'ultima ora non conta: non sarebbe nota in tempo)
  si entra  = sopra il 12% annuo; si esce sotto il 5%; al massimo 10 titoli, i più ricchi; pesi uguali
  prezzi    = perpetual nell'ora che finisce alla chiusura, azione alla chiusura ufficiale: la differenza di prezzo entra nel conto
  costi     = commissione taker e metà spread misurato sul perpetual, 2 bps per lato sull'azione; poi tutto doppio
  Passa se sui mesi mai visti (prima del 23 settembre) rende almeno il 5% annuo netto sul nozionale, con Sharpe giornaliero di almeno 1,
  e resta positiva a costi doppi. Non conta i dividendi incassati sull'azione (prudente) né il costo del capitale immobilizzato.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from ..data import hyperliquid as hl
from ..data.net import Net
from .stats import max_dd, sharpe

ROOT = Path(__file__).resolve().parents[2]
D = ROOT / "data/hl/carry"
H = 3_600_000
SEEN = pd.Timestamp("2026-09-23")
NOT_SHARES = {"SP500", "XYZ100", "JP225", "KR200", "NIFTY", "GOLD", "SILVER", "COPPER", "PLATINUM", "PALLADIUM", "NATGAS", "CL", "BRENTOIL", "HO", "EUR", "GBP", "JPY",
              "ANT", "SPCX", "SHEIN", "UNITREE", "JIO"}          # indici, materie prime, valute e società non quotate


ENTER, LEAVE, TOP = 0.12, 0.05, 10


def pick(f: np.ndarray, on: np.ndarray, sane: np.ndarray, enter: float = ENTER, leave: float = LEAVE, top: int = TOP) -> np.ndarray:
    """La regola, una sola per lo studio e per il desk: chi rende ancora resta, poi entrano i più ricchi finché c'è posto."""
    on = on & np.isfinite(f) & ~(f < leave)
    for j in np.argsort(-np.nan_to_num(f, nan=-9)):
        if on.sum() < top and not on[j] and sane[j] and f[j] > enter:
            on[j] = True
    return on


def yahoo(names: list[str], start: str) -> pd.DataFrame:
    import yfinance as yf
    x = yf.download(names, start=start, auto_adjust=False, progress=False, threads=True)["Close"]
    return x if isinstance(x, pd.DataFrame) else x.to_frame(names[0])


async def fetch(top: int, days: int) -> None:
    D.mkdir(parents=True, exist_ok=True)
    hl.BUCKET = hl.Bucket(500)                                   # il resto del limite serve al desk in funzione
    async with Net(3) as net:
        mk = {c: m for c, m in (await hl.markets(net, ("xyz",))).items() if c.split(":")[1] not in NOT_SHARES}
        names = [c.split(":")[1] for c in sorted(mk, key=lambda c: -float(mk[c]["dayNtlVlm"]))[:3 * top]]
        px = yahoo(names, "2026-12-10").ffill().iloc[-1]
        ok = [n for n in names if n in px and np.isfinite(px[n]) and abs(np.log(float(mk[f"xyz:{n}"]["markPx"]) / px[n])) < 0.06][:top]
        print(f"{len(ok)} titoli con l'azione vera quotata allo stesso prezzo: {' '.join(ok)}", flush=True)
        t0 = int((time.time() - days * 86400) * 1000)
        for n in ok:
            f = D / f"{n}.json"
            if f.exists():
                continue
            c = f"xyz:{n}"
            fr, cd = await hl.funding(net, c, t0), await hl.candles(net, c, "1h", days * 24)
            i, mid = mk[c].get("impactPxs"), float(mk[c].get("midPx") or 0)
            f.write_text(json.dumps({"fund": [[t, r] for t, r, _ in fr], "px": [[x["t"], float(x["c"])] for x in cd], "taker": mk[c]["taker"],
                                     "impact": (float(i[1]) - float(i[0])) / mid if i and mid else 1e-3, "vol": float(mk[c]["dayNtlVlm"])}))
            print(f"  {n}: {len(fr)} ore di funding, {len(cd)} candele", flush=True)


def load() -> dict:
    X = {f.stem: json.loads(f.read_text()) for f in sorted(D.glob("*.json"))}
    S = yahoo(list(X), "2026-05-01")
    days = S.index[S.notna().sum(axis=1) > len(X) / 2]
    close = [int(d.tz_localize("America/New_York").replace(hour=16).timestamp() * 1000) for d in days]     # tiene conto dell'ora legale
    n, m = len(days), len(X)
    P, F7, FD, C = np.full((n, m), np.nan), np.full((n, m), np.nan), np.zeros((n, m)), np.zeros(m)
    for j, (k, x) in enumerate(X.items()):
        px, fu = {t: c for t, c in x["px"]}, np.array(x["fund"], float)
        t, r = fu[:, 0] // H * H, fu[:, 1]
        cs = np.concatenate([[0.0], np.cumsum(r)])
        for i, c in enumerate(close):
            P[i, j] = px.get(c - H, np.nan)                       # candela dell'ora che finisce alla chiusura
            a, b = np.searchsorted(t, [c - 169 * H, c - H], side="right")
            if b - a >= 160:
                F7[i, j] = (cs[b] - cs[a]) / (b - a) * 8760
            if i:
                a, b = np.searchsorted(t, [close[i - 1], c], side="right")
                FD[i, j] = cs[b] - cs[a]                           # incassato dalla chiusura precedente a questa
        C[j] = x["taker"] + x["impact"] / 2 + 2e-4
    return {"days": days, "names": list(X), "S": S.loc[days, list(X)].to_numpy(), "P": P, "F7": F7, "FD": FD, "cost": C}


def run(x: dict, enter: float = ENTER, leave: float = LEAVE, top: int = TOP, mult: float = 1.0) -> dict:
    n, m = x["P"].shape
    basis = np.log(x["P"] / x["S"])
    on, W = np.zeros(m, bool), np.zeros((n, m))
    for i in range(n):
        f = x["F7"][i]
        sane = np.isfinite(f) & np.isfinite(basis[i]) & (np.abs(basis[i]) < 0.05)
        on = pick(f, on, sane, enter, leave, top)
        W[i] = on / top
    rs, rp = (np.vstack([np.zeros(m), y[1:] / y[:-1] - 1]) for y in (x["S"], x["P"]))
    prev = np.vstack([np.zeros(m), W[:-1]])
    carry, price = (prev * np.nan_to_num(x["FD"])).sum(1), (prev * np.nan_to_num(rs - rp)).sum(1)
    cost = (np.abs(W - prev) * x["cost"] * mult).sum(1)
    return {"net": carry + price - cost, "carry": carry, "price": price, "cost": cost, "gross": prev.sum(1), "W": W}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--top", type=int, default=30)
    a = ap.parse_args()
    if a.fetch:
        return asyncio.run(fetch(a.top, 208))
    x = load()
    new = np.asarray(x["days"] < SEEN)
    print(f"{len(x['names'])} titoli, {len(x['days'])} sedute, {x['days'][0]:%F} - {x['days'][-1]:%F}")
    b = np.log(x["P"] / x["S"])
    print(f"differenza fra perpetual e azione alla chiusura: media {np.nanmean(b):+.2%}, deviazione {np.nanstd(b):.2%}")
    res, year = {}, 252
    for k, mult in (("costi normali", 1.0), ("costi doppi", 2.0)):
        r = run(x, mult=mult)
        for lab, s in (("mai visti", new), ("già visti", ~new)):
            z, g = r["net"][s], r["gross"][s]
            inv = g.mean()
            res[f"{k}, {lab}"] = q = {"resa_sul_nozionale": round(float(z.mean() * year / max(inv, 1e-9)), 4), "sharpe": round(sharpe(z, year), 2), "investito": round(float(inv), 2),
                                      "dd": round(float(max_dd(z / max(inv, 1e-9))), 4), "peggior_giorno": round(float((z / max(inv, 1e-9)).min()), 4), "positivi": round(float((z[g > 0] > 0).mean()) if (g > 0).any() else 0, 2)}
            print(f"{k}, mesi {lab}: {q['resa_sul_nozionale']:+.1%} annuo sul nozionale (funding {r['carry'][s].mean() * year / max(inv, 1e-9):+.1%}, prezzo {r['price'][s].mean() * year / max(inv, 1e-9):+.1%}, "
                  f"costi {-r['cost'][s].mean() * year / max(inv, 1e-9):+.1%}), Sharpe {q['sharpe']:+.2f}, investito {inv:.0%}, drawdown {q['dd']:.1%}, giorno peggiore {q['peggior_giorno']:+.2%}, giorni positivi {q['positivi']:.0%}")
    n1, n2 = res["costi normali, mai visti"], res["costi doppi, mai visti"]
    ok = n1["resa_sul_nozionale"] >= 0.05 and n1["sharpe"] >= 1 and n2["resa_sul_nozionale"] > 0
    W = run(x)["W"]
    print("titoli oggi:", ", ".join(f"{x['names'][j]} {x['F7'][-1, j]:+.0%}" for j in np.argsort(-W[-1] - np.nan_to_num(x["F7"][-1]) * 1e-3)[:10] if W[-1, j] > 0) or "nessuno")
    (ROOT / "var/research/equity_carry.json").write_text(json.dumps({"righe": res, "ok": bool(ok), "titoli": x["names"]}, indent=1))
    print("PASSA" if ok else "NON PASSA")


if __name__ == "__main__":
    sys.exit(main())
