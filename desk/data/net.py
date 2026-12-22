"""HTTP asincrono con proxy esplicito, limite di concorrenza e retry con backoff.

aiohttp ignora HTTPS_PROXY per gli URL wss://, quindi il proxy viene sempre passato a mano.
"""
from __future__ import annotations

import asyncio
import os
import random
import ssl

import aiohttp

PROXY = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or None
UA = {"User-Agent": "Mozilla/5.0 (desk-research)"}


def ssl_ctx() -> ssl.SSLContext:
    return ssl.create_default_context(cafile=os.environ.get("SSL_CERT_FILE") or None)


class Net:
    def __init__(self, concurrency: int = 24, timeout: float = 30.0):
        self.sem = asyncio.Semaphore(concurrency)
        self.timeout = aiohttp.ClientTimeout(total=timeout)
        self.s: aiohttp.ClientSession | None = None

    async def __aenter__(self) -> Net:
        self.s = aiohttp.ClientSession(headers=UA, timeout=self.timeout,
                                       connector=aiohttp.TCPConnector(limit=0, ssl=ssl_ctx()))
        return self

    async def __aexit__(self, *exc) -> None:
        await self.s.close()

    async def raw(self, url: str, *, method: str = "GET", tries: int = 4, ok404: bool = False, **kw) -> bytes | None:
        last: Exception | None = None
        for k in range(tries):
            try:
                async with self.sem, self.s.request(method, url, proxy=PROXY, **kw) as r:
                    if r.status == 404 and ok404:
                        return None
                    if r.status in (429, 418, 500, 502, 503, 504):
                        raise aiohttp.ClientResponseError(r.request_info, (), status=r.status)
                    if r.status >= 400:                      # il corpo dice quasi sempre cosa non va: va mostrato
                        body = (await r.text(errors="replace"))[:300]
                        raise aiohttp.ClientResponseError(r.request_info, (), status=r.status, message=body)
                    return await r.read()
            except (TimeoutError, aiohttp.ClientError) as e:
                last = e
                if isinstance(e, aiohttp.ClientResponseError) and e.status in (400, 401, 403, 404, 451):
                    raise
                await asyncio.sleep(min(20, 0.6 * 2**k) * (0.7 + random.random() * 0.6))
        raise RuntimeError(f"{url}: {last!r}")

    async def json(self, url: str, **kw):
        import orjson
        b = await self.raw(url, **kw)
        return None if b is None else orjson.loads(b)
