"""Cancello per il trading con denaro reale.

Il desk nasce in paper e ci resta. Per costruire un client di esecuzione reale devono valere
insieme tutte queste condizioni:
  1. una persona ha digitato la frase esatta su un terminale interattivo (`python -m desk go-live`);
  2. l'autorizzazione non è scaduta (24 ore) e vale solo per questa macchina;
  3. DESK_MODE=live nell'ambiente;
  4. il kill-switch non è scattato;
  5. almeno una strategia ha un edge CONFERMATO in paper.
"""
from __future__ import annotations

import os
import platform
import sys
import time
from pathlib import Path

import orjson

ROOT = Path(__file__).resolve().parents[2]
PHRASE = "autorizzo go live"
TOKEN = ROOT / "var/state/go_live.json"
TTL = 24 * 3600
SECRET_VARS = ("HYPERLIQUID_PK", "HYPERLIQUID_VAULT", "POLYMARKET_PK", "POLYMARKET_API_SECRET", "OKX_API_SECRET",
               "KRAKEN_API_SECRET", "OANDA_TOKEN_LIVE", "ALPACA_LIVE_SECRET_KEY")


class LiveNotAuthorized(RuntimeError):
    pass


def mode() -> str:
    return "live" if os.environ.get("DESK_MODE", "paper").strip().lower() == "live" else "paper"


def scrub_live_secrets() -> list[str]:
    """In paper le chiavi capaci di firmare ordini reali vengono tolte dal processo."""
    found = [k for k in SECRET_VARS if os.environ.get(k)]
    for k in found:
        os.environ.pop(k, None)
    return found


def authorize_interactive() -> None:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise LiveNotAuthorized("serve un terminale interattivo con una persona davanti")
    typed = input(f'Per operare con denaro reale scrivi esattamente "{PHRASE}": ')
    if typed != PHRASE:
        raise LiveNotAuthorized("frase errata: resto in paper")
    TOKEN.parent.mkdir(parents=True, exist_ok=True)
    TOKEN.write_bytes(orjson.dumps({"ts": time.time(), "host": platform.node(), "phrase": typed}))
    TOKEN.chmod(0o600)


def require_live(killed: bool, confirmed_strategies: list[str]) -> None:
    """Solleva LiveNotAuthorized se manca anche una sola condizione."""
    why = []
    if mode() != "live":
        why.append("DESK_MODE non è live")
    try:
        t = orjson.loads(TOKEN.read_bytes())
        if t.get("phrase") != PHRASE:
            why.append("frase di autorizzazione non valida")
        if not 0 <= time.time() - float(t.get("ts", 0)) < TTL:
            why.append("autorizzazione scaduta (24 ore)")
        if t.get("host") != platform.node():
            why.append("autorizzazione rilasciata su un'altra macchina")
    except (OSError, ValueError, TypeError):
        why.append("manca l'autorizzazione scritta")
    if killed:
        why.append("kill-switch scattato")
    if not confirmed_strategies:
        why.append("nessuna strategia con edge confermato in paper")
    if why:
        raise LiveNotAuthorized("; ".join(why))
