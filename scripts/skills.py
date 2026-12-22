#!/usr/bin/env python3
"""Le skill di Claude prese da altri repository: quali, a quale versione, e se le copie sono ancora quelle registrate.

    python3 scripts/skills.py                 cosa c'è e cosa si può accendere
    python3 scripts/skills.py attiva expo     scarica una raccolta in .claude/skills
    python3 scripts/skills.py spegni expo     la toglie
    python3 scripts/skills.py verifica        confronta le copie con le impronte registrate

Una skill è un foglio di istruzioni che Claude segue: una raccolta nuova o aggiornata si legge prima di registrarla in git.
Per aggiornare si cambia il commit nella tabella, si rifà `attiva` e si leggono le differenze.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / ".claude/skills"
LOCK = ROOT / ".claude/skills.lock.json"
METODO = ("test-driven-development", "debugging-and-error-recovery", "security-and-hardening", "source-driven-development",
          "spec-driven-development", "planning-and-task-breakdown", "constraint-driven-development")

# raccolta: repository, commit, licenza, cartelle, a cosa serve
RACCOLTE: dict[str, tuple[str, str, str, tuple[str, ...], str]] = {
    "agent-skills": ("addyosmani/agent-skills", "6d9652ef3c1d10676d2bd61284e66c86cd3c6b41", "MIT", tuple(f"skills/{x}" for x in METODO), "metodo di lavoro: prove, errori, sicurezza, fonti"),
    "playwright-cli": ("microsoft/playwright-cli", "e21cc1fbaaff0f57dedc4e1a07f174978f729403", "Apache-2.0", ("skills/playwright-cli",), "pilota un browser vero"),
    "humanizer": ("blader/humanizer", "772ddef05eaca885ea74a24eb3ff56c96a200a3b", "MIT", ("skills/humanizer",), "toglie ai testi in inglese il tono da macchina"),
    "stripe": ("stripe/ai", "a5ce32a26dfa46cc41835fb33dbbf0b1d7443618", "MIT", ("skills/stripe-best-practices",), "pagamenti"),
    "supabase": ("supabase/agent-skills", "c9be0e931b7930f7d02126d04774d904c381e7d7", "MIT", ("skills/*",), "database Supabase e Postgres"),
    "expo": ("expo/skills", "759923e0f388dbdab41d014a47fbf87a74bf6621", "MIT", ("plugins/expo/skills/*",), "app per telefono"),
    "scroll-craft": ("nateherkai/scroll-craft", "75d81f74e83692add18cd7a8a8e078b8a887a579", "MIT", ("plugins/nateherk-design/skills/scroll-craft",), "pagine web animate"),
    "hyperframes": ("heygen-com/hyperframes", "a7735dba5dfd6a8a2a87d4bd3fcae2b26f3dca49", "Apache-2.0", ("skills/*",), "video; il suo programma manda statistiche d'uso, salvo spegnerle"),
    "openseo": ("every-app/open-seo", "0c8af8d291f42416aa86535eaf107b08538eaae0", "MIT", ("plugins/openseo/skills/*",), "ricerche per i motori di ricerca; dati a pagamento"),
    "gws": ("googleworkspace/cli", "a03c82b813732736e64d62910fd98f48b01a40c7", "Apache-2.0", ("skills/*",), "Gmail, Drive e Calendar; serve un progetto Google Cloud"),
}


def leggi() -> dict[str, dict]:
    return json.loads(LOCK.read_text()) if LOCK.exists() else {}


def scrivi(lock: dict[str, dict]) -> None:
    LOCK.write_text(json.dumps(lock, indent=1, sort_keys=True) + "\n")


def impronta(d: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(x for x in d.rglob("*") if x.is_file()):
        h.update(f"{f.relative_to(d).as_posix()}\0{f.stat().st_size}\0".encode() + f.read_bytes())
    return h.hexdigest()


def verifica() -> list[str]:
    """Cosa non torna, una riga per skill. Le skill scritte in casa non sono registrate e non contano."""
    return [f"{n}: {'manca' if not (DIR / n).is_dir() else 'diversa da quella registrata'}" for n, v in leggi().items()
            if not (DIR / n).is_dir() or impronta(DIR / n) != v["sha256"]]


def spegni(nome: str) -> list[str]:
    lock = leggi()
    mie = [n for n, v in lock.items() if v["raccolta"] == nome]
    if toccate := [n for n in mie if (DIR / n).is_dir() and impronta(DIR / n) != lock[n]["sha256"]]:
        sys.exit(f"modificate a mano, non le tocco: {', '.join(toccate)}")
    for n in mie:
        shutil.rmtree(DIR / n, ignore_errors=True)
        del lock[n]
    scrivi(lock)
    return mie


def attiva(nome: str) -> list[str]:
    repo, sha, licenza, cartelle, _ = RACCOLTE[nome]
    with tempfile.TemporaryDirectory() as t:
        T = Path(t)
        for cmd in (["init", "-q"], ["fetch", "-q", "--depth", "1", f"https://github.com/{repo}", sha], ["checkout", "-q", "FETCH_HEAD"]):
            subprocess.run(["git", "-C", t, *cmd], check=True)
        src = sorted(p for c in cartelle for p in T.glob(c) if (p / "SKILL.md").is_file())
        if not src or any(x.is_symlink() for p in src for x in [p, *p.rglob("*")]):
            sys.exit(f"{repo}: cartelle non trovate, oppure con collegamenti che puntano altrove. Non copio niente")
        if doppie := [p.name for p in src if (DIR / p.name).exists() and leggi().get(p.name, {}).get("raccolta") != nome]:
            sys.exit(f"esiste già un'altra skill con questo nome: {', '.join(doppie)}")
        spegni(nome)
        lock = leggi()
        for p in src:
            d = DIR / p.name
            shutil.copytree(p, d)
            for f in (*T.glob("LICENSE*"), *T.glob("NOTICE*")):
                if not (d / f.name).exists():
                    shutil.copyfile(f, d / f.name)
            lock[p.name] = {"raccolta": nome, "repository": repo, "commit": sha, "licenza": licenza, "sha256": impronta(d)}
        scrivi(lock)
    return [p.name for p in src]


def main() -> int:
    match sys.argv[1:]:
        case []:
            lock = leggi()
            for n, (repo, sha, licenza, _, uso) in RACCOLTE.items():
                k = sum(v["raccolta"] == n for v in lock.values())
                print(f"{f'accesa ({k})' if k else 'spenta':11s} {n:15s} {repo:27s} {sha[:7]}  {licenza:10s}  {uso}")
        case ["verifica"]:
            bad = verifica()
            print("\n".join(bad) or f"{len(leggi())} skill di terzi, tutte identiche a quelle registrate")
            return 1 if bad else 0
        case ["attiva" | "spegni" as cosa, nome] if nome in RACCOLTE:
            fatte = attiva(nome) if cosa == "attiva" else spegni(nome)
            print(f"{'accese' if cosa == 'attiva' else 'spente'}: {', '.join(fatte) or 'nessuna'}")
            if cosa == "attiva":
                codice = [f for n in fatte for f in (DIR / n).rglob("*") if f.suffix in (".py", ".sh", ".js", ".mjs", ".cjs", ".ts")]
                print(f"Leggile prima di registrarle in git{f': contengono anche {len(codice)} programmi' if codice else ''}.")
        case _:
            print(__doc__)
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
