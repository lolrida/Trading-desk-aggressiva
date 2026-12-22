"""Avvisi su Telegram, Discord e sull'app del telefono. Senza chiavi restano nel file var/alerts.log: il desk funziona lo stesso.

Variabili: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, DISCORD_WEBHOOK_URL, DESK_CLOUD_SECRET.
"""
from __future__ import annotations

import contextlib
import hashlib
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
PHONES = ROOT / "var/state/phones.json"                      # i dispositivi abbinati: lo scrive desk.monitor.phone, lo legge chiunque debba avvisare
TITLES = {"KILL": "Kill-switch", "ERRORE": "Errore nel desk", "ATTENZIONE": "Attenzione"}


def load_env(path: Path | None = None) -> None:
    """Legge dal file .env le sole chiavi degli avvisi, senza sovrascrivere ciò che è già nell'ambiente."""
    for k, v in dotenv(path, ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "DISCORD_WEBHOOK_URL", "DESK_CLOUD_SECRET", "DESK_APP_URL", "DESK_PUSH_CONTACT")).items():
        os.environ.setdefault(k, v)


def _post(url: str, body: dict, timeout: float = 10) -> dict:
    r = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json", "User-Agent": "desk"})
    with urllib.request.urlopen(r, timeout=timeout) as x:
        b = x.read()
    return json.loads(b) if b else {}


def phones(topic: str = "") -> list[dict]:
    """I dispositivi con le notifiche accese, e che vogliono sapere di quel tema."""
    try:
        return [p for p in json.loads(PHONES.read_text()) if p["sub"] and (not topic or p["prefs"].get(topic, True))]
    except (OSError, ValueError, KeyError):
        return []


def mark(p: dict) -> str:
    """L'impronta dell'indirizzo a cui si scrive a quel dispositivo. Cambia quando il telefono se ne fa dare uno nuovo."""
    return hashlib.sha256(p["sub"]["endpoint"].encode()).hexdigest()[:24]


def expired() -> set[str]:
    """Gli indirizzi scaduti segnalati dagli altri processi dall'ultima volta che lo si è chiesto."""
    f, t = PHONES.with_name("phones-expired"), PHONES.with_name("phones-expired.read")
    try:
        os.replace(f, t)                                     # chi scrive adesso ne comincia uno nuovo: non si perde niente
        return set(t.read_text().split())
    except OSError:
        return set()


def unread(since: float) -> int:
    """Quanti avvisi importanti sono arrivati da quando l'app è stata guardata l'ultima volta: è il numero sull'icona."""
    n = 0
    try:
        with LOG.open("rb") as f:
            f.seek(max(0, f.seek(0, 2) - 60_000))
            for s in f.read().decode(errors="replace").splitlines():
                if s[20:21] == " " and s[21:28].startswith(("[KILL]", "[ERRORE", "[ATTENZ")) and s[:19] >= time.strftime("%F %T", time.gmtime(since)):
                    n += 1
    except OSError:
        pass
    return n


class Alerts:
    def __init__(self) -> None:
        load_env()
        self.tg, self.chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
        self.dc, self.secret = os.environ.get("DISCORD_WEBHOOK_URL"), os.environ.get("DESK_CLOUD_SECRET")
        self.sent: dict[str, float] = {}
        self.gone: set[str] = set()                           # indirizzi che il servizio di notifiche non riconosce più

    @property
    def channels(self) -> list[str]:
        return [n for n, ok in (("telegram", self.tg and self.chat), ("discord", self.dc), ("telefono", self.secret and phones())) if ok]

    def send(self, text: str, level: str = "INFO", *, dedup: float = 60.0, topic: str = "", title: str = "", short: str = "", wide: bool = True) -> None:
        """Non blocca chi chiama. Lo stesso testo non parte due volte entro `dedup` secondi.

        `topic` è uno dei temi di names.TOPICS: ogni telefono sceglie quali ricevere. Senza, suona tutto ciò che non è un semplice INFO.
        `title` e `short` sono come lo dice il telefono. Con `wide=False` l'avviso va solo ai telefoni."""
        now = time.time()
        if now - self.sent.get(text, 0) < dedup:
            return
        self.sent = {k: t for k, t in self.sent.items() if now - t < 3600}
        self.sent[text] = now
        self._log(f"[{level}] {text if wide or not title else f'{title}. {text}'}")
        topic = topic or ("servizio" if level == "INFO" else "emergenze")
        threading.Thread(target=self._deliver, args=(f"[{level}] {text}"[:1900] if wide else "", topic, title or TITLES.get(level, "Trading desk"), short or text, level), daemon=True).start()

    def _log(self, line: str) -> None:
        try:
            LOG.parent.mkdir(parents=True, exist_ok=True)
            with LOG.open("a") as f:
                f.write(f"{time.strftime('%F %T', time.gmtime())}Z {line}\n")
        except OSError:                                   # a disco pieno l'avviso deve partire lo stesso
            pass

    def _deliver(self, text: str, topic: str = "servizio", title: str = "", body: str = "", level: str = "INFO") -> None:
        jobs = [(self._phone, (p, topic, title, body, level)) for p in (phones(topic) if self.secret and topic != "servizio" else []) if mark(p) not in self.gone]
        if text and self.tg and self.chat:
            jobs.append((_post, (f"https://api.telegram.org/bot{self.tg}/sendMessage", {"chat_id": self.chat, "text": text})))
        if text and self.dc:
            jobs.append((_post, (self.dc, {"content": text})))
        for job, args in jobs:
            self._try(job, args)

    def to(self, p: dict, title: str, text: str) -> threading.Thread:
        """Una notifica a un solo dispositivo, senza passare dalle sue scelte: è la prova che ha chiesto lui."""
        t = threading.Thread(target=self._try, args=(self._phone, (p, "prova", title, text, "INFO")), daemon=True)
        t.start()
        return t

    def _try(self, job, args: tuple) -> None:
        for k in range(3):
            try:
                job(*args)
                break
            except (urllib.error.URLError, OSError, ValueError, KeyError) as e:
                # mai scrivere l'URL: contiene il token
                if k == 2:
                    self._log(f"[ERRORE] consegna fallita: {type(e).__name__} {getattr(e, 'code', '')}")
                time.sleep(2 ** k)

    def _phone(self, p: dict, topic: str, title: str, body: str, level: str) -> None:
        from . import push                                    # solo chi ha un telefono abbinato ha bisogno della cifratura
        text = push.message(title, body[:1].upper() + body[1:], app("avvisi"), badge=0 if level == "INFO" else max(1, unread(p.get("seen", 0))), silent=topic == "rapporto")
        s = push.deliver(push.request(p["sub"], text, push.key(self.secret), time.time(), urgent=level != "INFO"))
        if s in (404, 410):
            self.gone.add(mark(p))                             # qui non si insiste; il collegamento con il telefono lo dice al ponte
            with contextlib.suppress(OSError), PHONES.with_name("phones-expired").open("a") as f:
                f.write(mark(p) + "\n")
        elif s >= 300:
            raise OSError(f"il servizio di notifiche ha risposto {s}")

    def updates(self, offset: int) -> list[dict]:
        """Comandi ricevuti su Telegram, solo dalla chat autorizzata."""
        if not (self.tg and self.chat):
            return []
        r = _post(f"https://api.telegram.org/bot{self.tg}/getUpdates", {"offset": offset, "timeout": 20, "allowed_updates": ["message"]}, 30)
        return r.get("result", [])


def app(page: str = "") -> str:
    """L'indirizzo dell'app, e la pagina da aprire quando si tocca una notifica."""
    return (os.environ.get("DESK_APP_URL") or "https://lolrida.github.io/Trading-desk-aggressiva/") + (f"#{page}" if page else "")
