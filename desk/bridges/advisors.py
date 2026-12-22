"""TradingAgents e Vibe-Trading come consulenti: una domanda al giorno, un parere tipizzato in ombra, mai un ordine.

    python -m desk.bridges.advisors            # chi ha una chiave risponde, gli altri dicono cosa manca
    python -m desk.bridges.advisors --check    # solo installazione e chiavi

Girano come processi separati, con una cartella personale in var/bridges e con le sole variabili elencate qui: nessuna
chiave di borsa può arrivarci. Tutto ciò che possono restituire è un numero per moneta, che finisce nel registro dei pareri.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from ..core.env import dotenv
from ..data.hyperliquid import info
from ..data.net import Net
from ..swarm import book
from ..swarm.agents import View

ROOT = Path(__file__).resolve().parents[2]
HOME = ROOT / "var/bridges"
ASSETS = ("BTC", "ETH", "SOL")
LLM_KEYS = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "DEEPSEEK_API_KEY", "OPENROUTER_API_KEY")
PASS = ("PATH", "LANG", "LC_ALL", "TZ", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS", "NODE_USE_ENV_PROXY", "CURL_CA_BUNDLE")
ASK = ("Assess the 24-hour outlook of BTC, ETH and SOL perpetual futures as of {utc} UTC. Current prices: {px}. Use fresh market data, funding, news and positioning. "
       "Do not place any order. End your answer with one line of JSON and nothing after it, in exactly this form: "
       '{{"calls": [{{"asset": "BTC", "score": 0.0, "reason": "..."}}, {{"asset": "ETH", "score": 0.0, "reason": "..."}}, {{"asset": "SOL", "score": 0.0, "reason": "..."}}]}} '
       "where score goes from -1 (strongly bearish) to 1 (strongly bullish) and 0 means no edge after a 12 basis point round-trip cost.")


@dataclass(frozen=True)
class Advisor:
    name: str
    cmd: tuple[str, ...]               # la domanda si aggiunge in fondo
    tail: tuple[str, ...]
    keys: tuple[str, ...]              # ne basta una
    env: tuple[tuple[str, str], ...]
    timeout: float


ADVISORS = [
    Advisor("tradingagents", (str(ROOT / "envs/tradingagents/node_modules/.bin/tradingagents"), "--limit", "question.time=12m", "-p"), ("--json",), ("TAURIC_API_KEY", *LLM_KEYS),
            (("TRADINGAGENTS_SYNC", "off"), ("TRADINGAGENTS_NO_UPDATE_CHECK", "1")), 900),
    Advisor("vibe_trading", (str(ROOT / "envs/vibe/bin/vibe-trading"), "run", "--no-rich", "--max-iter", "25", "-p"), (), LLM_KEYS, (), 900),
]


def env_for(a: Advisor, e: dict[str, str]) -> dict[str, str]:
    """Solo rete, chiavi dei modelli e impostazioni dello strumento. HOME è una cartella sua."""
    h = HOME / a.name
    h.mkdir(parents=True, exist_ok=True)
    out = {k: os.environ[k] for k in PASS if k in os.environ}
    out |= {k: e[k] for k in {*a.keys, "TRADINGAGENTS_MODEL"} if k in e} | dict(a.env) | {"HOME": str(h), "TRADINGAGENTS_HOME": str(h / "tauric")}
    return out


def parse(text: str) -> list[dict]:
    """Ultimo oggetto JSON con `calls`, anche se è dentro una riga di eventi. Tutto il resto si ignora."""
    t = text.replace('\\"', '"')
    for m in reversed(list(re.finditer(r'\{\s*"calls"\s*:\s*\[', t))):
        try:
            x, _ = json.JSONDecoder(strict=False).raw_decode(t[m.start():])
        except ValueError:
            continue
        out = []
        for c in x["calls"]:
            try:
                s = float(c["score"])
            except (KeyError, TypeError, ValueError):
                continue
            if c.get("asset") in ASSETS and s == s:
                out.append({"asset": c["asset"], "score": max(-1.0, min(1.0, s)), "reason": str(c.get("reason", ""))[:300]})
        return out
    return []


def consult(a: Advisor, px: dict[str, float], e: dict[str, str]) -> tuple[list[View], str]:
    if not Path(a.cmd[0]).exists():
        return [], "non installato: scripts/setup_envs.sh"
    if not any(k in e for k in a.keys):
        return [], f"pronto, manca una chiave nel file .env: {' o '.join(a.keys[:2])}"
    now = time.time()
    q = ASK.format(utc=time.strftime("%F %H:%M", time.gmtime(now)), px=", ".join(f"{k} {v:g}" for k, v in px.items()))
    try:
        r = subprocess.run([*a.cmd, q, *a.tail], cwd=HOME / a.name, env=env_for(a, e), capture_output=True, text=True, timeout=a.timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return [], f"nessuna risposta in {a.timeout / 60:.0f} minuti"
    calls = parse(r.stdout)
    t = time.time()                                                # il prezzo di partenza è quello di quando il parere arriva
    if not calls:
        return [], f"codice {r.returncode}, nessun parere leggibile: {(r.stderr or r.stdout).strip()[-200:]}"
    return [View(a.name, c["asset"], round(c["score"], 3), 24.0, c["reason"], t, px[c["asset"]]) for c in calls if c["asset"] in px and abs(c["score"]) >= 0.05], "ok"


async def mids() -> dict[str, float]:
    async with Net(1) as net:
        return {k: float(v) for k, v in (await info(net, 2, type="allMids")).items() if k in ASSETS}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    e = dotenv()
    px = {} if a.check else asyncio.run(mids())
    msg = []
    for x in ADVISORS:
        (HOME / x.name).mkdir(parents=True, exist_ok=True)
        if a.check:
            r = subprocess.run([x.cmd[0], "--version"], env=env_for(x, {}), cwd=HOME / x.name, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
            has = any(k in e for k in x.keys)
            msg.append(f"{x.name} {(r.stdout or r.stderr).strip().splitlines()[-1][:60] if (r.stdout or r.stderr).strip() else r.returncode}: {'chiave presente' if has else 'manca la chiave'}")
            continue
        v, why = consult(x, px, e)
        if v:
            now = asyncio.run(mids())                               # prezzo aggiornato dopo minuti di ragionamento
            for y in v:
                y.px = now.get(y.asset, y.px)
            book.record(v)
        msg.append(f"{x.name}: {why}" + (f", {len(v)} pareri" if v else ""))
    print("; ".join(msg))


if __name__ == "__main__":
    main()
