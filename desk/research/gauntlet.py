"""Il gauntlet: una strategia va in paper con size piena solo se supera TUTTE le prove, con i motivi scritti.

Le soglie stanno qui e valgono per ogni famiglia. Il numero di tentativi usato nello Sharpe deflazionato
è il totale di varianti provate dal desk, non solo quelle della famiglia: chi prova tanto deve pretendere di più.
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from .stats import EULER, monte_carlo, psr, sharpe, summary
from .walkforward import walk_forward

ROOT = Path(__file__).resolve().parents[2]
REG = ROOT / "var/research/registry.jsonl"

MIN_OOS_SHARPE = 0.8
MIN_STRESS_SHARPE = 0.3        # con slippage moltiplicato
MIN_DSR = 0.90
MIN_POS_YEARS = 0.6
MAX_P_LOSS_1Y = 0.30           # probabilità di chiudere un anno in perdita, bootstrap a blocchi
MIN_PLATEAU = 0.5              # quota di varianti con Sharpe netto positivo: niente picchi isolati


@dataclass
class Verdict:
    name: str
    passed: bool
    fails: list[str]
    metrics: dict
    ts: float = field(default_factory=time.time)


def deflated(oos: np.ndarray, family_sr: np.ndarray, n_trials: int) -> float:
    from scipy import stats as sst
    v = np.std(family_sr, ddof=1) if len(family_sr) > 1 else 0.0
    n = max(2, n_trials)
    sr0 = v * ((1 - EULER) * sst.norm.ppf(1 - 1 / n) + EULER * sst.norm.ppf(1 - 1 / (n * np.e)))
    return psr(oos, sr0)


def judge(name: str, R: np.ndarray, Rs: np.ndarray, days: np.ndarray, *, n_trials: int, ppy: int = 365, train: int = 365, test: int = 90,
          embargo: int = 3, pick: int = 3) -> tuple[Verdict, dict]:
    """R, Rs: [varianti, giorni] netti a costi base e a costi di stress. La scelta dei parametri usa sempre i costi base."""
    wf = walk_forward(R, days, train=train, test=test, embargo=embargo, pick=pick)
    oos, od = wf["oos"], wf["days"]
    # stesso percorso di scelte, ma pagato a costi di stress
    st = np.full(len(days), np.nan)
    for c in wf["chosen"]:
        s = int(np.searchsorted(days, c["day"]))
        st[s:s + test] = Rs[c["best"], s:s + test].mean(0)
    st = st[np.isfinite(st)]
    fam = np.array([r.mean() / r.std(ddof=1) if r.std() > 0 else 0.0 for r in R])
    yr = np.array([1970 + int(d // 365.2425) for d in od])
    ys = {int(y): round(float(oos[yr == y].sum()), 4) for y in np.unique(yr) if (yr == y).sum() > 40}
    mc = monte_carlo(oos, ppy)
    y1 = monte_carlo(oos[-min(len(oos), 3 * ppy):], ppy)          # solo il regime recente
    rng = np.random.default_rng(3)
    k = ppy // 20 + 1
    idx = (rng.integers(0, max(1, len(oos) - 20), (4000, k))[:, :, None] + np.arange(20)).reshape(4000, -1)[:, :ppy] % len(oos)
    ploss = float((oos[idx].sum(1) < 0).mean())
    m = {**summary(oos, ppy), "stress_sharpe": round(sharpe(st, ppy), 3), "dsr": round(deflated(oos, fam, n_trials), 3), "trials": n_trials,
         "variants": len(R), "plateau": round(float((fam > 0).mean()), 2), "median_is_sharpe": round(float(np.median(fam)) * ppy**0.5, 2),
         "years_pnl": ys, "p_loss_1y": round(ploss, 3), "mc_dd_p95": round(mc["dd_p95"], 3), "mc_sharpe_p05": round(mc["sharpe_p05"], 2),
         "recent_sharpe": round(sharpe(oos[-ppy:], ppy), 2), "recent3y_sharpe_p05": round(y1["sharpe_p05"], 2)}
    f = []
    if m["sharpe"] < MIN_OOS_SHARPE:
        f.append(f"Sharpe fuori campione {m['sharpe']} < {MIN_OOS_SHARPE}")
    if m["stress_sharpe"] < MIN_STRESS_SHARPE:
        f.append(f"Sharpe a costi di stress {m['stress_sharpe']} < {MIN_STRESS_SHARPE}")
    if m["dsr"] < MIN_DSR:
        f.append(f"Sharpe deflazionato per {n_trials} tentativi {m['dsr']} < {MIN_DSR}")
    if ys and np.mean([v > 0 for v in ys.values()]) < MIN_POS_YEARS:
        f.append(f"solo {sum(v > 0 for v in ys.values())} anni positivi su {len(ys)}")
    if ploss > MAX_P_LOSS_1Y:
        f.append(f"probabilità di perdere in un anno {ploss:.0%} > {MAX_P_LOSS_1Y:.0%}")
    if m["plateau"] < MIN_PLATEAU:
        f.append(f"solo {m['plateau']:.0%} delle varianti è in utile: risultato isolato")
    return Verdict(name, not f, f, m), {"oos": oos, "days": od, "stress": st, "chosen": wf["chosen"]}


def record(v: Verdict) -> None:
    REG.parent.mkdir(parents=True, exist_ok=True)
    with REG.open("a") as f:
        f.write(json.dumps(asdict(v), default=float) + "\n")


def show(v: Verdict) -> str:
    m = v.metrics
    return (f"{'PASSA ' if v.passed else 'SCARTA'} {v.name:14s} OOS {m['sharpe']:6.2f} | stress {m['stress_sharpe']:6.2f} | DSR {m['dsr']:.2f} | "
            f"anni {m['years_pnl']} | P(perdita 1a) {m['p_loss_1y']:.0%} | DD MC95 {m['mc_dd_p95']:.0%} | ultimo anno {m['recent_sharpe']:.2f}"
            + ("" if v.passed else "\n         motivi: " + "; ".join(v.fails)))
