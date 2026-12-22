"""L'archivio delle formule provate: conti per esito e tetto alla dimensione. Senza dipendenze pesanti, lo legge anche la dashboard."""
from __future__ import annotations

import sqlite3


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
