"""Contabilità interna, indipendente dal motore di esecuzione.

Equity = capitale iniziale + realizzato (al netto di fee e funding) + non realizzato, con le
posizioni valutate al prezzo a cui si potrebbero chiudere: long al bid, short all'ask.
Tenere un secondo libro serve a scoprire se il conto simulato (o l'exchange) diverge.
"""
from __future__ import annotations

from dataclasses import asdict

from .types import Fill, Instrument, Mark, Pos


class Ledger:
    def __init__(self, capital: float):
        self.capital = float(capital)
        self.instruments: dict[str, Instrument] = {}
        self.marks: dict[str, Mark] = {}
        self.pos: dict[tuple[str, str], Pos] = {}     # (strategia, strumento)
        self.net: dict[str, float] = {}               # strumento -> quantità netta
        self.closed_pnl: dict[str, float] = {}        # strategia -> realizzato degli episodi già chiusi
        self.stats: dict[str, dict] = {}              # strategia -> fee, funding, turnover, fill
        self.episodes: list[dict] = []                # round trip chiusi, letti dall'allocatore

    # ---------------------------------------------------------------- mercato
    def add_instrument(self, ins: Instrument) -> None:
        self.instruments[ins.id] = ins
        self.marks.setdefault(ins.id, Mark())

    def on_mark(self, iid: str, bid: float, ask: float, ts: float) -> None:
        m = self.marks.get(iid)
        if m is None:
            m = self.marks[iid] = Mark()
        if bid > 0:
            m.bid = bid
        if ask > 0:
            m.ask = ask
        m.ts = ts

    def exit_px(self, iid: str, qty: float) -> float:
        m = self.marks[iid]
        px = m.bid if qty > 0 else m.ask
        return px if px > 0 else m.mid

    # ---------------------------------------------------------------- eventi
    def on_fill(self, f: Fill) -> dict | None:
        """Applica un fill. Ritorna l'episodio se la posizione della strategia è tornata a zero."""
        key = (f.strategy, f.instrument)
        p = self.pos.get(key)
        if p is None:
            p = self.pos[key] = Pos()
        signed = f.side * f.qty
        old = p.qty
        if old == 0:
            p.opened = f.ts
        if old == 0 or (old > 0) == (signed > 0):
            p.avg = (p.avg * abs(old) + f.px * f.qty) / (abs(old) + f.qty)
            p.qty = old + signed
        else:
            closing = min(abs(old), f.qty)
            p.realized += closing * (f.px - p.avg) * (1 if old > 0 else -1)
            p.qty = old + signed
            if abs(signed) > abs(old) + 1e-12:   # inversione: il resto apre al nuovo prezzo
                p.avg = f.px
        p.realized -= f.fee
        p.fees += f.fee
        p.n_fills += 1
        p.turnover += f.qty * f.px
        self.net[f.instrument] = self.net.get(f.instrument, 0.0) + signed
        if abs(self.net[f.instrument]) < 1e-12:
            self.net[f.instrument] = 0.0
        s = self.stats.setdefault(f.strategy, {"fees": 0.0, "funding": 0.0, "turnover": 0.0, "fills": 0, "maker": 0})
        s["fees"] += f.fee
        s["turnover"] += f.qty * f.px
        s["fills"] += 1
        s["maker"] += int(f.maker)
        if abs(p.qty) * f.px < 1e-6:
            return self._close(key, p, f.ts)
        return None

    def _close(self, key: tuple[str, str], p: Pos, ts: float) -> dict:
        strat, iid = key
        self.closed_pnl[strat] = self.closed_pnl.get(strat, 0.0) + p.realized
        ep = {"strategy": strat, "instrument": iid, "opened": p.opened, "closed": ts, "net": p.realized,
              "fees": p.fees, "funding": p.funding, "turnover": p.turnover, "fills": p.n_fills,
              "bps": 1e4 * p.realized / (p.turnover / 2) if p.turnover else 0.0}
        self.episodes.append(ep)
        del self.pos[key]
        return ep

    def on_funding(self, iid: str, rate: float, ref_px: float) -> float:
        """Addebita il funding del periodo: chi è long paga se il tasso è positivo."""
        tot = 0.0
        for (strat, i), p in self.pos.items():
            if i == iid and p.qty:
                cost = p.qty * ref_px * rate
                self.charge(strat, iid, cost)
                tot += cost
        return tot

    def charge(self, strat: str, iid: str, cost: float) -> None:
        """Funding a carico di una posizione. Se nel frattempo è stata chiusa, lo paga la strategia."""
        p = self.pos.get((strat, iid))
        if p is None:
            self.closed_pnl[strat] = self.closed_pnl.get(strat, 0.0) - cost
        else:
            p.realized -= cost
            p.funding += cost
        s = self.stats.setdefault(strat, {"fees": 0.0, "funding": 0.0, "turnover": 0.0, "fills": 0, "maker": 0})
        s["funding"] += cost

    def on_income(self, strat: str, usd: float) -> None:
        """Entrate che non nascono da un trade: premi di liquidità, rimborsi."""
        self.closed_pnl[strat] = self.closed_pnl.get(strat, 0.0) + usd
        s = self.stats.setdefault(strat, {"fees": 0.0, "funding": 0.0, "turnover": 0.0, "fills": 0, "maker": 0})
        s["rewards"] = s.get("rewards", 0.0) + usd

    def settle(self, iid: str, value: float, ts: float) -> list[dict]:
        """Risoluzione di un contratto binario o a scadenza: chiude tutte le posizioni a `value` senza fee."""
        out = []
        for (strat, i), p in list(self.pos.items()):
            if i == iid and p.qty:
                ep = self.on_fill(Fill(strat, iid, -1 if p.qty > 0 else 1, abs(p.qty), value, 0.0, ts))
                if ep:
                    out.append(ep)
        return out

    # ---------------------------------------------------------------- valutazione
    def unrealized(self, strat: str | None = None) -> float:
        return sum(p.qty * (self.exit_px(i, p.qty) - p.avg) for (s, i), p in self.pos.items()
                   if p.qty and (strat is None or s == strat))

    def strategy_pnl(self, strat: str) -> float:
        open_real = sum(p.realized for (s, _), p in self.pos.items() if s == strat)
        return self.closed_pnl.get(strat, 0.0) + open_real + self.unrealized(strat)

    def equity(self) -> float:
        open_real = sum(p.realized for p in self.pos.values())
        return self.capital + sum(self.closed_pnl.values()) + open_real + self.unrealized()

    def funding_paid(self) -> float:
        return sum(s["funding"] for s in self.stats.values())

    def strategies(self) -> list[str]:
        return sorted({s for s, _ in self.pos} | set(self.closed_pnl) | set(self.stats))

    # ---------------------------------------------------------------- persistenza
    def dump(self) -> dict:
        return {"capital": self.capital, "closed_pnl": self.closed_pnl, "stats": self.stats,
                "pos": [[s, i, asdict(p)] for (s, i), p in self.pos.items()],
                "marks": {i: [m.bid, m.ask, m.ts] for i, m in self.marks.items() if m.ts}}

    def load(self, d: dict) -> None:
        self.capital = d["capital"]
        self.closed_pnl = dict(d["closed_pnl"])
        self.stats = dict(d["stats"])
        self.pos = {(s, i): Pos(**p) for s, i, p in d["pos"]}
        self.net = {}
        for (_, i), p in self.pos.items():
            self.net[i] = self.net.get(i, 0.0) + p.qty
        for i, (b, a, t) in d.get("marks", {}).items():
            self.marks[i] = Mark(b, a, t)
