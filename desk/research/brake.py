"""Freno sul rischio totale: la prova sullo storico e l'anno di partenza per il desk (config/freno.json).

Regola scritta prima della prova: ogni giorno si stima l'oscillazione del desk dai rendimenti delle strategie nei 365 giorni
prima, alle taglie del momento. Oltre l'1,2% al giorno tutte le taglie scendono in proporzione, e non salgono mai.
Due criteri, con le strategie a taglia piena: i giorni oltre -4% (il blocco del desk) calano almeno dell'80%, e il
rendimento diviso il calo massimo non peggiora.

Esito: il primo è superato (da 57 a 7), il secondo è mancato di poco (da 4,33 a 4,26). È un'assicurazione contro i giorni
che fermerebbero il desk, non un guadagno: a taglia piena costa parecchio, alle taglie di partenza quasi nulla.

Provata e scartata la variante che stima l'oscillazione moneta per moneta, dai pesi del giorno: taglia proprio quando le
strategie rendono di più (rendimento su calo massimo da 4,4 a 2,7).

    python -m desk.research.brake            # la prova
    python -m desk.research.brake --scrivi   # e aggiorna config/freno.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from ..core.brake import DAYS, Brake
from ..core.limits import DESK_LIMITS
from ..swarm import study
from ..swarm.agents import Ctx, committee
from . import crash
from .factory import MOM, MOM_CFG
from .lab import Cfg, Lab, load_binance, norm
from .stats import max_dd, sharpe

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "config/freno.json"
WARM = 62                                                  # giorni iniziali senza finestre piene
MIX = {"taglie di adesso": {"momentum": 0.4, "fabbrica": 0.2, "sciame": 0.2, "rimbalzo": 0.2},
       "tutte a taglia piena": {"momentum": 0.8, "fabbrica": 0.8, "sciame": 0.8, "rimbalzo": 0.2}}


def series() -> pd.DataFrame:
    """Rendimenti giornalieri netti di ogni strategia sul proprio nozionale. Indice: giorni dal 1970."""
    al = [x for x in json.loads((ROOT / "config/fabbrica.json").read_text())["formule"] if x["stage"] == "PAPER"]
    parts = []
    for folder, name in (("data/binance_holdout", "holdout"), ("data/binance", "search")):
        lab = Lab(load_binance(folder, name), 300)
        parts.append(pd.DataFrame({"momentum": lab.daily(MOM, MOM_CFG)[0], "fabbrica": np.mean([lab.daily(norm(x["expr"]), Cfg(**x["cfg"]))[0] for x in al], axis=0)}, lab.days())[WARM:])
    days, E, F, raw = study.market()
    com = committee(Ctx(days, raw))[1]
    D = pd.concat(parts).join(pd.Series(0.5 * sum(study.pnl(com[a], E[a], F[a]) for a in E), days, name="sciame"), how="inner")
    d, r, _ = crash.portfolio(crash.universe(), crash.funding())
    rb = pd.Series(r.sum(axis=1), (d - pd.Timestamp("1970-01-01")).days, name="rimbalzo")
    return D.join(rb).fillna({"rimbalzo": 0.0}).dropna()


def run(D: pd.DataFrame, size: dict[str, float]) -> tuple[np.ndarray, np.ndarray]:
    """(rendimenti del desk senza freno, freno di ogni giorno). Il freno del giorno usa solo i giorni prima."""
    raw = sum(D[k].to_numpy() * v for k, v in size.items())
    X, w = D[list(size)].to_numpy(), np.array(list(size.values()))
    b = Brake(DESK_LIMITS.target_daily_vol, {k: {} for k in size})
    k = np.ones(len(D))
    for i in range(90, len(D)):
        C = np.cov(X[max(0, i - DAYS):i], rowvar=False, bias=True)
        b._cov = {(p, q): C[m, n] for m, p in enumerate(size) for n, q in enumerate(size)}
        k[i] = b.scale(dict(zip(size, w)))
    return raw, k


def main() -> int:
    D = series()
    for name, size in MIX.items():
        r, k = run(D, size)
        z = r * k - np.abs(np.diff(k, prepend=1.0)) * sum(size.values()) * 7e-4                 # cambiare taglia costa
        for t, y in (("senza freno", r), ("col freno", z)):
            print(f"{name:21s} {t:12s} {y.mean() * 365:+5.0%} l'anno, calo {max_dd(y):4.0%}, Sharpe {sharpe(y, 365):.2f}, giorni oltre -2% {(y < -0.02).sum():3d}, oltre -4% {(y < -0.04).sum():2d}")
        print(f"{'':21s} taglia media {k.mean():.0%}, frenato {(k < 1).mean():.0%} dei giorni")
        few, fair = (z < -0.04).sum() <= 0.2 * (r < -0.04).sum(), z.mean() / max_dd(z) >= r.mean() / max_dd(r)
        print(f"{'':21s} rendimento su calo {r.mean() * 365 / max_dd(r):.2f} -> {z.mean() * 365 / max_dd(z):.2f}")
    print(f"a taglia piena: giorni oltre -4% {'superato' if few else 'mancato'}, rendimento su calo {'superato' if fair else 'mancato'}")
    if "--scrivi" in sys.argv:
        t = D[-DAYS:]
        assert (np.diff(t.index) == 1).all()
        OUT.write_text(json.dumps({"nota": "Rendimenti giornalieri netti di ogni strategia sul proprio nozionale, dallo storico. Li scrive desk.research.brake; dal = giorni dal 1970.",
                                   "strategie": {c: {"dal": int(t.index[0]), "r": [round(float(v), 6) for v in t[c]]} for c in t}}, ensure_ascii=False, indent=None) + "\n")
        print("scritto", OUT.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
