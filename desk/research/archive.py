"""L'archivio delle formule provate: conti per esito e tetto alla dimensione. Senza dipendenze pesanti, lo legge anche la dashboard."""
from __future__ import annotations

import contextlib
import sqlite3
from pathlib import Path


def stages(c: sqlite3.Connection) -> dict[str, int]:
    """Quante formule per esito, comprese quelle già tolte dall'archivio."""
    out = dict(c.execute("SELECT stage,count(*) FROM trials GROUP BY stage").fetchall())
    for k, v in c.execute("SELECT k,v FROM meta WHERE k LIKE 'tolte:%'").fetchall():
        out[k[6:]] = out.get(k[6:], 0) + int(v)
    return out


def prune(c: sqlite3.Connection, most: int = 400_000, keep: int = 200_000) -> int:
    """Oltre `most` formule toglie le bocciate peggiori. Il loro numero resta nel conto dei tentativi, che alza la soglia per tutte le altre."""
    if c.execute("SELECT count(*) FROM trials").fetchone()[0] <= most:
        return 0
    try:
        c.execute("BEGIN IMMEDIATE")                             # l'altra fabbrica aspetta, e poi trova il lavoro già fatto
        n = c.execute("SELECT count(*) FROM trials").fetchone()[0]
        if n > most:
            c.execute("CREATE TEMP TABLE via AS SELECT rowid AS r, stage FROM trials WHERE stage NOT IN ('PAPER','NO_HOLDOUT','RITIRATA','CANDIDATA') ORDER BY fit LIMIT ?", (n - keep,))
            per = c.execute("SELECT stage,count(*) FROM via GROUP BY stage").fetchall()
            c.execute("DELETE FROM trials WHERE rowid IN (SELECT r FROM via)")
            c.execute("DROP TABLE via")
            for k, v in [("prior", sum(x[1] for x in per))] + [(f"tolte:{s}", v) for s, v in per]:
                c.execute("INSERT INTO meta VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=v+excluded.v", (k, v))
        c.commit()
        return n - c.execute("SELECT count(*) FROM trials").fetchone()[0]
    except sqlite3.OperationalError:                             # archivio occupato: si riprova fra cinque minuti
        c.rollback()
        return 0


def lean(src: Path, dst: Path) -> None:
    """Una copia con tutte le formule, in ordine di arrivo e senza indici: così ciò che c'era già resta identico e di nuovo c'è solo la coda.

    Gli indici li rifà `index` quando la fabbrica riapre l'archivio.
    """
    with contextlib.closing(sqlite3.connect(f"file:{dst}?mode=rwc", uri=True, isolation_level=None)) as c:
        c.execute("PRAGMA journal_mode=OFF")
        c.execute("PRAGMA synchronous=OFF")
        c.execute("ATTACH ? AS a", (f"file:{src}?mode=rw",))
        c.execute("BEGIN")                                       # le due tabelle devono essere dello stesso istante
        cols = ",".join(f"{n} {t}" for _, n, t, *_ in c.execute("PRAGMA a.table_info(trials)").fetchall())
        c.execute(f"CREATE TABLE trials({cols})")
        c.execute("INSERT INTO trials SELECT * FROM a.trials ORDER BY rowid")
        c.execute("CREATE TABLE meta(k TEXT PRIMARY KEY, v REAL)")
        c.execute("INSERT INTO meta SELECT * FROM a.meta ORDER BY k")
        c.execute("COMMIT")


def index(c: sqlite3.Connection) -> None:
    """Gli indici dell'archivio. In uno arrivato da un'altra macchina manca anche quello che dice se una formula è già stata provata."""
    if not any(x[2] for x in c.execute("PRAGMA index_list(trials)").fetchall()):
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS i_key ON trials(key)")
    c.execute("CREATE INDEX IF NOT EXISTS i_fit ON trials(fit)")
    c.execute("CREATE INDEX IF NOT EXISTS i_stage ON trials(stage)")
