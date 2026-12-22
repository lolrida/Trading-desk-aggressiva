"""API info pubblica di Hyperliquid: candele, funding, metadati e fee per strumento."""
from __future__ import annotations

import asyncio
import time

import orjson

from .net import Net

URL = "https://api.hyperliquid.xyz/info"
TF_MS = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}


class Bucket:
    """Limite dell'exchange: 1200 punti al minuto per IP. Se ne usano al massimo 900, il resto serve al desk."""

    def __init__(self, per_min: float = 900.0) -> None:
        self.rate, self.cap, self.tok, self.t = per_min / 60, per_min / 6, per_min / 6, time.monotonic()
        self.lock = asyncio.Lock()

    async def take(self, w: float) -> None:
        async with self.lock:
            now = time.monotonic()
            self.tok = min(self.cap, self.tok + (now - self.t) * self.rate)
            self.t = now
            self.tok -= w
            if self.tok < 0:
                await asyncio.sleep(-self.tok / self.rate)


BUCKET = Bucket()


async def info(net: Net, weight: float = 20.0, **body):
    await BUCKET.take(weight)
    b = await net.raw(URL, method="POST", data=orjson.dumps(body), headers={"Content-Type": "application/json"})
    return orjson.loads(b)


async def every(fn, items: list, tries: int = 3, wait: float = 10.0) -> list:
    """Tutti o nessuno. Un paniere calcolato con una moneta in meno ha pesi diversi da quelli giudicati: meglio tenere quelli di prima."""
    out, left = {}, list(items)
    for k in range(tries):
        r = await asyncio.gather(*(fn(c) for c in left), return_exceptions=True)
        err = {c: x for c, x in zip(left, r) if isinstance(x, BaseException)}
        out |= {c: x for c, x in zip(left, r) if c not in err}
        left = list(err)
        if not left:
            return [out[c] for c in items]
        if k + 1 < tries:
            await asyncio.sleep(wait * (k + 1))
    raise RuntimeError(f"dati mancanti per {', '.join(map(str, left[:6]))} ({next(iter(err.values()))!r}): tengo i pesi di prima")


async def candles(net: Net, coin: str, tf: str, bars: int = 5000) -> list[dict]:
    """Ultime `bars` candele (il massimo conservato dall'API è 5000). Esclude quella ancora aperta."""
    now = int(time.time() * 1000)
    r = await info(net, 20 + bars / 60, type="candleSnapshot", req={"coin": coin, "interval": tf, "startTime": now - bars * TF_MS[tf], "endTime": now})
    return [x for x in r if x["T"] < now]


def closed(last: list[int], tf: str, now_ms: float) -> None:
    """Errore se per troppe monete manca la candela appena chiusa: meglio riprovare fra un minuto che decidere, senza dirlo, sui prezzi di prima."""
    want = int(now_ms) // TF_MS[tf] * TF_MS[tf] - TF_MS[tf]
    n = sum(t >= want for t in last)
    if n < 0.8 * len(last):
        raise SystemExit(f"candela appena chiusa presente solo per {n} monete su {len(last)}: riprovo fra poco")


async def funding(net: Net, coin: str, start_ms: int) -> list[tuple[int, float, float]]:
    """(ts, tasso orario, premio) dal timestamp indicato a oggi."""
    out: list = []
    while True:
        r = await info(net, 45, type="fundingHistory", coin=coin, startTime=start_ms)
        if not r:
            break
        out += [(x["time"], float(x["fundingRate"]), float(x["premium"])) for x in r]
        if len(r) < 500:
            break
        start_ms = r[-1]["time"] + 1
    return out


def fee_rates(meta: dict, *, taker: float = 4.5e-4, maker: float = 1.5e-4) -> tuple[float, float]:
    """Formula ufficiale delle fee per i perp HIP-3 (docs Hyperliquid, "Fee formula for developers")."""
    if "deployerFeeScale" not in meta:
        return taker, maker
    s = float(meta["deployerFeeScale"])
    k = (s + 1 if s < 1 else s * 2) * (0.1 if meta.get("growthMode") == "enabled" else 1.0)
    return taker * k, maker * k


async def markets(net: Net, dexes: tuple[str, ...] = ("", "xyz", "io", "para")) -> dict[str, dict]:
    """coin -> metadati, contesto di mercato e fee effettive."""
    out = {}
    for d in dexes:
        m, ctx = await info(net, type="metaAndAssetCtxs", **({"dex": d} if d else {}))
        for u, c in zip(m["universe"], ctx):
            if not u.get("isDelisted"):
                t, k = fee_rates(u)
                out[u["name"]] = {**u, **c, "taker": t, "maker": k, "dex": d}
    return out
