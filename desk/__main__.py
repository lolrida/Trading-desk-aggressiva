"""Comandi del desk.

  python -m desk up                          avvia tutto e resta in primo piano
  python -m desk down                        ferma tutto salvando lo stato
  python -m desk status                      fotografia del momento
  python -m desk salute                      dice se manca qualcosa fra i servizi che dovrebbero girare
  python -m desk kill --motivo "..."         chiude tutto e blocca, subito
  python -m desk rearm --motivo "..."        riarma dopo un kill (almeno 10 caratteri di motivo)
  python -m desk telefono                    link e codice QR per mettere l'app su un telefono
  python -m desk trasloco                    prepara il desk a spostarsi su un'altra macchina e dà il codice
  python -m desk arriva                      sulla macchina nuova: riceve il desk
  python -m desk go-live                     autorizzazione scritta a operare con denaro reale
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

import orjson

ROOT = Path(__file__).resolve().parents[1]


def states() -> list[dict]:
    ss = []
    for f in sorted((ROOT / "var/state").glob("status-*.json")):
        try:
            ss.append(orjson.loads(f.read_bytes()))
        except (OSError, orjson.JSONDecodeError):
            pass
    return ss


def closing(wait: float = 30.0) -> int:
    """Dopo un kill aspetta che i nodi chiudano, e dice com'è andata davvero."""
    from .monitor.watchdog import crumb
    t0 = time.time()
    left: dict[str, int] = {}
    print("kill-switch richiesto, chiudo tutto...", flush=True)
    while time.time() - t0 < wait:
        time.sleep(0.5)
        ss = states()
        run = [s for s in ss if time.time() - s["wall"] < 15]
        left = {s["name"]: n for s in ss if (n := sum(not crumb(p) for p in s["positions"]))}       # anche dei nodi che non rispondono
        if not run:
            print(f"nessun nodo è in funzione: le {sum(left.values())} posizioni salvate si chiudono al prossimo avvio")
            return 1
        if not left and all(s["kill"] and s["wall"] > t0 for s in run):
            print(f"tutto chiuso entro {time.time() - t0:.0f} secondi")
            return 0
    print(f"dopo {wait:.0f} secondi restano aperte: " + (", ".join(f"{n} posizioni su {k}" for k, n in left.items()) or "nessuna, ma un nodo non ha confermato il blocco"))
    print("Il desk continua a provare. Le azioni si vendono solo a borsa aperta.")
    return 1


def day_locked(now: float) -> bool:
    """La perdita di giornata non si azzera riarmando: finché è oltre il limite, il desk si bloccherebbe di nuovo."""
    from .core.limits import DESK_LIMITS
    ss = [s for s in states() if s["wall"] // 86400 == now // 86400]
    return any(-sum(s["day_pnl"] for s in xs) >= DESK_LIMITS.max_daily_loss * sum(s["equity"] - s["day_pnl"] for s in xs) for xs in [[s] for s in ss] + [ss] if xs)


def show() -> int:
    from .monitor.watchdog import blind
    ss = states()
    if not ss:
        print("nessuno stato: il desk non è mai partito")
        return 1
    E, C, day = (sum(s[k] for s in ss) for k in ("equity", "capital", "day_pnl"))
    kill = next((s["kill"] for s in ss if s["kill"]), None)
    print(f"EQUITY TOTALE ${E:,.2f}  oggi {day:+,.2f}  da inizio {E - C:+,.2f} ({E / C - 1:+.2%})   " + (f"KILL-SWITCH SCATTATO: {kill}" if kill else "kill-switch armato, non scattato"))
    for s in ss:
        age, x, e, c = time.time() - s["wall"], s["exposure"], s["equity"], s["counts"]
        print(f"\n== {s['name']} ({s['mode']}, {'FERMO da %.0fs' % age if age > 15 else 'nessun prezzo da %.0f minuti' % (blind(s) / 60) if blind(s) else 'in funzione'})  ${e:,.2f}  leva {x['gross'] / e:.2f}x  rischio {x['heat'] / e:.2%}  "
              f"ordini {c['orders']}  fill {c['fills']}  rifiuti {c['rejects']}  errori {s['errors']}  ritardo {s['latency_ms']} ms")
        print(f"{'strategia':12s} {'stadio':11s} {'size':>5s} {'P&L':>10s} {'fee':>8s} {'funding':>8s} {'premi':>8s} {'scambiato':>12s} {'netto bps':>9s} {'fill':>6s} {'oss.':>5s} {'t':>6s}")
        for a in s["strategies"]:
            nb = "-" if a["net_bps"] is None else f"{a['net_bps']:+.2f}"
            print(f"{a['name']:12s} {a['stage']:11s} {a['mult']:4.2f}x {a['pnl']:+10.2f} {a['fees']:8.2f} {a['funding']:+8.2f} {a.get('rewards', 0):+8.2f} {a['turnover']:12,.0f} {nb:>9s} {a['fills']:6d} "
                  f"{a['n']:5d} {format(a['t'], '+6.2f') if a['n'] >= 10 else '     -'}{'  FERMA: ' + a['disabled'] if a['disabled'] else ''}")
        if s.get("rewards"):
            r = s["rewards"]
            print(f"premi Polymarket: maturati oggi ${r['accrued']:.2f} (pagabili ${r['accrued_ok']:.2f}), ritmo attuale ${r['rate_day']:.0f}/giorno su {r['scoring']}/{r['markets']} mercati, pagati ${r['paid']:.2f}")
        for p in sorted(s["positions"], key=lambda p: -abs(p["notional"]))[:12]:
            print(f"  {p['strategy']:10s} {p['instrument'][:60]:60s} {p['notional']:+11,.0f} USD  {p['unreal']:+8.2f}")
        if len(s["positions"]) > 12:
            print(f"  ... e altre {len(s['positions']) - 12} posizioni")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="python -m desk", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    u = sub.add_parser("up")
    u.add_argument("--only", nargs="*", help="solo alcuni servizi")
    sub.add_parser("down")
    sub.add_parser("status")
    for c in ("kill", "rearm"):
        k = sub.add_parser(c)
        k.add_argument("--motivo", required=True)
    t = sub.add_parser("telefono", help="l'app sul telefono: senza opzioni dà il link per abbinarne uno")
    g = t.add_mutually_exclusive_group()
    g.add_argument("--prepara", nargs=2, metavar=("INDIRIZZO", "CHIAVE"), help="collega il desk al ponte in cloud: indirizzo e chiave pubblicabile del progetto Supabase")
    g.add_argument("--elenco", action="store_true", help="i dispositivi abbinati")
    g.add_argument("--scollega", metavar="NOME", help="toglie un dispositivo")
    g.add_argument("--prova", action="store_true", help="manda una notifica di prova a tutti")
    v = sub.add_parser("trasloco", help="sposta il desk su un'altra macchina: senza opzioni prepara la copia e dà il codice")
    g = v.add_mutually_exclusive_group()
    g.add_argument("--stato", action="store_true", help="a che punto è")
    g.add_argument("--annulla", action="store_true", help="il codice non vale più, e la copia sul ponte si cancella")
    r = sub.add_parser("arriva", help="su una macchina nuova: riceve il desk. Il codice si incolla quando lo chiede")
    r.add_argument("--sostituisci", action="store_true", help="anche se qui c'è già un desk: la sua storia si mette da parte")
    sub.add_parser("salute", help="dice se manca qualcosa. Esce con 0 se va tutto da almeno un minuto, 10 se sta partendo, 11 se qualcosa continua a cadere, 1 se è spento")
    w = sub.add_parser("avvisa", help="manda un avviso ai telefoni e nelle chat collegate")
    w.add_argument("testo")
    w.add_argument("--titolo", default="")
    sub.add_parser("go-live")
    a = ap.parse_args()
    from .core.killswitch import KillSwitch
    from .ops import place
    if a.cmd not in ("arriva", "go-live") and not (a.cmd == "trasloco" and a.stato) and (gone := place.farewell(ROOT / "var")):
        print(gone)                                          # soprattutto per kill: un blocco chiesto alla macchina sbagliata non deve sembrare riuscito
        return place.MOVED
    if a.cmd == "up":
        from .ops.supervisor import run
        return run(a.only)
    elif a.cmd == "down":
        from .ops.supervisor import down
        print("fermato" if down() else "non era in funzione")
    elif a.cmd == "status":
        return show()
    elif a.cmd == "salute":
        from .ops.supervisor import health
        code, what = health()
        print("\n".join(what) or "tutti i servizi sono in funzione")
        return code
    elif a.cmd == "avvisa":
        from .monitor.alerts import Alerts
        Alerts().send(a.testo, "ATTENZIONE", title=a.titolo)
        for t in threading.enumerate():                      # parte in un altro filo, che finirebbe con noi
            if t is not threading.current_thread():
                t.join(60)
    elif a.cmd == "kill":
        (ROOT / "var").mkdir(exist_ok=True)
        (ROOT / "var/KILL").write_text(a.motivo)
        return closing()
    elif a.cmd == "rearm":
        k = KillSwitch()
        if not k.tripped and not k.manual_file.exists():
            print("il kill-switch non è scattato: niente da riarmare")
            return 1
        now = time.time()
        if day_locked(now):
            print(f"la perdita di oggi è oltre il limite: il desk si bloccherebbe di nuovo. Riarma dopo la mezzanotte UTC, fra {24 - now % 86400 / 3600:.1f} ore")
            return 1
        try:
            k.rearm(a.motivo)
        except ValueError as e:
            print(e)
            return 1
        print("riarmato. Il nodo va riavviato: python -m desk down, poi up")
    elif a.cmd == "telefono":
        from .monitor.phone import command
        return command(a.prepara, a.elenco, a.scollega, a.prova)
    elif a.cmd == "trasloco":
        from .ops.move import command as move
        return move(a.stato, a.annulla)
    elif a.cmd == "arriva":
        from .ops.move import receive
        return receive(a.sostituisci)
    elif a.cmd == "go-live":
        from .core.gate import LiveNotAuthorized, authorize_interactive
        try:
            authorize_interactive()
        except LiveNotAuthorized as e:
            print(f"rifiutato: {e}")
            return 1
        print("autorizzazione registrata per 24 ore. In questo repository non esiste ancora un client di ordini reali: resta tutto in paper.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
