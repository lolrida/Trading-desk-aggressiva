"""Classi, cluster di rischio e fee per strumento, a partire da config/universe.yaml."""
from __future__ import annotations

import functools
import json
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
# valuta quotata contro il dollaro: comprare EUR è vendere dollari, comprare JPY (cioè USDJPY) è comprarli
FX_CLUSTER = {"EUR": "-usd", "GBP": "-usd", "AUD": "-usd", "JPY": "usd", "CAD": "usd", "CHF": "usd"}
INDEX = {"SP500", "XYZ100", "US500", "USTECH", "NDX", "SPX", "EWY", "JP225", "KR200", "SMALL2000"}
COMMODITY = {"GOLD", "SILVER", "CL", "BRENTOIL", "COPPER", "NATGAS", "PLATINUM", "PALLADIUM", "WTI", "BRENT"}


def iid(coin: str) -> str:
    return coin if "." in coin else f"{coin}-USD-PERP.HYPERLIQUID"


def coin(i: str) -> str:
    return i.split("-USD-PERP")[0]


@functools.lru_cache
def config() -> dict:
    return yaml.safe_load((ROOT / "config/universe.yaml").read_text())


@functools.lru_cache(4096)
def classify(c: str) -> tuple[str, str]:
    """(classe, cluster). La classe decide quali limiti hard-coded si applicano."""
    for cls, xs in config()["hyperliquid"].items():
        if c in xs:
            return cls, FX_CLUSTER.get(c.split(":")[-1], "") if cls == "fx" else ""
    b = c.split(":")[-1]
    if ":" not in c:
        return "crypto", ""
    if b in FX_CLUSTER:
        return "fx", FX_CLUSTER[b]
    if b in INDEX:
        return "index", ""
    if b in COMMODITY:
        return "commodity", ""
    return "equity", ""


def fee_table() -> dict[str, tuple[float, float]]:
    """strumento -> (taker, maker), dall'ultima lettura dell'API ufficiale (var/signals/fees.json)."""
    f = ROOT / "var/signals/fees.json"
    return {iid(k): (v[0], v[1]) for k, v in json.loads(f.read_text()).items()}


def refresh_fees(read, f: Path = ROOT / "var/signals/fees.json", max_age: float = 7 * 86400) -> bool:
    """Commissioni ufficiali aggiornate. Se l'exchange non risponde si riparte con la tabella salvata: un riavvio non può dipendere da questo."""
    try:
        read()
        return True
    except Exception as e:
        age = time.time() - f.stat().st_mtime if f.exists() else float("inf")
        if age > max_age:
            raise
        print(f"commissioni non aggiornate ({type(e).__name__}): uso quelle salvate {age / 3600:.0f} ore fa", flush=True)
        return False
