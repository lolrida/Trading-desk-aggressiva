"""Dashboard, storico, avvisi e comandi Telegram. Legge i file di stato: non tocca i nodi, se cade non succede nulla.

    python -m desk.monitor.server [--port 8787]

Ascolta solo su 127.0.0.1. L'unico comando possibile dal web è fermare tutto: il riarmo si fa da terminale.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import os
import re
import sqlite3
import time
import traceback
from collections import deque
from pathlib import Path

import orjson
from aiohttp import web

from ..core.journal import Tail
from ..core.limits import DESK_LIMITS as D
from ..research.archive import stages
from . import markets, names
from .alerts import Alerts
from .watchdog import blind, crumb

ROOT = Path(__file__).resolve().parents[2]
VAR = ROOT / "var"
STATE = VAR / "state"
HIST = STATE / "history.jsonl"
SHOW = 30                                                # giorni di cui l'app mostra il guadagno
PAGE = Path(__file__).with_name("page.html")
LOUD = {                                                 # evento del journal: (livello, tema, titolo sul telefono). Del kill il telefono lo sa già dal controllore: una volta basta
    "KILL": ("KILL", "servizio", ""), "error": ("ERRORE", "emergenze", "Errore nel desk"), "reject": ("ERRORE", "emergenze", "Ordine rifiutato"),
    "strategy_stop": ("ATTENZIONE", "strategie", "{}: ferma"), "allocator": ("INFO", "strategie", "{}: cambia la taglia"),
    "income": ("INFO", "operazioni", "Premio incassato"), "resume": ("INFO", "servizio", "")}


def nodes() -> list[dict]:
    out = []
    for f in sorted(STATE.glob("status-*.json")):
        try:
            out.append(orjson.loads(f.read_bytes()))
        except (OSError, orjson.JSONDecodeError):
            pass
    return out


def read(p: Path):
    try:
        return orjson.loads(p.read_bytes())
    except (OSError, orjson.JSONDecodeError):
        return None


def asked() -> float | None:
    """Quando è stato chiesto il blocco, se qualcuno l'ha chiesto."""
    try:
        return (VAR / "KILL").stat().st_mtime
    except OSError:
        return None


def csp(html: bytes) -> str:
    """La pagina può eseguire solo il proprio script, riconosciuto dall'impronta: uno infilato da fuori non parte."""
    h = " ".join(f"'sha256-{base64.b64encode(hashlib.sha256(x).digest()).decode()}'" for x in re.findall(rb"<script>(.*?)</script>", html, re.S))
    return "default-src 'none'; connect-src 'self'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; script-src " + (h or "'none'")


def merged(ns: list[dict]) -> list[dict]:
    """Una riga per strategia: chi ha una gamba in ogni nodo si guarda intero."""
    out: dict[str, dict] = {}
    for n in sorted(ns, key=lambda n: n["name"] != "hyperliquid"):
        for s in n["strategies"]:
            a = out.setdefault(s["name"], dict(s, node=n["name"]))
            if a["node"] != n["name"]:
                a.update({k: round(a[k] + s[k], 2) for k in ("pnl", "unreal", "fees", "funding", "rewards", "turnover", "fills", "gross")})
                a["net_bps"] = round(1e4 * a["pnl"] / a["turnover"], 3) if a["turnover"] else None
    return list(out.values())


def held(ns: list[dict]) -> list[dict]:
    """Gli investimenti aperti, dal più grande. Senza le briciole che la borsa non fa chiudere: contarle fa credere che dopo un blocco resti qualcosa."""
    return sorted((dict(p, node=n["name"]) for n in ns for p in n["positions"] if not crumb(p)), key=lambda p: -abs(p["notional"]))


def limits(ns: list[dict]) -> list[list]:
    """Quanto è vicino ogni limite, nel nodo più esposto: ognuno risponde del suo capitale, e se si ferma uno si fermano tutti."""
    def day(xs):
        return max(0.0, -sum(n["day_pnl"] for n in xs)) / max(sum(n["equity"] - n["day_pnl"] for n in xs), 1.0)

    def worst(f):
        return max((f(n) for n in ns), default=0.0)
    return [["Perdita di giornata", max(worst(lambda n: day([n])), day(ns)), D.max_daily_loss, "%"],
            ["Calo dal massimo", worst(lambda n: max(0.0, n["peak"] - n.get("covered", n["equity"])) / max(n["peak"], 1.0)), D.max_drawdown, "%"],
            ["Rischio agli stop", worst(lambda n: n["exposure"]["heat"] / max(n["equity"], 1.0)), D.max_heat, "%"],
            ["Leva lorda", worst(lambda n: n["exposure"]["gross"] / max(n["equity"], 1.0)), D.max_gross_leverage, "x"]]


def daily(h, now: float, strategies: list[dict]) -> str | None:
    """Il giorno UTC appena chiuso, al netto dei costi. Si legge dalla storia: a quest'ora i contatori di giornata sono già ripartiti da zero."""
    t1 = now // 86400 * 86400
    end = next((r for r in reversed(h) if r[0] < t1), None)
    if end is None or end[0] < t1 - 86400:
        return None                                      # ieri il desk era spento
    was = next((r for r in reversed(h) if r[0] < t1 - 86400), [0.0, end[2], end[2], {}])      # primo giorno: si parte dal capitale
    d = {k: v - was[3].get(k, 0.0) for k, v in end[3].items()}
    tot, all_ = sum(d.values()), sum(end[3].values())
    usd, pct = names.usd, names.pct
    t = [f"Rapporto del {time.strftime('%d/%m', time.gmtime(t1 - 1))} (paper, al netto dei costi)",
         f"Giornata {usd(tot, 2, True)} ({pct(tot / (end[2] + all_ - tot))}), da inizio {usd(all_, 2, True)} ({pct(all_ / end[2])})"]
    st = {s["name"]: s for s in strategies}
    for k, v in sorted(d.items(), key=lambda x: -x[1]):
        if abs(v) >= 0.005:
            t.append(f"• {names.strategy(k)}: {usd(v, 2, True)}" + (f", {names.STAGES.get(st[k]['stage'], st[k]['stage']).lower()}, taglia {st[k]['mult']:.2f}x".replace(".", ",") if k in st else ""))
    return "\n".join(t)


class Monitor:
    def __init__(self) -> None:
        self.al = Alerts()
        self.h: deque = deque(maxlen=60_000)             # (ts, equity, capitale, {strategia: P&L})
        self.follow: Tail | None = None
        self.off = 0                                     # primo messaggio Telegram ancora da leggere
        self.factory: dict = {}
        if HIST.exists():
            for line in HIST.read_bytes().splitlines()[-60_000:]:
                try:
                    self.h.append(orjson.loads(line))
                except orjson.JSONDecodeError:
                    pass
        old = read(STATE / "days.json") or {"cut": len(self.h) == self.h.maxlen, "ends": {}}
        self.cut: bool = old["cut"]                      # della storia manca l'inizio: il primo giorno che si vede serve solo da punto di partenza
        self.ends: dict[int, list] = {int(d): x for d, x in old["ends"].items()} | {int(r[0] // 86400): [r[0], r[3]] for r in self.h}

    # ------------------------------------------------------------------ dati
    def close(self, rec: list) -> None:
        """L'ultima riga di un giorno UTC è la sua chiusura. Quando ne comincia uno nuovo quelle di prima si salvano: la storia fitta copre solo dieci giorni."""
        d = int(rec[0] // 86400)
        if self.ends and d not in self.ends:
            f = STATE / "days.json"
            f.with_suffix(".tmp").write_text(json.dumps({"cut": self.cut, "ends": self.ends}))
            os.replace(f.with_suffix(".tmp"), f)
        self.ends[d] = [rec[0], rec[3]]

    def gains(self) -> list[list]:
        """[inizio del giorno UTC, guadagno, {strategia: guadagno}], dal più vecchio a oggi. Quello che è cambiato a desk spento va al giorno in cui è tornato."""
        out, was = [], {}
        for d, (_, pnl) in sorted(self.ends.items()):
            g = {k: round(v - was.get(k, 0.0), 2) for k, v in pnl.items()}
            out.append([d * 86400, round(sum(g.values()), 2), g])
            was |= pnl
        return out[self.cut:][-SHOW:]

    def state(self) -> dict:
        now, ns = time.time(), nodes()
        E, C, day = (sum(n[k] for n in ns) for k in ("equity", "capital", "day_pnl"))
        kill = next((n["kill"] for n in ns if n["kill"]), None)
        if kill is None and (VAR / "killed.json").exists():
            try:
                kill = orjson.loads((VAR / "killed.json").read_bytes())
            except (OSError, orjson.JSONDecodeError):
                kill = {"code": "?", "detail": "stato illeggibile"}
        j = sorted((dict(e, node=n["name"]) for n in ns for e in n["journal"]), key=lambda e: -e["ts"])[:400]
        try:
            sv = orjson.loads((STATE / "services.json").read_bytes())
        except (OSError, orjson.JSONDecodeError):
            sv = None
        ps = held(ns)
        seen = {str(x.get("instrument") or "") for x in (*ps, *j)}
        return {"ts": now, "names": {i: names.instrument(i) for i in seen if markets.find(i)}, "equity": E, "capital": C, "day_pnl": day, "kill": kill, "asked": asked(),
                "limits": limits(ns),
                "nodes": [{"name": n["name"], "mode": n["mode"], "age": now - n["wall"], "equity": n["equity"], "errors": n["errors"], "latency_ms": n["latency_ms"], "blind": blind(n),
                           "orders": n["orders"], "counts": n["counts"], "started": n["started"], "denials": n["denials"]} for n in ns],
                "strategies": merged(ns),
                "positions": ps,
                "rewards": next((n["rewards"] for n in ns if n.get("rewards")), None), "journal": j, "services": sv, "factory": self.factory, "channels": self.al.channels,
                "swarm": read(STATE / "swarm.json"), "ideas": read(ROOT / "config/ricerca.json")}

    async def keep(self, name: str, task) -> None:
        """Un compito che inciampa riparte: altrimenti gli avvisi, o il comando /kill da Telegram, resterebbero fermi in silenzio fino al riavvio."""
        while True:
            try:
                await task()
            except Exception as e:                       # mai il testo dell'errore: può contenere il token
                at = traceback.extract_tb(e.__traceback__)[-1]
                self.al.send(f"dashboard, compito «{name}»: {type(e).__name__} in {Path(at.filename).name}:{at.lineno}, riparte da solo", "ERRORE", dedup=3600)
            await asyncio.sleep(5)

    async def sample(self) -> None:
        while True:
            ns = nodes()
            now = time.time()
            if ns and all(now - n["wall"] < 30 for n in ns):
                E, C = sum(n["equity"] for n in ns), sum(n["capital"] for n in ns)
                pnl = {s["name"]: s["pnl"] for s in merged(ns)}
                rw = next((n["rewards"] for n in ns if n.get("rewards")), None)
                if rw:                                    # premi già maturati oggi, non ancora in equity
                    pnl["poly_lp"] = round(pnl.get("poly_lp", 0.0) + rw["accrued_ok"], 2)
                rec = [round(now, 1), round(E, 2), C, pnl]
                self.h.append(rec)
                with HIST.open("ab") as f:
                    f.write(orjson.dumps(rec) + b"\n")
                self.close(rec)
            await asyncio.sleep(15)

    async def watch_factory(self) -> None:
        db = VAR / "research/factory.db"
        while True:
            if db.exists():
                try:
                    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
                    st = stages(c)
                    n1 = c.execute("SELECT count(*) FROM trials WHERE ts>?", (time.time() - 3600,)).fetchone()[0]
                    al = VAR / "signals/factory_alphas.json"
                    self.factory = {"stages": st, "last_hour": n1, "alive": json.loads(al.read_text())["alphas"] if al.exists() else []}
                    c.close()
                except (sqlite3.Error, ValueError):
                    pass
            await asyncio.sleep(30)

    async def tail(self) -> None:
        """Segue i journal e manda gli eventi importanti. All'avvio parte dalla fine: niente vecchie notizie."""
        self.follow = self.follow or Tail(VAR / "journal")      # se il compito riparte, riprende da dove era: niente eventi persi
        while True:
            for node, line in self.follow.lines():
                if any(k.encode() in line[:120] for k in LOUD):
                    try:
                        e = orjson.loads(line)
                        if e["kind"] in LOUD:
                            lv, topic, title = LOUD[e["kind"]]
                            step = f"{names.STAGES.get(e['old'], e['old'])} → {names.STAGES.get(e['new'], e['new'])}" if e["kind"] == "allocator" else ""
                            self.al.send(f"{e.get('strategy') or node}: {e['reason']}" + (f" ({step})" if step else ""), lv, dedup=600, topic=topic,
                                         title=title.format(names.strategy(e.get("strategy"))), short=f"{step}. {e['reason']}" if step else e["reason"] if "{}" in title else "")
                    except (ValueError, KeyError):         # una riga troncata non deve zittire le altre
                        continue
            await asyncio.sleep(3)

    def brief(self) -> str:
        s = self.state()
        usd = names.usd
        t = [f"Capitale {usd(s['equity'], 2)}, oggi {usd(s['day_pnl'], 2, True)}, da inizio {usd(s['equity'] - s['capital'], 2, True)} (paper)"]
        for a in s["strategies"]:
            t.append(f"• {names.strategy(a['name'])}: {usd(a['pnl'], 2, True)}, {names.STAGES.get(a['stage'], a['stage']).lower()}, {a['fills']} eseguiti")
        if s["rewards"]:
            t.append(f"Premi Polymarket maturati oggi {usd(s['rewards']['accrued'], 2)}")
        t.append(f"KILL: {s['kill'].get('code')} {s['kill'].get('detail')}" if s["kill"] else "Kill-switch armato")
        return "\n".join(t)

    async def telegram(self) -> None:
        def shift() -> int:
            return time.gmtime(time.time() - 300).tm_yday        # il giorno cambia alle 00:05, a conti chiusi
        day = shift()
        while True:
            if shift() != day:
                day = shift()
                if text := daily(self.h, time.time(), merged(nodes())):
                    self.al.send(text, topic="rapporto", title=text.split(" (")[0], short=text.partition("\n")[2])
            if "telegram" not in self.al.channels:
                await asyncio.sleep(30)
                continue
            try:
                for u in await asyncio.to_thread(self.al.updates, self.off):
                    self.off = u["update_id"] + 1
                    m = u.get("message") or {}
                    if str((m.get("chat") or {}).get("id")) != str(self.al.chat):
                        continue                          # solo la chat autorizzata
                    cmd = (m.get("text") or "").strip().lower().split("@")[0]
                    if cmd in ("/kill", "/stop"):
                        try:
                            (VAR / "KILL").write_text("comando ricevuto da Telegram")
                            self.al.send("Kill-switch richiesto: chiudo tutto.", "KILL", dedup=0)
                        except OSError as e:
                            self.al.send(f"NON sono riuscito a chiedere il blocco ({type(e).__name__}). Fermalo dal terminale: python -m desk kill", "ERRORE", dedup=0)
                    elif cmd in ("/status", "/stato", "/start"):
                        self.al.send(self.brief(), dedup=0)
            except Exception as e:                        # la rete può mancare: il desk non dipende da qui
                print(f"telegram: {type(e).__name__}", flush=True)
                await asyncio.sleep(10)


def app(port: int) -> web.Application:
    m = Monitor()
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    @web.middleware
    async def guard(req, handler):
        if req.host not in hosts:                         # difesa dal DNS rebinding
            raise web.HTTPForbidden(text="host non ammesso")
        r = await handler(req)
        r.headers.update({"Cache-Control": "no-store", "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"})
        r.headers.setdefault("Content-Security-Policy", csp(b""))
        return r

    async def page(_):
        b = PAGE.read_bytes()
        return web.Response(body=b, content_type="text/html", charset="utf-8", headers={"Content-Security-Policy": csp(b)})

    async def state(_):
        return web.Response(body=orjson.dumps(m.state(), default=str), content_type="application/json")

    async def history(req):
        try:
            hrs = min(24 * 30.0, max(0.1, float(req.query.get("h", 24))))
        except ValueError:
            raise web.HTTPBadRequest(text="h deve essere un numero di ore") from None
        t = time.time() - hrs * 3600
        r = [x for x in m.h if x[0] >= t]
        k = max(1, len(r) // 700)
        r = r[::k] + ([r[-1]] if r and (len(r) - 1) % k else [])
        return web.Response(body=orjson.dumps(r), content_type="application/json")

    async def days(_):
        return web.Response(body=orjson.dumps(m.gains()), content_type="application/json")

    async def kill(req):
        if req.headers.get("X-Desk") != "kill":           # un modulo HTML di un altro sito non può mettere questa intestazione
            raise web.HTTPForbidden(text="richiesta non valida")
        (VAR / "KILL").write_text("pulsante della dashboard")
        return web.json_response({"ok": True})
    a = web.Application(middlewares=[guard])
    a.add_routes([web.get("/", page), web.get("/api/state", state), web.get("/api/history", history), web.get("/api/days", days), web.post("/api/kill", kill)])

    async def bg(_):
        ts = [asyncio.create_task(m.keep(n, f)) for n, f in (("storico", m.sample), ("fabbrica", m.watch_factory), ("avvisi", m.tail), ("telegram", m.telegram))]
        yield
        for t in ts:
            t.cancel()
    a.cleanup_ctx.append(bg)
    return a


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("DESK_PORT", 8787)))
    p = ap.parse_args().port
    web.run_app(app(p), host="127.0.0.1", port=p, print=lambda *_: print(f"dashboard su http://127.0.0.1:{p}", flush=True))
