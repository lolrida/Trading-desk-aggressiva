"""Storico dei mercati Polymarket risolti, con cache su disco e ripresa.

    python -m desk.data.poly_hist updown --days 10 --assets btc eth sol xrp --tf 15m 1h
    python -m desk.data.poly_hist resolved --pages 60 --min-volume 20000
"""
from __future__ import annotations

import argparse
import asyncio
import time
from datetime import datetime
from pathlib import Path

import polars as pl

from .net import Net
from .poly import GAMMA, HDR, SECS, history, parse_market, updown

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data/poly"
H = {"slug": pl.String, "t": pl.Int64, "p": pl.Float64}


def closed_ts(s: str | None, default: float) -> float:
    """closedTime arriva come '2026-12-20 02:53:44.396356+00'."""
    try:
        return datetime.fromisoformat(s).timestamp()
    except (TypeError, ValueError):
        return default


def _append(path: Path, rows: list[dict], schema=None) -> None:
    if rows:
        d = pl.DataFrame(rows, schema=schema, infer_schema_length=None)
        if path.exists():
            d = pl.concat([pl.read_parquet(path), d], how="diagonal_relaxed").unique(maintain_order=True)
        d.write_parquet(path)


async def get_updown(days: float, assets: list[str], tfs: list[str], budget: float) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    fm, fh = OUT / "updown_markets.parquet", OUT / "updown_hist.parquet"
    have = set(pl.read_parquet(fm)["slug"].to_list()) if fm.exists() else set()
    now, t0 = time.time(), time.time()
    # dal più recente al più vecchio, alternando le serie: se il tempo finisce il campione resta bilanciato
    todo = sorted(((int(now // SECS[tf] - k) * SECS[tf], a, tf) for a in assets for tf in tfs for k in range(2, int(days * 86400 / SECS[tf]))), reverse=True)
    todo = [x for x in todo if f"{x[1]}-updown-{x[2]}-{x[0]}" not in have]
    print(f"da scaricare {len(todo)}, già presenti {len(have)}", flush=True)
    ms, hs, bad = [], [], 0
    async with Net(24) as net:
        async def one(st, a, tf):
            m = await updown(net, a, tf, st)
            if m is None or m.resolved is None:
                return None
            return m, a, tf, st, await history(net, m.up, st - 120, st + SECS[tf] + 60)
        for i in range(0, len(todo), 240):
            if time.time() - t0 > budget:
                break
            for r in await asyncio.gather(*(one(*x) for x in todo[i:i + 240]), return_exceptions=True):
                if not isinstance(r, tuple):
                    bad += 1
                    continue
                m, a, tf, st, h = r
                ms.append({"slug": m.slug, "asset": a, "tf": tf, "t0": st, "t1": st + SECS[tf], "up": float(m.resolved), "rate": m.rate})
                hs += [{"slug": m.slug, "t": int(t), "p": float(p)} for t, p in h]
    _append(fm, ms)
    _append(fh, hs, H)
    print(f"mercati {len(ms)}, punti {len(hs)}, mancanti {bad}, {time.time() - t0:.0f}s", flush=True)


async def get_resolved(pages: int, min_volume: float, budget: float, bucket: int = 3600) -> None:
    """Mercati binari risolti, ordinati per data di chiusura, con lo storico orario degli ultimi 30 giorni di vita."""
    OUT.mkdir(parents=True, exist_ok=True)
    fm, fh = OUT / "resolved_markets.parquet", OUT / "resolved_hist.parquet"
    have = set(pl.read_parquet(fm)["slug"].to_list()) if fm.exists() else set()
    t0, ms, hs, seen, bad, kept = time.time(), [], [], 0, 0, 0
    async with Net(24) as net:
        end_max, off = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 86400)), 0
        for pg in range(pages):
            if time.time() - t0 > budget:
                break
            r = await net.json(f"{GAMMA}/markets?limit=100&closed=true&order=endDate&ascending=false&end_date_max={end_max}"
                               f"&volume_num_min={min_volume:.0f}&offset={off}", headers=HDR)
            if not r:
                break
            seen += len(r)
            last = min((x.get("endDate") or end_max) for x in r)
            sel = []
            for x in r:
                m = parse_market(x)
                if m and m.resolved is not None and m.slug not in have and "-updown-" not in m.slug:
                    have.add(m.slug)
                    ev = (x.get("events") or [{}])[0]
                    sel.append((m, {"slug": m.slug, "event": ev.get("slug", ""), "question": m.question[:160], "fee_type": x.get("feeType") or "",
                                    "end": m.end, "closed": closed_ts(x.get("closedTime"), m.end), "volume": float(x.get("volumeNum") or 0), "neg_risk": m.neg_risk,
                                    "up": m.resolved, "rate": m.rate, "start": m.start, "game_start": x.get("gameStartTime") or ""}))
            # l'API accetta al massimo 15 giorni: si tengono gli ultimi prima della chiusura effettiva
            def span(row: dict) -> tuple[int, int]:
                b = int(min(time.time() - 60, row["closed"] + 3600))
                return int(max(row["start"] - 3600, b - 14.9 * 86400)), b
            for (m, row), h in zip(sel, await asyncio.gather(*(history(net, m.up, *span(row), bucket) for m, row in sel), return_exceptions=True)):
                if isinstance(h, Exception) or not h:
                    bad += 1
                    continue
                ms.append(row)
                hs += [{"slug": m.slug, "t": int(t), "p": float(p)} for t, p in h]
            # molte partite finiscono allo stesso istante: in quel caso si avanza con l'offset
            end_max, off = (end_max, off + len(r)) if last >= end_max else (last, 0)
            if pg % 10 == 9:
                _append(fm, ms)
                _append(fh, hs, H)
                ms, hs, kept = [], [], kept + len(ms)
            print(f"pagina {pg + 1}: visti {seen}, tenuti {kept + len(ms)}, senza storico {bad}, fino a {last[:16]}, {time.time() - t0:.0f}s", flush=True)
    _append(fm, ms)
    _append(fh, hs, H)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    s = ap.add_subparsers(dest="cmd", required=True)
    u = s.add_parser("updown")
    u.add_argument("--days", type=float, default=10)
    u.add_argument("--assets", nargs="*", default=["btc", "eth", "sol", "xrp"])
    u.add_argument("--tf", nargs="*", default=["15m", "1h"])
    u.add_argument("--budget", type=float, default=600)
    q = s.add_parser("resolved")
    q.add_argument("--pages", type=int, default=60)
    q.add_argument("--min-volume", type=float, default=20000)
    q.add_argument("--budget", type=float, default=900)
    a = ap.parse_args()
    asyncio.run(get_updown(a.days, a.assets, a.tf, a.budget) if a.cmd == "updown" else get_resolved(a.pages, a.min_volume, a.budget))
