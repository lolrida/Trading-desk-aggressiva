"""Avvisi su Telegram e Discord. Senza chiavi restano nel file var/alerts.log: il desk funziona lo stesso.

Variabili: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, DISCORD_WEBHOOK_URL.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from ..core.env import dotenv

ROOT = Path(__file__).resolve().parents[2]
LOG = ROOT / "var/alerts.log"


def load_env(path: Path | None = None) -> None:
    """Legge dal file .env le sole chiavi degli avvisi, senza sovrascrivere ciò che è già nell'ambiente."""
    for k, v in dotenv(path, ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "DISCORD_WEBHOOK_URL")).items():
        os.environ.setdefault(k, v)


def _post(url: str, body: dict, timeout: float = 10) -> dict:
    r = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json", "User-Agent": "desk"})
    with urllib.request.urlopen(r, timeout=timeout) as x:
        b = x.read()
    return json.loads(b) if b else {}


class Alerts:
    def __init__(self) -> None:
        load_env()
        self.tg, self.chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
        self.dc = os.environ.get("DISCORD_WEBHOOK_URL")
        self.sent: dict[str, float] = {}

    @property
    def channels(self) -> list[str]:
        return [n for n, ok in (("telegram", self.tg and self.chat), ("discord", self.dc)) if ok]

    def send(self, text: str, level: str = "INFO", *, dedup: float = 60.0) -> None:
        """Non blocca chi chiama. Lo stesso testo non parte due volte entro `dedup` secondi."""
        now = time.time()
        if now - self.sent.get(text, 0) < dedup:
            return
        self.sent = {k: t for k, t in self.sent.items() if now - t < 3600}
        self.sent[text] = now
        self._log(f"[{level}] {text}")
        threading.Thread(target=self._deliver, args=(f"[{level}] {text}"[:1900],), daemon=True).start()

    def _log(self, line: str) -> None:
        try:
            LOG.parent.mkdir(parents=True, exist_ok=True)
            with LOG.open("a") as f:
                f.write(f"{time.strftime('%F %T', time.gmtime())}Z {line}\n")
        except OSError:                                   # a disco pieno l'avviso deve partire lo stesso
            pass

    def _deliver(self, text: str) -> None:
        jobs = []
        if self.tg and self.chat:
            jobs.append((f"https://api.telegram.org/bot{self.tg}/sendMessage", {"chat_id": self.chat, "text": text}))
        if self.dc:
            jobs.append((self.dc, {"content": text}))
        for url, body in jobs:
            for k in range(3):
                try:
                    _post(url, body)
                    break
                except (urllib.error.URLError, OSError, ValueError) as e:
                    # mai scrivere l'URL: contiene il token
                    if k == 2:
                        self._log(f"[ERRORE] consegna fallita: {type(e).__name__} {getattr(e, 'code', '')}")
                    time.sleep(2 ** k)

    def updates(self, offset: int) -> list[dict]:
        """Comandi ricevuti su Telegram, solo dalla chat autorizzata."""
        if not (self.tg and self.chat):
            return []
        r = _post(f"https://api.telegram.org/bot{self.tg}/getUpdates", {"offset": offset, "timeout": 20, "allowed_updates": ["message"]}, 30)
        return r.get("result", [])
