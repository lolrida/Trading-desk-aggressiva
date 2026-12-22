"""La fabbrica: inventa, prova e seleziona alpha senza fermarsi mai.

    python -m desk.research.factory [--minutes 0] [--seed 1]      # evoluzione continua
    python -m desk.research.factory --report                      # cosa ha trovato finora
    python -m desk.research.factory --salva                       # aggiorna config/fabbrica.json, da cui riparte una macchina nuova

Percorso di una formula, tutto al netto di fee, slippage e funding:
  1. RICERCA    2022-01 → 2025-06   Sharpe alto, stabile nei tre terzi, non una copia del momentum, regge i costi di stress
  2. VALIDAZIONE 2025-07 → oggi     mai usata per scegliere. Ogni formula la vede una volta sola
  3. CONTEGGIO  lo Sharpe deve superare il massimo che N formule inutili farebbero per caso, con N = tutti i tentativi
  4. HOLDOUT    2020 → 2021         una prova sola per formula; più ne tentiamo, più la soglia si alza
  5. PAPER      un quarto della size, finché l'evidenza dal vivo non la conferma
Chi passa finisce in var/signals/factory_alphas.json; i pesi li calcola desk.signals.factory.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import sqlite3
import time
import warnings
from pathlib import Path

for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_k, "1")

import numpy as np  # noqa: E402

from .archive import prune, stages  # noqa: E402
from .lab import BIN, GATES, PRIMS, UN, WIN, Cfg, Lab, load_binance, norm, show, size  # noqa: E402
from .stats import EULER, psr, sharpe  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
DB = ROOT / "var/research/factory.db"
OUT = ROOT / "var/signals/factory_alphas.json"
SEED = ROOT / "config/fabbrica.json"          # formule già portate all'holdout e numero di tentativi: una macchina nuova riparte da qui
SPENT = "('PAPER','NO_HOLDOUT','RITIRATA')"
SPLIT = 20270                      # 2025-07-01 in giorni unix
WARM = 62                          # giorni iniziali senza segnale
MOM = ("add", ("add", ("p", "ret", 336), ("p", "ret", 720)), ("p", "ret", 1440))
MOM_CFG = Cfg("xs", 24, 7, 20)
FWER = 0.10                        # probabilità complessiva di promuovere una formula inutile all'holdout
MAX_ALIVE = 12
MIN_DSR = 0.5                      # più probabile che no: sopra il massimo che N formule inutili farebbero per caso


def hurdle(n: int, days: int) -> float:
    """Sharpe giornaliero massimo atteso da n strategie con edge zero osservate per `days` giorni."""
    from scipy.stats import norm as g
    n = max(n, 2)
    return ((1 - EULER) * g.ppf(1 - 1 / n) + EULER * g.ppf(1 - 1 / (n * math.e))) / math.sqrt(days)


def db() -> sqlite3.Connection:
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB, timeout=30)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("""CREATE TABLE IF NOT EXISTS trials(key TEXT PRIMARY KEY, ts REAL, expr TEXT, cfg TEXT, fit REAL, sr REAL, sr_min REAL, sr_res REAL,
                 turnover REAL, stage TEXT, why TEXT, stress REAL, sr_val REAL, stress_val REAL, dsr REAL, sr_hold REAL, p_hold REAL, daily BLOB)""")
    c.execute("CREATE INDEX IF NOT EXISTS i_fit ON trials(fit)")
    c.execute("CREATE INDEX IF NOT EXISTS i_stage ON trials(stage)")
    c.execute("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v REAL)")
    return c


def tries(c: sqlite3.Connection) -> int:
    """Tutti i tentativi, compresi quelli fatti su un'altra macchina: più se ne fanno, più la soglia sale."""
    p = c.execute("SELECT v FROM meta WHERE k='prior'").fetchone()
    return int(p[0] if p else 0) + c.execute("SELECT count(*) FROM trials").fetchone()[0]


def save_seed(c: sqlite3.Connection, path: Path = SEED) -> int:
    q = c.execute("SELECT expr,cfg,stage,why,sr,sr_val,sr_hold,p_hold,ts FROM trials WHERE stage IN " + SPENT + " ORDER BY ts").fetchall()
    path.write_text(json.dumps({"tentativi": tries(c), "formule": [
        {"expr": json.loads(e), "cfg": json.loads(f), "stage": s, "why": w, "sr": a, "sr_val": b, "sr_hold": h, "p_hold": p, "ts": round(t)} for e, f, s, w, a, b, h, p, t in q]}, indent=0, ensure_ascii=False))
    return len(q)


# ---------------------------------------------------------------------- generatore
def leaf(rng: random.Random) -> tuple:
    return ("p", rng.choice(PRIMS), rng.choice(WIN))


def tree(rng: random.Random, depth: int) -> tuple:
    u = rng.random()
    if depth <= 0 or u < 0.25:
        return leaf(rng)
    if u < 0.80:
        return (rng.choice(BIN), tree(rng, depth - 1), tree(rng, depth - 1))
    if u < 0.90:
        return (rng.choice(UN), tree(rng, depth - 1))
    return ("gate", rng.choice(GATES), rng.choice(WIN[2:]), rng.choice((1, -1)), tree(rng, depth - 1))


def config(rng: random.Random) -> Cfg:
    return Cfg(rng.choice(("xs", "xs", "xs", "ts")), rng.choice((4, 8, 8, 24, 24, 24)), rng.choice((1, 2, 3, 7)), rng.choice((10, 20, 40)), rng.choice((0.1, 0.2, 0.3)))


def nodes(e: tuple, path=()) -> list[tuple]:
    out = [path]
    for i, x in enumerate(e):
        if i and isinstance(x, tuple):
            out += nodes(x, path + (i,))
    return out


def get(e, path):
    for i in path:
        e = e[i]
    return e


def put(e, path, new):
    if not path:
        return new
    i = path[0]
    return e[:i] + (put(e[i], path[1:], new),) + e[i + 1:]


def mutate(e: tuple, c: Cfg, rng: random.Random) -> tuple[tuple, Cfg]:
    u = rng.random()
    if u < 0.25:                                              # cambia solo la costruzione del portafoglio
        k = rng.choice(("step", "hold", "top", "q"))
        n = config(rng)
        return e, Cfg(**{**c.__dict__, k: getattr(n, k)})
    p = rng.choice(nodes(e))
    x = get(e, p)
    if x[0] == "p" and u < 0.65:                              # stessa primitiva, altra finestra; o il contrario
        return put(e, p, ("p", x[1], rng.choice(WIN)) if rng.random() < 0.6 else ("p", rng.choice(PRIMS), x[2])), c
    if u < 0.75:
        return ("neg", e) if e[0] != "neg" else e[1], c
    if u < 0.85:
        return (rng.choice(BIN), e, leaf(rng)), c
    return put(e, p, tree(rng, 1)), c


def cross(a: tuple, b: tuple, rng: random.Random) -> tuple:
    return put(a, rng.choice(nodes(a)), get(b, rng.choice(nodes(b))))


# ---------------------------------------------------------------------- valutazione
class Factory:
    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.lab = Lab(load_binance("data/binance", "search"))
        self.days = self.lab.days()
        self.isx = (self.days < SPLIT) & (np.arange(len(self.days)) >= WARM)
        self.val = self.days >= SPLIT
        self.mom, _ = self.lab.daily(MOM, MOM_CFG)
        self.hold: Lab | None = None
        self.c = db()

    def resid(self, r: np.ndarray, m: np.ndarray) -> tuple[float, float]:
        """(Sharpe del rendimento non spiegato dal momentum, correlazione col momentum)."""
        v = m.var()
        b = float(np.cov(r, m)[0, 1] / v) if v > 0 else 0.0
        return sharpe(r - b * m, 365), float(np.corrcoef(r, m)[0, 1]) if r.std() > 0 else 0.0

    def recalc(self) -> None:
        """Dopo una correzione al simulatore si rifanno tutti i conti. I tentativi restano tentativi, e l'holdout già speso resta speso."""
        rows = self.c.execute("SELECT expr,cfg,stage,why,sr_hold,p_hold,ts FROM trials").fetchall()
        for i, (ex, cf, st, why, sh, ph, ts) in enumerate(rows):
            e, cfg = norm(json.loads(ex)), Cfg(**json.loads(cf))
            self.trial(e, cfg, force=True, keep=st in ("PAPER", "NO_HOLDOUT", "RITIRATA"))
            key = json.dumps([e, list(cfg.__dict__.values())])
            if st in ("PAPER", "NO_HOLDOUT", "RITIRATA"):
                self.c.execute("UPDATE trials SET stage=?,why=?,sr_hold=?,p_hold=? WHERE key=?", (st, why, sh, ph, key))
            self.c.execute("UPDATE trials SET ts=? WHERE key=?", (ts, key))
            if i % 200 == 0:
                print(f"ricalcolo {i}/{len(rows)}", flush=True)
        self.c.commit()

    def adopt(self, path: Path = SEED) -> int:
        """Archivio vuoto: riprende le formule già portate all'holdout e il conto dei tentativi. L'holdout speso altrove resta speso."""
        if not path.exists() or self.c.execute("SELECT 1 FROM trials LIMIT 1").fetchone():
            return 0
        s = json.loads(path.read_text())
        if not self.c.execute("INSERT OR IGNORE INTO meta VALUES('prior',?)", (s["tentativi"] - len(s["formule"]),)).rowcount:
            return 0                                                 # ci sta già pensando l'altro processo
        self.c.commit()
        for x in s["formule"]:
            e, cfg = norm(x["expr"]), Cfg(**x["cfg"])
            self.trial(e, cfg, force=True, keep=True)
            self.c.execute("UPDATE trials SET stage=?,why=?,sr_hold=?,p_hold=?,ts=? WHERE key=?",
                           (x["stage"], x["why"], x["sr_hold"], x["p_hold"], x["ts"], json.dumps([e, list(cfg.__dict__.values())])))
        self.c.commit()
        self.export()
        return len(s["formule"])

    def trial(self, e: tuple, cfg: Cfg, force: bool = False, keep: bool = False) -> float | None:
        if size(e) > 9:
            return None
        key = json.dumps([e, list(cfg.__dict__.values())])
        if not force and self.c.execute("SELECT 1 FROM trials WHERE key=?", (key,)).fetchone():
            return None
        r, to = self.lab.daily(e, cfg)
        s = r[self.isx]
        if s.std() < 1e-6 or not np.isfinite(s).all():
            rec = dict(fit=-9.0, sr=0.0, sr_min=0.0, sr_res=0.0, stage="VUOTA", why="nessuna posizione")
        else:
            sr = sharpe(s, 365)
            thirds = [sharpe(x, 365) for x in np.array_split(s, 3)]
            res, _ = self.resid(s, self.mom[self.isx])
            fit = 0.4 * sr + 0.3 * min(thirds) + 0.5 * res - 0.03 * size(e)
            ok = sr >= 1.2 and min(thirds) >= 0.3 and res >= 0.8
            rec = dict(fit=fit, sr=sr, sr_min=min(thirds), sr_res=res, stage="RICERCA+" if ok else "RICERCA", why="")
            if ok:
                self.deep(e, cfg, r, rec)
        if keep:                                                     # già portata all'holdout: i rendimenti servono per riconoscere le copie
            rec["daily"] = r.astype(np.float32).tobytes()
        self.c.execute(f"INSERT OR {'REPLACE' if force else 'IGNORE'} INTO trials(key,ts,expr,cfg,turnover," + ",".join(rec) + ") VALUES(?,?,?,?,?," + ",".join("?" * len(rec)) + ")",
                       (key, time.time(), json.dumps(e), json.dumps(cfg.__dict__), float(to[self.isx].mean()), *rec.values()))
        self.c.commit()
        return rec["fit"]

    def deep(self, e: tuple, cfg: Cfg, r: np.ndarray, rec: dict) -> None:
        """Prove successive, dalla meno alla più costosa in termini di dati bruciati."""
        rs, _ = self.lab.daily(e, cfg, 2.5, 2)                       # slippage 2,5x ed esecuzione un'ora più tardi
        rec["stress"] = sharpe(rs[self.isx], 365)
        if rec["stress"] < 0.6:
            rec["stage"], rec["why"] = "NO_STRESS", f"a costi di stress Sharpe {rec['stress']:.2f}"
            return
        rec["sr_val"], rec["stress_val"] = sharpe(r[self.val], 365), sharpe(rs[self.val], 365)
        if rec["sr_val"] < 0.7 or rec["stress_val"] < 0.3:
            rec["stage"], rec["why"] = "NO_VALIDAZIONE", f"dopo luglio 2025 Sharpe {rec['sr_val']:.2f}, a costi di stress {rec['stress_val']:.2f}"
            return
        n = tries(self.c) + 1
        full = r[WARM:]
        h = hurdle(n, len(full))
        rec["dsr"] = psr(full, h)
        if rec["dsr"] < MIN_DSR:
            rec["stage"], rec["why"] = "NO_CONTEGGIO", f"dopo {n} tentativi il caso da solo arriva a Sharpe {h * 365**0.5:.2f}: probabilità di essere sopra {rec['dsr']:.0%}"
            return
        rec["stage"], rec["daily"] = "CANDIDATA", r.astype(np.float32).tobytes()      # serve per scartare le copie; per le bocciate sarebbe solo peso

    def final(self) -> None:
        """Manda all'holdout la miglior candidata che non somigli a una già provata. Una per volta: l'holdout si consuma."""
        q = self.c.execute("SELECT key,expr,cfg,daily,sr,sr_val FROM trials WHERE stage='CANDIDATA' ORDER BY min(sr,sr_val) DESC LIMIT 20").fetchall()
        used = [np.frombuffer(x[0], np.float32) for x in self.c.execute("SELECT daily FROM trials WHERE stage IN " + SPENT)]
        for key, ex, cf, dl, sr, sv in q:
            r = np.frombuffer(dl, np.float32)
            like = max((abs(np.corrcoef(r, u)[0, 1]) for u in used if len(u) == len(r)), default=0.0)
            if like > 0.7:
                self.c.execute("UPDATE trials SET stage='COPIA', why=?, daily=NULL WHERE key=?", (f"correlazione {like:.2f} con una formula già portata all'holdout", key))
                continue
            k = self.c.execute("SELECT count(*) FROM trials WHERE stage IN " + SPENT).fetchone()[0] + 1
            self.hold = self.hold or Lab(load_binance("data/binance_holdout", "holdout"), 300)
            e, cfg = norm(json.loads(ex)), Cfg(**json.loads(cf))
            h, _ = self.hold.daily(e, cfg)
            hs, _ = self.hold.daily(e, cfg, 2.5, 2)
            m, _ = self.hold.daily(MOM, MOM_CFG)
            h, hs, m = h[WARM:], hs[WARM:], m[WARM:]
            b = float(np.cov(h, m)[0, 1] / m.var())
            p, need, pr = psr(h), 1 - FWER / (k * (k + 1)), psr(h - b * m)      # la somma di queste soglie non supera mai FWER
            # il 2020-2021 ha già premiato il momentum: una sua copia passerebbe senza aggiungere nulla
            ok = p >= need and pr >= 0.90 and sharpe(hs, 365) > 0
            why = (f"2020-2021: Sharpe {sharpe(h, 365):.2f}, a costi di stress {sharpe(hs, 365):.2f}, probabilità {p:.3f} contro soglia {need:.3f} (tentativo n. {k}); "
                   f"tolto il momentum Sharpe {sharpe(h - b * m, 365):.2f}, probabilità {pr:.3f}")
            self.c.execute("UPDATE trials SET stage=?, why=?, sr_hold=?, p_hold=? WHERE key=?", ("PAPER" if ok else "NO_HOLDOUT", why, sharpe(h, 365), p, key))
            self.c.commit()
            print(f"{'PROMOSSA' if ok else 'BOCCIATA'} {show(e)} {cfg} | ricerca {sr:.2f} validazione {sv:.2f} | {why}", flush=True)
            self.export()
            break
        self.c.commit()

    def export(self) -> None:
        q = self.c.execute("SELECT expr,cfg,sr,sr_val,sr_hold,why,ts FROM trials WHERE stage='PAPER' ORDER BY sr_hold DESC LIMIT ?", (MAX_ALIVE,)).fetchall()
        OUT.parent.mkdir(parents=True, exist_ok=True)
        tmp = OUT.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"ts": time.time(), "alphas": [
            {"expr": json.loads(e), "cfg": json.loads(c), "text": show(norm(json.loads(e))), "sr": a, "sr_val": b, "sr_hold": h, "why": w, "since": ts} for e, c, a, b, h, w, ts in q]}, indent=1))
        tmp.replace(OUT)

    def run(self, minutes: float) -> None:
        t0 = last = time.time()
        n = 0
        while not minutes or time.time() - t0 < minutes * 60:
            pop = self.c.execute("SELECT expr,cfg,fit FROM trials ORDER BY fit DESC LIMIT 300").fetchall()
            for _ in range(40):
                u = self.rng.random()
                if len(pop) < 60 or u < 0.30:
                    e, c = tree(self.rng, 2), config(self.rng)
                else:
                    a = max(self.rng.sample(pop, 4), key=lambda x: x[2])
                    e, c = norm(json.loads(a[0])), Cfg(**json.loads(a[1]))
                    if u < 0.55:
                        b = max(self.rng.sample(pop, 4), key=lambda x: x[2])
                        e = cross(e, norm(json.loads(b[0])), self.rng)
                    else:
                        e, c = mutate(e, c, self.rng)
                n += self.trial(e, c) is not None
                if minutes and time.time() - t0 > minutes * 60:
                    break
            self.final()
            if time.time() - last > 300:
                last = time.time()
                prune(self.c)
                print(f"{time.strftime('%F %T')} {report(self.c, 0)}", flush=True)


def report(c: sqlite3.Connection, top: int = 8) -> str:
    st = stages(c)
    s = f"{sum(st.values())} formule provate: {st}"
    if top:
        for k in ("PAPER", "CANDIDATA", "NO_HOLDOUT", "NO_CONTEGGIO", "NO_VALIDAZIONE"):
            for ex, cf, sr, res, sv, d, h, w in c.execute("SELECT expr,cfg,sr,sr_res,sr_val,dsr,sr_hold,why FROM trials WHERE stage=? ORDER BY sr DESC LIMIT ?", (k, top)):
                x = Cfg(**json.loads(cf))
                s += f"\n{k:14s} ricerca {sr:5.2f} oltre-momentum {res:5.2f} validazione {sv if sv is not None else math.nan:5.2f} DSR {d if d is not None else math.nan:4.2f} holdout {h if h is not None else math.nan:5.2f} | {show(norm(json.loads(ex)))} [{x.mode} ogni {x.step}h x{x.hold} top{x.top} q{x.q}] {w}"
    return s


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=0)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--recalc", action="store_true", help="rifà i conti di tutte le formule già provate")
    ap.add_argument("--salva", action="store_true", help="scrive config/fabbrica.json")
    a = ap.parse_args()
    if a.report:
        print(report(db()))
    elif a.salva:
        print(f"salvate {save_seed(db())} formule e il conto dei tentativi in {SEED.relative_to(ROOT)}")
    elif not all((ROOT / f"data/{x}/um_1h.parquet").exists() for x in ("binance", "binance_holdout")):
        print("mancano i dati storici: lancia scripts/bootstrap_data.sh. Riprovo fra dieci minuti", flush=True)
        time.sleep(600)
    else:
        os.nice(15)
        warnings.simplefilter("ignore", RuntimeWarning)          # righe senza universo nei primi giorni
        f = Factory(a.seed or (int(time.time() * 1000) ^ os.getpid()) % 1_000_003)
        if a.recalc:
            f.recalc()
        else:
            if n := f.adopt():
                print(f"archivio nuovo: riprese {n} formule già provate sul 2020-2021", flush=True)
            f.run(a.minutes)
