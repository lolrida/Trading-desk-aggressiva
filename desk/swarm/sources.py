"""Serie giornaliere per gli agenti: flussi on-chain, borse, volatilità implicita, liquidità in dollari. Solo fonti pubbliche.

    python -m desk.swarm.sources        # aggiorna data/swarm/*.json

Ogni serie è {giorno UTC: valore}, dove il giorno è quello a cui il dato si riferisce. Quanto tardi lo si conosce
davvero è scritto in LAG, e gli agenti non lo leggono mai prima.
"""
from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from ..data.hyperliquid import funding
from ..data.net import Net

ROOT = Path(__file__).resolve().parents[2]
DIR = ROOT / "data/swarm"
UA = {"User-Agent": "Mozilla/5.0"}
D = 86400
# giorni fra il giorno del dato e la prima mezzanotte in cui è certo che sia pubblico
LAG = {"stable": 2, "exflow_btc": 3, "exflow_eth": 3, "dvol_btc": 1, "dvol_eth": 1, "cb_btc": 1, "cb_eth": 1, "bn_btc": 1, "bn_eth": 1,
       "fund_btc": 1, "fund_eth": 1, "tga": 4, "rrp": 2, "px_btc": 1, "px_eth": 1, "prem_btc": 1, "prem_eth": 1}


def day(s: str) -> int:
    return int(datetime.fromisoformat(s[:10]).replace(tzinfo=timezone.utc).timestamp()) // D


async def stable(net: Net, old: dict) -> dict[int, float]:
    r = await net.json("https://stablecoins.llama.fi/stablecoincharts/all", headers=UA)
    return {int(x["date"]) // D: float(x["totalCirculating"]["peggedUSD"]) for x in r}


async def exflow(net: Net, asset: str, old: dict) -> dict[int, float]:
    """Flusso netto in uscita dalle borse, in frazione del traffico: (uscite - entrate) / (uscite + entrate)."""
    out, url = {}, f"https://community-api.coinmetrics.io/v4/timeseries/asset-metrics?assets={asset}&metrics=FlowInExUSD,FlowOutExUSD&frequency=1d&page_size=10000&start_time=2018-01-01"
    while url:
        r = await net.json(url, headers=UA)
        for x in r["data"]:
            if x.get("FlowInExUSD") and x.get("FlowOutExUSD"):
                i, o = float(x["FlowInExUSD"]), float(x["FlowOutExUSD"])
                if i + o > 0:
                    out[day(x["time"])] = (o - i) / (o + i)
        url = r.get("next_page_url")
    return out


async def dvol(net: Net, cur: str, old: dict) -> dict[int, float]:
    """Volatilità implicita a 30 giorni di Deribit, chiusura del giorno."""
    out, end = {}, int(time.time() * 1000)
    a = int(datetime(2021, 3, 1, tzinfo=timezone.utc).timestamp() * 1000)
    while end:
        r = (await net.json(f"https://www.deribit.com/api/v2/public/get_volatility_index_data?currency={cur}&start_timestamp={a}&end_timestamp={end}&resolution=1D", headers=UA))["result"]
        for x in r["data"]:
            out[int(x[0]) // 1000 // D] = float(x[4])
        end = r.get("continuation")
    out.pop(int(time.time()) // D, None)                    # la candela di oggi non è chiusa
    return out


async def coinbase(net: Net, pair: str, old: dict) -> dict[int, list]:
    """Chiusure orarie di Coinbase per giorno: 24 valori, None dove manca."""
    now = int(time.time()) // D
    first = max(old, default=day("2020-01-01") - 1) + 1
    out = dict(old)

    async def block(a: int):
        b = min(a + 12, now)
        r = await net.json(f"https://api.exchange.coinbase.com/products/{pair}/candles?granularity=3600&start={datetime.fromtimestamp(a * D, timezone.utc):%Y-%m-%dT%H:%M:%SZ}"
                           f"&end={datetime.fromtimestamp(b * D - 1, timezone.utc):%Y-%m-%dT%H:%M:%SZ}", headers=UA)
        return r
    for r in await asyncio.gather(*(block(a) for a in range(first, now, 12))):
        for t, _, _, _, c, _ in r:
            out.setdefault(t // D, [None] * 24)[t % D // 3600] = c
    return out


async def binance(net: Net, sym: str, old: dict) -> dict[int, list]:
    """Chiusure orarie di Binance spot per giorno, dal mirror pubblico dei dati di mercato."""
    now = int(time.time()) // D
    first = max(old, default=day("2020-01-01") - 1) + 1
    out = dict(old)
    for r in await asyncio.gather(*(net.json(f"https://data-api.binance.vision/api/v3/klines?symbol={sym}&interval=1h&limit=960&startTime={a * D * 1000}&endTime={min(a + 40, now) * D * 1000 - 1}")
                                    for a in range(first, now, 40))):
        for x in r:
            t = int(x[0]) // 1000
            out.setdefault(t // D, [None] * 24)[t % D // 3600] = float(x[4])
    return out


async def fund(net: Net, coin: str, old: dict) -> dict[int, float]:
    """Funding di Hyperliquid sommato per giorno, solo giorni completi (dal 12 maggio 2023)."""
    now = int(time.time()) // D
    first = max(max(old, default=0) + 1, day("2023-05-13"))
    out, n = dict(old), {}
    for t, r, _ in await funding(net, coin, first * D * 1000):
        k = int(t) // 1000 // D
        if first <= k < now:
            n.setdefault(k, []).append(r)
    out.update({k: sum(v) * 24 / len(v) for k, v in n.items() if len(v) >= 20})
    return out


def derive(raw: dict[str, dict]) -> dict[str, dict]:
    """Serie calcolate: prezzo a fine giornata e premio medio orario di Coinbase su Binance, in bps."""
    for a in ("btc", "eth"):
        bn, cb = raw.get(f"bn_{a}", {}), raw.get(f"cb_{a}", {})
        raw[f"px_{a}"] = {k: v[23] for k, v in bn.items() if v[23]}
        raw[f"prem_{a}"] = {}
        for k in bn.keys() & cb.keys():
            q = [c / b - 1 for c, b in zip(cb[k], bn[k]) if c and b]
            if len(q) >= 18:
                raw[f"prem_{a}"][k] = sum(q) / len(q) * 1e4
    return raw


async def tga(net: Net, old: dict) -> dict[int, float]:
    """Cassa del Tesoro americano presso la Fed, in milioni: quando scende, dollari entrano nel sistema."""
    out, page = {}, 1
    while True:
        r = await net.json("https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/dts/operating_cash_balance"
                           f"?filter=record_date:gte:2019-01-01&page[size]=5000&page[number]={page}", headers=UA)
        for x in r["data"]:
            t = x["account_type"]
            v = x.get("open_today_bal") if "Closing Balance" in t or t in ("Federal Reserve Account",) else None
            if v in (None, "null") and "Closing Balance" in t:
                v = x.get("close_today_bal")
            if v not in (None, "null"):
                out[day(x["record_date"])] = float(v)
        if page >= int(r["meta"]["total-pages"]):
            return out
        page += 1


async def rrp(net: Net, old: dict) -> dict[int, float]:
    """Liquidità parcheggiata alla Fed (reverse repo overnight), in milioni."""
    out = {}
    for y in range(2019, datetime.now(timezone.utc).year + 1):
        r = await net.json(f"https://markets.newyorkfed.org/api/rp/reverserepo/propositions/search.json?startDate={y}-01-01&endDate={y}-12-31", headers=UA)
        for x in r["repo"]["operations"]:
            if x.get("totalAmtAccepted") is not None:
                k = day(x["operationDate"])
                out[k] = out.get(k, 0.0) + float(x["totalAmtAccepted"]) / 1e6
    return out


JOBS = {"stable": stable, "exflow_btc": lambda n, o: exflow(n, "btc", o), "exflow_eth": lambda n, o: exflow(n, "eth", o), "dvol_btc": lambda n, o: dvol(n, "BTC", o),
        "dvol_eth": lambda n, o: dvol(n, "ETH", o), "cb_btc": lambda n, o: coinbase(n, "BTC-USD", o), "cb_eth": lambda n, o: coinbase(n, "ETH-USD", o),
        "bn_btc": lambda n, o: binance(n, "BTCUSDT", o), "bn_eth": lambda n, o: binance(n, "ETHUSDT", o), "fund_btc": lambda n, o: fund(n, "BTC", o),
        "fund_eth": lambda n, o: fund(n, "ETH", o), "tga": tga, "rrp": rrp}


def load(name: str) -> dict[int, float]:
    f = DIR / f"{name}.json"
    return {int(k): v for k, v in json.loads(f.read_text()).items()} if f.exists() else {}


async def update(max_age_h: float = 6.0) -> dict[str, str]:
    """Aggiorna ciò che è vecchio. Una fonte che non risponde lascia i dati di prima: l'agente vedrà da solo che sono vecchi."""
    DIR.mkdir(parents=True, exist_ok=True)
    msg = {}
    async with Net(6) as net:
        async def one(k):
            f = DIR / f"{k}.json"
            if f.exists() and time.time() - f.stat().st_mtime < max_age_h * 3600:
                return
            try:
                r = await asyncio.wait_for(JOBS[k](net, load(k)), 800)
                if not r:
                    raise ValueError("risposta vuota")
                tmp = f.with_suffix(".tmp")
                tmp.write_text(json.dumps(r))
                tmp.replace(f)
                msg[k] = f"{len(r)} giorni fino al {datetime.fromtimestamp(max(r) * D, timezone.utc):%Y-%m-%d}"
            except Exception as e:
                msg[k] = f"non aggiornata: {e!r}"[:160]
        await asyncio.gather(*(one(k) for k in JOBS))
    return msg


if __name__ == "__main__":
    t0 = time.time()
    for k, v in sorted(asyncio.run(update(0)).items()):
        print(f"{k:12s} {v}")
    print(f"{time.time() - t0:.0f}s")
