"""Agenti che non si possono verificare sul passato: parlano in ombra, prendono un voto, e solo chi convince muove denaro.

    python -m desk.swarm.shadow         # un giro: pareri nuovi, voti a quelli scaduti, promozioni

- order_flow: sbilanciamento degli ordini negli ultimi 60 secondi, orizzonte 15 minuti.
- odds: quanto Polymarket prezza salite e discese di BTC, ETH e SOL in più di quanto dica la volatilità implicita, 24 ore.
- news: titoli delle ultime 4 ore letti con un vocabolario fisso, 4 ore.
- giudice: gli stessi titoli e lo stato del mercato letti da Claude, solo se in .env c'è ANTHROPIC_API_KEY, 4 ore.

Un modello linguistico non si può provare sul passato: potrebbe ricordarsi com'è andata. Contano solo i voti dal vivo.
"""
from __future__ import annotations

import asyncio
import html
import json
import math
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import orjson

from ..data.hyperliquid import info
from ..data.net import Net
from ..data.poly import GAMMA, HDR
from . import book
from .agents import AGENTS, View
from .sources import D, load

ROOT = Path(__file__).resolve().parents[2]
SNAPS = ROOT / "var/state/snaps.json"
OUT = ROOT / "var/signals/ombra.json"
STATE = ROOT / "var/swarm/state.json"
HL = "{}-USD-PERP.HYPERLIQUID"
FLOW = ("BTC", "ETH", "SOL", "HYPE", "XRP", "ZEC", "SUI", "DOGE")
MAIN = ("BTC", "ETH", "SOL")
FEEDS = {"cointelegraph": "https://cointelegraph.com/rss", "decrypt": "https://decrypt.co/feed", "theblock": "https://www.theblock.co/rss.xml",
         "investing": "https://www.investing.com/rss/news_301.rss", "fed": "https://www.federalreserve.gov/feeds/press_all.xml",
         "sec": "https://www.sec.gov/news/pressreleases.rss", "marketwatch": "https://feeds.content.dowjones.io/public/rss/mw_topstories"}


# ---------------------------------------------------------------------- flusso di ordini
def order_flow(now: float, path: Path = SNAPS) -> list[View]:
    try:
        x = orjson.loads(path.read_bytes())
    except (OSError, ValueError):
        return []
    if now - x["ts"] > 60:
        return []
    out = []
    for a in FLOW:
        s = x["snaps"].get(HL.format(a))
        if s and s["mid"] > 0 and now - s["ts"] < 30:
            v = max(-1.0, min(1.0, 0.5 * (s["ofi_60s"] + s["tfi_30s"])))
            if abs(v) >= 0.1:
                out.append(View("order_flow", a, round(v, 3), 0.25, f"flusso ordini {s['ofi_60s']:+.2f}, scambi {s['tfi_30s']:+.2f}", now, s["mid"]))
    return out


# ---------------------------------------------------------------------- quote dei mercati predittivi
def touch(spot: float, k: float, vol: float, years: float) -> float:
    """Probabilità di toccare k entro la scadenza, senza deriva (principio di riflessione)."""
    if years <= 0 or vol <= 0:
        return float((k >= spot) != (k <= spot) and k == spot)
    return min(1.0, math.erfc(abs(math.log(k / spot)) / (vol * math.sqrt(2 * years))))


def strike(slug: str) -> tuple[int, float] | None:
    m = re.match(r"will-(?:bitcoin|ethereum|solana)-(reach|dip-to)-([0-9pt]+?)(k?)-", slug)
    if not m:
        return None
    try:
        k = float(m[2].replace("pt", ".")) * (1000 if m[3] else 1)
    except ValueError:
        return None
    return (1 if m[1] == "reach" else -1), k


def odds_view(asset: str, spot: float, vol: float, ms: list[tuple[str, float, float]], now: float) -> View | None:
    """`ms` = (slug, probabilità, scadenza). Positivo se il mercato paga le salite più delle discese."""
    d: dict[int, list[float]] = {1: [], -1: []}
    for slug, p, end in ms:
        s = strike(slug)
        if s and 0.04 < p < 0.96 and end > now + 6 * 3600 and (s[1] - spot) * s[0] > 0:
            d[s[0]].append(p - touch(spot, s[1], vol, (end - now) / (365.25 * D)))
    if min(len(d[1]), len(d[-1])) < 2:
        return None
    up, dn = sum(d[1]) / len(d[1]), sum(d[-1]) / len(d[-1])
    v = max(-1.0, min(1.0, (up - dn) / 0.10))
    return View("odds", asset, round(v, 3), 24.0, f"Polymarket contro volatilità implicita: salite {up:+.1%}, discese {dn:+.1%}, su {len(d[1]) + len(d[-1])} mercati", now, spot)


async def odds(net: Net, now: float, px: dict[str, float]) -> list[View]:
    vol = {a: v[max(v)] / 100 for a, k in (("BTC", "dvol_btc"), ("ETH", "dvol_eth")) if (v := load(k))}
    if "ETH" in vol:
        vol["SOL"] = 1.15 * vol["ETH"]                       # Deribit non pubblica l'indice di SOL
    out = []
    for a, tag in (("BTC", "bitcoin"), ("ETH", "ethereum"), ("SOL", "solana")):
        if a not in vol or a not in px:
            continue
        r = await net.json(f"{GAMMA}/events?tag_slug={tag}&active=true&closed=false&limit=50&order=volume24hr&ascending=false", headers=HDR)
        ms = []
        for e in r:
            if e["slug"].startswith("what-price-will-"):
                end = datetime.fromisoformat(e["endDate"].replace("Z", "+00:00")).timestamp()
                for m in e["markets"]:
                    b, k = m.get("bestBid"), m.get("bestAsk")
                    if not m.get("closed") and b and k and k - b <= 0.06:
                        ms.append((m["slug"], (float(b) + float(k)) / 2, end))
        v = odds_view(a, px[a], vol[a], ms, now)
        if v:
            out.append(v)
    return out


# ---------------------------------------------------------------------- notizie
UP = {"surge", "surges", "soar", "soars", "rally", "rallies", "jump", "jumps", "gain", "gains", "record", "inflow", "inflows", "approve", "approves", "approval", "approved",
      "adopt", "adopts", "adoption", "buys", "bought", "accumulate", "accumulates", "launch", "launches", "partnership", "upgrade", "bullish", "rebound", "rebounds", "cut", "cuts",
      "easing", "wins", "win", "dismiss", "dismisses", "settles", "breakout", "ath", "raises", "backs", "legalize", "reserve"}
DOWN = {"plunge", "plunges", "crash", "crashes", "drop", "drops", "fall", "falls", "slump", "slumps", "tumble", "tumbles", "slide", "slides", "outflow", "outflows", "hack", "hacked",
        "exploit", "exploited", "stolen", "lawsuit", "sues", "charges", "charged", "fraud", "ban", "bans", "reject", "rejects", "delay", "delays", "liquidation", "liquidations", "bearish",
        "fears", "fear", "warns", "warning", "bankruptcy", "bankrupt", "sell-off", "selloff", "dump", "dumps", "investigation", "probe", "halts", "halt", "hike", "hikes", "tariff", "tariffs", "down", "loses", "losses"}
WHO = {"BTC": re.compile(r"\b(bitcoin|btc|saylor|microstrategy|strategy's)\b", re.I), "ETH": re.compile(r"\b(ethereum|ether|eth)\b", re.I), "SOL": re.compile(r"\b(solana|sol)\b", re.I)}
MKT = re.compile(r"\b(crypto|cryptocurrency|stablecoin|fed|fomc|sec|etf|etfs|market|markets|stocks|rates?|inflation)\b", re.I)


def tone(title: str) -> int:
    w = re.findall(r"[a-z][a-z'-]+", title.lower())
    return (sum(x in UP for x in w) > 0) - (sum(x in DOWN for x in w) > 0)


def parse_rss(b: bytes, src: str) -> list[dict]:
    out = []
    for it in re.findall(r"<item[ >].*?</item>", b.decode("utf8", "replace"), re.S)[:40]:
        g = lambda k, it=it: (m[1].strip() if (m := re.search(rf"<{k}[^>]*>(.*?)</{k}>", it, re.S)) else "")
        t = re.sub(r"<[^>]+>", "", html.unescape(re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", g("title"), flags=re.S))).strip()[:200]
        try:
            d = g("pubDate")
            ts = (parsedate_to_datetime(d) if "," in d else datetime.fromisoformat(d.replace(" ", "T")).replace(tzinfo=timezone.utc)).timestamp()
        except (TypeError, ValueError):
            continue
        if t:
            out.append({"src": src, "ts": ts, "title": t})
    return out


async def headlines(net: Net, now: float, hours: float = 4.0) -> list[dict]:
    r = await asyncio.gather(*(net.raw(u, headers={"User-Agent": "Mozilla/5.0"}) for u in FEEDS.values()), return_exceptions=True)
    out = [x for k, b in zip(FEEDS, r) if not isinstance(b, BaseException) for x in parse_rss(b, k)]
    seen, keep = set(), []
    for x in sorted(out, key=lambda x: -x["ts"]):
        k = re.sub(r"\W+", "", x["title"].lower())[:60]
        if now - hours * 3600 <= x["ts"] <= now + 60 and k not in seen:
            seen.add(k)
            keep.append(x)
    return keep


def news(h: list[dict], px: dict[str, float], now: float) -> list[View]:
    out = []
    for a, rx in WHO.items():
        s = [(2 if rx.search(x["title"]) else 1) * tone(x["title"]) for x in h if rx.search(x["title"]) or MKT.search(x["title"])]
        if sum(x != 0 for x in s) >= 2 and a in px and sum(s):
            out.append(View("news", a, round(math.tanh(sum(s) / 4), 3), 4.0, f"{sum(x > 0 for x in s)} titoli positivi e {sum(x < 0 for x in s)} negativi in 4 ore", now, px[a]))
    return out


# ---------------------------------------------------------------------- giro
async def cycle(now: float | None = None) -> dict:
    now = now or time.time()
    st = json.loads(STATE.read_text()) if STATE.exists() else {}
    due = lambda k, every: now - st.get(k, 0) >= every - 20
    views, err = order_flow(now), {}
    async with Net(4) as net:
        mids = {k: float(v) for k, v in (await info(net, 2, type="allMids")).items() if k in FLOW}
        c = book.db()
        c.execute("CREATE TABLE IF NOT EXISTS px(asset TEXT, ts REAL, mid REAL, PRIMARY KEY(asset, ts))")
        c.executemany("INSERT OR IGNORE INTO px VALUES(?,?,?)", [(a, now, m) for a, m in mids.items()])
        c.commit()

        async def part(k: str, every: float, f):
            if due(k, every):
                try:
                    views.extend(await f)
                    st[k] = now
                except Exception as e:                           # una fonte rotta non ferma le altre
                    err[k] = repr(e)[:160]
            else:
                f.close()

        async def news_all():
            h = await headlines(net, now)
            from .judge import judge
            r = news(h, mids, now)
            if due("giudice", 3600):
                try:
                    r += await asyncio.to_thread(judge, h, mids, now)
                    st["giudice"] = now
                except Exception as e:
                    err["giudice"] = repr(e)[:160]
            return r
        await part("odds", 3600, odds(net, now, mids))
        await part("news", 900, news_all())
    book.record(views)

    def price(a: str, ts: float) -> float | None:
        r = c.execute("SELECT mid FROM px WHERE asset=? AND ts>=? AND ts<=? ORDER BY ts LIMIT 1", (a, ts, ts + 900)).fetchone()
        if r:
            return r[0]
        if a in ("BTC", "ETH"):                                  # il desk era spento: vale la chiusura oraria più vicina
            v = BN.setdefault(a, load(f"bn_{a.lower()}")).get(int(ts - 1) // D)
            return v[int(ts - 1) % D // 3600] if v else None
        return None
    n = book.mark(price, now)
    c.execute("DELETE FROM px WHERE ts < ?", (now - 10 * D,))
    c.commit()
    c.close()
    rep = book.report()
    w = weights(views, rep, now)
    STATE.write_text(json.dumps(st))
    for f, x in ((OUT, {"ts": now, "decision": int(now * 1000), "weights": w}),
                 (ROOT / "var/state/swarm.json", {"ts": now, "agents": rep, "roles": {g.name: g.role for g in AGENTS}, "errors": err})):
        t = f.with_suffix(".tmp")
        t.write_text(json.dumps(x))
        t.replace(f)
    return {"views": len(views), "marked": n, "agents": rep, "weights": w, "errors": err}


BN: dict = {}


def weights(views: list[View], rep: dict, now: float) -> dict[str, float]:
    """Solo gli agenti promossi. Quelli del comitato sono esclusi: hanno già il loro portafoglio."""
    known = {g.name for g in AGENTS}
    ok = [k for k, v in rep.items() if v["promoted"] and k not in known]
    if not ok:
        return {}
    c = book.db()
    out: dict[str, float] = {}
    for a, s, sc in c.execute(f"SELECT agent, asset, score FROM views WHERE agent IN ({','.join('?' * len(ok))}) AND ts <= ? AND ts + horizon_h * 3600 > ? "
                              "AND ts = (SELECT MAX(ts) FROM views v WHERE v.agent = views.agent AND v.asset = views.asset)", (*ok, now, now)):
        out[HL.format(s)] = out.get(HL.format(s), 0.0) + sc / len(ok) / 3
    c.close()
    g = sum(map(abs, out.values()))
    return {k: round(v / max(g, 1.0), 5) for k, v in out.items() if abs(v) > 0.01}


if __name__ == "__main__":
    t0 = time.time()
    r = asyncio.run(cycle())
    print(f"{r['views']} pareri nuovi, {r['marked']} voti dati, promossi: {[k for k, v in r['agents'].items() if v['promoted']] or 'nessuno'} in {time.time() - t0:.0f}s"
          + (f"; errori: {r['errors']}" if r["errors"] else ""))
