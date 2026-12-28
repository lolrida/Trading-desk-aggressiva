"""Controllore indipendente dai nodi: se uno tace o supera i limiti, blocca tutto anche da fuori.

Legge solo i file var/state/status-*.json e ricalcola i limiti per conto suo, nodo per nodo e sul totale.
Non condivide memoria né processo con chi fa trading.
"""
from __future__ import annotations

import os
import shutil
import signal
import time
from pathlib import Path

import orjson

from ..core.killswitch import KillSwitch
from ..core.limits import DESK_LIMITS as D
from .alerts import Alerts

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / "var/state"
MUTE = 45.0          # oltre, con posizioni aperte, scatta il blocco
LATE = 30.0          # dopo un kill, oltre questi secondi con posizioni ancora aperte si avvisa
HUNG = 90.0          # oltre, il processo si considera bloccato e si termina: il supervisore lo riavvia
BLIND = 120.0        # oltre, un nodo senza prezzi si mostra come tale
DARK = 300.0         # oltre, si avvisa


def check(s: dict, now: float) -> tuple[str, str] | None:
    """(codice, motivo) se il desk va fermato."""
    age, n = now - s["wall"], len(s["positions"])
    if n and age > MUTE:
        return "NODE_SILENT", f"nodo muto da {age:.0f}s con {n} posizioni aperte"
    E, day0 = s["equity"], s["equity"] - s["day_pnl"]
    if day0 - E > 1.1 * D.max_daily_loss * day0:
        return "WATCHDOG_DAILY_LOSS", f"perdita di giornata {(day0 - E) / day0:.2%} e il nodo non si è fermato"
    if s["peak"] - s.get("covered", E) > 1.1 * D.max_drawdown * s["peak"]:
        return "WATCHDOG_DRAWDOWN", f"drawdown {(s['peak'] - s.get('covered', E)) / s['peak']:.2%} e il nodo non si è fermato"
    if s["exposure"]["gross"] > 1.3 * D.max_gross_leverage * E:
        return "WATCHDOG_LEVERAGE", f"leva lorda {s['exposure']['gross'] / E:.1f}x"
    return None


def blind(s: dict) -> float:
    """Secondi senza prezzi, o 0 se è tutto normale. Un nodo può essere vivo e non ricevere niente; a borsa chiusa invece il silenzio è giusto."""
    f = s.get("feed", 0.0)
    return f if f > BLIND and (s.get("venue") or {}).get("open", True) else 0.0


def dark(ss: list[dict], now: float, told: dict[str, float]) -> list[tuple[str, str]]:
    """(livello, testo) sui nodi senza prezzi: un avviso dopo 5 minuti, poi uno l'ora, e uno quando i prezzi tornano."""
    out = []
    for s in ss:
        b, n = blind(s), s["name"]
        if b > DARK and (n not in told or now - told[n] > 3600):
            told[n] = now
            out.append(("ATTENZIONE", f"{n}: nessun prezzo da {b / 60:.0f} minuti. O il sito non si raggiunge da questo server, o non c'è nessun mercato da seguire"))
        elif not b and told.pop(n, None):
            out.append(("INFO", f"{n}: i prezzi sono tornati"))
    return out


def absence(ss: list[dict], boot: float) -> tuple[str, str] | None:
    """(livello, testo) se il desk riparte dopo essere rimasto fermo con posizioni aperte. Un riavvio di pochi minuti non fa notizia."""
    held = [s for s in ss if s["positions"]]
    last = max((s["wall"] for s in held), default=boot)
    if boot - last < DARK:
        return None
    m, n = round((boot - last) / 60), sum(len(s["positions"]) for s in held)
    since = time.strftime("%d/%m alle %H:%M", time.gmtime(last))
    return "ATTENZIONE", f"il desk è rimasto fermo {f'{m // 60} ore e {m % 60} minuti' if m >= 60 else f'{m} minuti'}, dal {since} UTC, " \
        f"con {n} posizioni aperte: in quel tempo stop e kill-switch non potevano agire"


def total(ss: list[dict]) -> tuple[str, str] | None:
    """La stessa verifica sulla somma dei nodi: due perdite medie insieme possono essere una perdita grande."""
    E, day0 = sum(s["equity"] for s in ss), sum(s["equity"] - s["day_pnl"] for s in ss)
    if day0 and day0 - E > D.max_daily_loss * day0:
        return "TOTAL_DAILY_LOSS", f"perdita di giornata sull'intero desk {(day0 - E) / day0:.2%}"
    return None


def read(boot: float, now: float) -> list[dict]:
    out = []
    for f in sorted(STATE.glob("status-*.json")):
        try:
            s = orjson.loads(f.read_bytes())
        except (OSError, orjson.JSONDecodeError):
            continue
        s["file"] = f.name
        if s["wall"] < boot - 5 and now - boot < 60:
            continue                                     # stato di una sessione precedente: si dà al nodo il tempo di partire
        out.append(s)
    return out


def disk(free: float) -> tuple[str, str] | None:
    """(livello, testo) se il disco sta finendo. Senza spazio non si salva più lo stato: a quel punto operare è un rischio."""
    if free < 0.3e9:
        return "KILL", f"restano {free / 1e6:.0f} MB sul disco: lo stato non si potrebbe più salvare"
    if free < 2e9:
        return "ATTENZIONE", f"restano {free / 1e9:.1f} GB sul disco"
    return None


def crumb(p: dict) -> bool:
    """Un resto troppo piccolo perché la borsa lo faccia chiudere: non è un rischio e non merita un allarme."""
    worth = abs(p.get("notional", 1e9)) or abs(p.get("qty", 0.0) * p.get("avg", 0.0))      # senza prezzo il nozionale è zero: vale quanto è costata
    return worth < (D.min_order_usd if p.get("instrument", "").endswith("HYPERLIQUID") else 1.0)


class AfterKill:
    """Dopo un kill controlla che le posizioni si chiudano davvero, e avvisa se non succede."""

    def __init__(self) -> None:
        self.ts, self.told, self.done = 0.0, 0.0, True

    def step(self, ss: list[dict], ts: float, now: float) -> tuple[str, str] | None:
        """(livello, testo) da mandare, o niente. `ts` è l'ora del kill."""
        if ts != self.ts:
            self.ts, self.told, self.done = ts, 0.0, False
        ss = [s for s in ss if s["wall"] >= ts + 2 or s["positions"]]            # un nodo spento senza posizioni non conta, uno muto con posizioni sì
        if self.done or now - ts < 5 or now - ts < LATE and any(s["wall"] < ts + 2 for s in ss):    # stati scritti prima delle chiusure
            return None
        left = {s["name"]: [p["instrument"].split(".")[0][:48] for p in s["positions"] if not crumb(p)] for s in ss}
        left = {n: x for n, x in left.items() if x}
        if not left:
            self.done = True
            small = sum(len(s["positions"]) for s in ss)
            return "INFO", f"tutto chiuso entro {now - ts:.0f} secondi dal kill" + (f", tranne {small} resti sotto i 10 dollari che la borsa non fa chiudere" if small else "")
        if now - ts > LATE and now - self.told > 300:
            self.told = now
            return "ATTENZIONE", f"a {now - ts:.0f} secondi dal kill restano aperte: " + "; ".join(f"{n}: {', '.join(x[:6])}" for n, x in left.items()) + \
                ". Le azioni si vendono solo a borsa aperta: per il resto controlla a mano"
        return None


def main() -> None:
    al, after, killed, warned = Alerts(), AfterKill(), None, 0.0
    boot = time.time()
    cool: dict[str, float] = {}
    told: dict[str, float] = {}
    looked = 0.0
    al.send(f"watchdog in funzione, canali: {', '.join(al.channels) or 'solo file var/alerts.log'}")
    if m := absence(read(0.0, boot), boot):                  # gli stati lasciati dalla sessione di prima, letti prima che i nodi li riscrivano
        al.send(m[1], m[0], topic="servizio")                # al telefono lo dice desk.monitor.phone, che sa se il silenzio si è notato
    while True:
        time.sleep(2)
        now = time.time()
        ss = read(boot, now)
        if not ss:
            if now - boot > 120 and now - warned > 600:
                warned = now
                al.send("nessun nodo ha prodotto uno stato", "ATTENZIONE")
            continue
        ks = KillSwitch(ROOT / "var")
        if ks.tripped:
            if killed != ks.info.get("ts"):
                killed = ks.info.get("ts")
                al.send(f"KILL-SWITCH: {ks.info.get('code')}: {ks.info.get('detail')}", "KILL", title="Kill-switch scattato", short=str(ks.info.get("detail")))
            if m := after.step(ss, ks.info.get("ts") or now, now):
                al.send(m[1], m[0], topic="emergenze", title="Tutto chiuso" if m[0] == "INFO" else "Posizioni ancora aperte")
        else:
            full = disk(shutil.disk_usage(ROOT / "var").free)
            if full and full[0] != "KILL" and now - looked > 3600:
                looked = now
                al.send(full[1], full[0])
            why = next((w for w in (check(s, now) for s in ss) if w), None) or total(ss) or (("DISK_FULL", full[1]) if full and full[0] == "KILL" else None)
            if why:
                ks.trip(*why)
        for lv, text in dark(ss, now, told):
            al.send(text, lv, topic="emergenze", title="Prezzi tornati" if lv == "INFO" else "Un mercato è senza prezzi")
        for s in ss:
            if now - s["wall"] > HUNG and s.get("pid") and now - cool.get(s["file"], 0) > 60:
                cool[s["file"]] = now
                try:
                    cmd = Path(f"/proc/{s['pid']}/cmdline").read_bytes()
                    if b"desk." not in cmd:              # quel numero ora è di un altro programma
                        continue
                    os.kill(s["pid"], signal.SIGKILL)
                    al.send(f"{s.get('name')} bloccato da {now - s['wall']:.0f}s: terminato, il supervisore lo riavvia", "ATTENZIONE")
                except (OSError, ProcessLookupError):
                    pass


if __name__ == "__main__":
    main()
