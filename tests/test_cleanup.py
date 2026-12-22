"""Un desk acceso per mesi non deve riempire il disco, e pulendo non deve perdere il registro delle decisioni."""
import gzip
import os

from desk.monitor import watchdog
from desk.ops import cleanup, supervisor

D = cleanup.DAY


def put(f, n, age, now):
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"x" * n)
    os.utime(f, (now - age, now - age))
    return f


def test_tape_drops_the_oldest_first(tmp_path):
    now = 1e9
    fs = [put(tmp_path / f"catalog/data/quotes/A/{i}.parquet", 40_960, 100 - i, now) for i in range(10)]
    busy = put(tmp_path / "stream/run/A.feather", 40_960, 999, now)
    assert cleanup.tape(tmp_path, 10 * 40_960) == 0
    assert cleanup.tape(tmp_path, 5 * 40_960) == 6 * 40_960                       # si scende un po' sotto il tetto
    assert [f.exists() for f in fs] == [False] * 6 + [True] * 4 and busy.exists()     # i più vecchi, mai il file in scrittura
    assert cleanup.tape(tmp_path / "manca", 0) == 0


def test_journal_is_compressed_not_lost(tmp_path):
    now = 1e9
    a, b = put(tmp_path / "desk-1.jsonl", 5000, 3 * D, now), put(tmp_path / "desk-2.jsonl", 10, D, now)
    c = put(tmp_path / "desk-0.jsonl.gz", 10, 400 * D, now)
    assert cleanup.journal(tmp_path, now) == 2
    z = tmp_path / "desk-1.jsonl.gz"
    assert not a.exists() and gzip.open(z).read() == b"x" * 5000 and z.stat().st_mtime == now - 3 * D      # tiene la sua data: fra un anno scade
    assert b.exists() and not c.exists() and not list(tmp_path.glob("*.tmp"))


def test_history_keeps_what_the_dashboard_shows(tmp_path, monkeypatch):
    f = tmp_path / "h.jsonl"
    f.write_bytes(b"".join(b"%06d %s\n" % (i, b"y" * 60) for i in range(130_000)))
    cleanup.history(f)
    x = f.read_bytes().splitlines()
    assert len(x) == 60_000 and x[-1].startswith(b"129999")
    cleanup.history(f)
    assert len(f.read_bytes().splitlines()) == 60_000


def test_logs_rotate_while_the_process_keeps_writing(tmp_path, monkeypatch):
    monkeypatch.setattr(supervisor, "LOGS", tmp_path)
    monkeypatch.setattr(supervisor, "MAX_LOG", 100)
    s = supervisor.Service("x", [])
    with open(tmp_path / "x.log", "ab") as h:                                     # come lo apre il supervisore
        h.write(b"a" * 200)
        h.flush()
        s.rotate()
        h.write(b"dopo")
        h.flush()
    assert (tmp_path / "x.log").read_bytes() == b"dopo" and (tmp_path / "x.log.1").read_bytes() == b"a" * 200


def test_disk_warns_then_stops():
    assert watchdog.disk(50e9) is None and watchdog.disk(1.5e9)[0] == "ATTENZIONE"
    assert watchdog.disk(0.1e9)[0] == "KILL"
