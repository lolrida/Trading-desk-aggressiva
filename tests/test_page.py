"""La dashboard in un browser vero, contro un server di prova con dati finti: mai quella in funzione.

Servono Node e Playwright con il suo Chromium. Se mancano, queste prove si saltano dicendolo.
"""
import asyncio
import json
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest
from aiohttp import web

from desk.monitor import server

PROVE = ("pulita", "ostile", "stretta", "annullato", "rifiutato", "perso", "muto", "scollegata", "accettato")
EVIL = '<img src=x onerror="window.bucato=1"><script>window.bucato=1</script>'


class Quiet:
    """Niente rete e niente file: gli avvisi veri non c'entrano."""
    channels, chat = [], None

    def send(self, *a, **k): pass


def status(now: float) -> dict:
    s = {"name": "momentum", "stage": "PROBATION", "mult": 0.5, "n": 0, "t": 0.0, "pnl": -76.89, "unreal": -98.76, "fees": 40.46, "funding": 0.98, "rewards": 0.0,
         "turnover": 89_909.0, "fills": 85, "gross": 29_597.0, "disabled": None, "net_bps": -8.553, "evidence": EVIL}
    p = [{"strategy": "momentum", "instrument": i, "notional": 1_000.0, "unreal": 5.0} for i in ("BTC-USD-PERP.HYPERLIQUID", EVIL + ".POLYMARKET")]
    return {"name": "hyperliquid", "mode": "paper", "wall": now + 3600, "started": now, "equity": 74_996.16, "capital": 75_000.0, "day_pnl": -3.84, "peak": 75_357.7, "kill": None,
            "exposure": {"gross": 42_581.0, "heat": 1_308.0}, "strategies": [s], "positions": p, "orders": 5, "counts": {"orders": 9, "fills": 4, "rejects": 0}, "errors": 0,
            "latency_ms": 340, "feed": 0.1, "denials": {}, "journal": [{"ts": now, "kind": "signal", "strategy": "momentum", "reason": EVIL, "instrument": EVIL}]}


@pytest.fixture(scope="module")
def esiti(tmp_path_factory):
    node = shutil.which("node")
    if not node or subprocess.run([node, "-e", "require('playwright')"], capture_output=True).returncode:
        pytest.skip("servono Node e Playwright per provare la pagina in un browser")
    d = tmp_path_factory.mktemp("var")
    (d / "state").mkdir()
    (d / "journal").mkdir()
    (d / "state/status-hl.json").write_text(json.dumps(status(time.time())))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    with pytest.MonkeyPatch.context() as mp:
        for k, v in {"VAR": d, "STATE": d / "state", "HIST": d / "state/h.jsonl", "Alerts": Quiet}.items():
            mp.setattr(server, k, v)

        async def up():
            r = web.AppRunner(server.app(port))
            await r.setup()
            await web.TCPSite(r, "127.0.0.1", port).start()
            return r
        run = asyncio.run_coroutine_threadsafe(up(), loop).result(10)
        try:
            p = subprocess.run([node, str(Path(__file__).with_name("page.cjs")), f"http://127.0.0.1:{port}/", str(d)], capture_output=True, text=True, timeout=120)
        finally:
            asyncio.run_coroutine_threadsafe(run.cleanup(), loop).result(10)
            loop.call_soon_threadsafe(loop.stop)
    assert p.returncode == 0, p.stderr[-2000:]
    out = {x["nome"]: x["errore"] for x in map(json.loads, p.stdout.splitlines())}
    assert set(out) == set(PROVE)                            # nessuna prova sparisce in silenzio
    return out


@pytest.mark.parametrize("nome", PROVE)
def test_page(esiti, nome):
    assert esiti[nome] is None, esiti[nome]
