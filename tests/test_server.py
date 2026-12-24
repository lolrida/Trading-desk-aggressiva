"""Il desk su un server: gli script che lo installano e lo aggiornano. L'installazione intera si prova su una macchina vera; qui stanno le decisioni che prende."""
import json
import os
import re
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from desk.ops import move, place, supervisor

ROOT = Path(__file__).resolve().parents[1]
D = ROOT / "deploy"
SCRIPTS = [D / "server.sh", D / "google.sh", D / "server/aggiorna", D / "server/desk"]


# ---------------------------------------------------------------------- file
@pytest.mark.parametrize("f", SCRIPTS, ids=lambda f: f.name)
def test_scripts_are_well_formed(f):
    sh = f.read_text().splitlines()[0].rsplit("/", 1)[1].split()[-1]
    subprocess.run([sh, "-n", f], check=True)
    lint = shutil.which("shellcheck")
    if lint is None:
        pytest.skip("shellcheck non c'è: controllata solo la sintassi")
    r = subprocess.run([lint, "-S", "warning", "-e", "SC1090,SC1091", f], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout


def test_services_know_when_not_to_start_again():
    """Chi si è spostato non riparte, e chi è stato spento da una persona nemmeno."""
    for f in (D / "trading-desk.service", D / "server/trading-desk.service"):
        s = f.read_text()
        assert f"\nSuccessExitStatus={place.MOVED}\n" in s and "\nRestart=on-failure\n" in s and "-m desk up\n" in s
    off = "/home/desk/trading-desk/" + str(supervisor.OFF().relative_to(ROOT))              # il segno che lascia «desk down»: vale anche se poi il server si riavvia
    assert f"\nConditionPathExists=!{off}\n" in s and f"rm -f {off}" in (D / "server/desk").read_text()


# ---------------------------------------------------------------------- come va l'installazione
def test_the_installer_speaks_to_the_same_relay(tmp_path):
    """Prima che ci siano Python e librerie, lo script ricava da solo il gettone dal codice: deve venire uguale a quello del desk."""
    got = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            got.append((self.path, self.headers["apikey"], json.loads(self.rfile.read(int(self.headers["content-length"])))))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_):
            pass
    s = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        m = move.Move(f"http://127.0.0.1:{s.server_port}", "sb_publishable_a_b", "q" * 43)
        (tmp_path / "codice").write_text(m.code + "\n")
        text = re.search(r"<<'DILLO'\n(.*?)\nDILLO\n", (D / "server.sh").read_text(), re.S)[1].replace("/etc/trading-desk/codice", str(tmp_path / "codice"))
        (tmp_path / "dillo").write_text(text)
        env = {k: v for k, v in os.environ.items() if "proxy" not in k.lower()}
        subprocess.run(["python3", "-I", tmp_path / "dillo", "è a metà"], check=True, env=env)
    finally:
        s.shutdown()
    assert got == [("/rest/v1/rpc/trading_desk", m.key, {"op": "say", "token": m.token, "body": {"text": "è a metà"}})]


def test_a_code_that_did_not_arrive_is_not_a_choice():
    """Il codice si incolla senza vederlo: un campo rimasto vuoto non deve passare per la voglia di ripartire da zero."""
    functions, _ = (D / "server.sh").read_text().split('\ncase "${1:-}" in\n')

    def ask(typed):
        return subprocess.run(["bash", "-c", functions + '\ncodice=""; chiedi; echo "[$codice]"'], input=typed, capture_output=True, text=True, timeout=20)
    r = ask("abc.def.ghi\n")
    assert r.returncode == 0 and r.stdout.strip() == "[abc.def.ghi]"
    for typed in ("", "\n", "\n\n", "\nn\n"):
        r = ask(typed)
        assert r.returncode == 1 and "nessun codice" in r.stdout and "desk nuovo" in r.stdout and "incolla il codice" in r.stderr
    assert ask("\ns\n").stdout.endswith("[]\n")


# ---------------------------------------------------------------------- aggiornamenti
class Server:
    """Un server finto: repository e versioni veri, amministratore e servizi per finta. Nel file «stato» di ogni versione c'è scritto come si comporta."""

    def __init__(self, d):
        self.d, self.far, self.desk = d, d / "github", d / "desk"
        self.log, self.bin = d / "log", d / "bin"
        self.bin.mkdir()
        self.log.touch()
        self.tool("runuser", 'shift 3; exec "$@"')
        self.tool("sleep", f'echo "sleep $1" >>{self.log}')
        self.tool("systemctl", f'echo "systemctl $*" >>{self.log}; [ "$1" != is-active ] || [ ! -e {d}/spento ]')
        subprocess.run(["git", "init", "-q", "-b", "master", self.far], check=True)
        self.first = self.commit("sano")
        subprocess.run(["git", "clone", "-q", self.far, self.desk], check=True)
        self.git(self.desk, "checkout", "-q", "--detach", self.first)
        py = self.desk / "envs/desk/bin/python"
        py.parent.mkdir(parents=True)
        py.write_text(f'''#!/bin/sh
echo "desk $3 $4" >>{self.log}
[ "$3" = salute ] || exit 0
[ "$(grep -c salute {self.log})" -gt "$(cat {d}/parte 2>/dev/null || echo 0)" ] || exit 10
case "$(cat stato)" in sano*) exit 0 ;; rotto*) exit 11 ;; lento*) exit 10 ;; *) exit 1 ;; esac
''')
        py.chmod(0o755)
        (d / "conf").write_text("RAMO=lavoro\n")

    def tool(self, name, body):
        f = self.bin / name
        f.write_text(f"#!/bin/sh\n{body}\n")
        f.chmod(0o755)

    def git(self, where, *a):
        return subprocess.run(["git", "-C", where, "-c", "user.name=x", "-c", "user.email=x@x", *a], check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, state, branch="master", lock="a", start=None):
        if start or branch != "master" and not self.git(self.far, "branch", "--list", branch):
            self.git(self.far, "checkout", "-q", "-B", branch, start or "master")
        else:
            self.git(self.far, "checkout", "-q", branch) if self.log.exists() and (self.far / "stato").exists() else None
        (self.far / "stato").write_text(state)
        for p, x in {"envs/locks/desk.txt": lock, "scripts/setup_envs.sh": f'#!/bin/sh\necho "ambienti $*" >>{self.log}\necho riscritto >envs/locks/desk.txt\n[ ! -e {self.d}/senza-rete ]\n'}.items():
            (self.far / p).parent.mkdir(parents=True, exist_ok=True)
            (self.far / p).write_text(x)
            (self.far / p).chmod(0o755)
        self.git(self.far, "add", "-A")
        self.git(self.far, "commit", "-q", "--allow-empty", "-m", state)
        return self.git(self.far, "rev-parse", "HEAD")

    def installed_from_branch(self):
        """Installato quando il lavoro sul ramo non era ancora unito."""
        a = self.commit("sano, sul ramo", "lavoro")
        self.git(self.desk, "fetch", "-q", "origin", "lavoro")
        self.git(self.desk, "checkout", "-q", "--detach", a)

    def update(self):
        self.log.write_text("")
        env = os.environ | {"PATH": f"{self.bin}:{os.environ['PATH']}", "CONF": str(self.d), "DESK": str(self.desk)}
        r = subprocess.run(["bash", D / "server/aggiorna"], env=env, capture_output=True, text=True, timeout=50)
        return r.returncode, self.git(self.desk, "rev-parse", "HEAD"), self.log.read_text(), r.stdout + r.stderr


def seconds(log):
    return sum(int(x) for x in re.findall(r"sleep (\d+)", log))


@pytest.fixture
def sv(tmp_path):
    return Server(tmp_path)


def test_nothing_new_touches_nothing(sv):
    code, now, log, out = sv.update()
    assert code == 0 and now == sv.first and "restart" not in log, out


def test_a_new_version_arrives_by_itself(sv):
    x = sv.commit("sano, seconda")
    code, now, log, out = sv.update()
    assert code == 0 and now == x and log.count("systemctl try-restart trading-desk") == 1 and "ambienti" not in log and "avvisa" not in log, out
    y = sv.commit("sano, terza", lock="b")                             # cambiano le librerie: si aggiornano prima di ripartire
    code, now, log, out = sv.update()
    assert code == 0 and now == y and log.index("ambienti desk nautilus") < log.index("try-restart"), out
    z = sv.commit("sano, quarta", lock="c")                            # installandole, l'elenco delle versioni si riscrive: non deve bloccare l'aggiornamento dopo
    assert sv.update()[:2] == (0, z)


def test_a_broken_version_is_put_back(sv):
    bad = sv.commit("rotto", lock="b")
    code, now, log, out = sv.update()
    assert code == 1 and now == sv.first and log.count("ambienti") == 2 and "desk avvisa" in log, out
    back = log[log.index("try-restart"):]                              # si ferma tutto insieme e si riparte: un nodo che manca da solo fa scattare il kill-switch
    assert back.index("systemctl stop trading-desk") < back.index("ambienti") < back.index("systemctl start trading-desk") < back.index("desk avvisa")
    assert seconds(back[:back.index("systemctl stop")]) == 0           # e subito: il kill-switch aspetta un minuto
    code, now, log, out = sv.update()                                  # e non ci si riprova ogni mezz'ora
    assert code == 0 and now == sv.first and "restart" not in log and "avvisa" not in log and bad[:7] in out
    good = sv.commit("sano, corretto", lock="b")
    assert sv.update()[:2] == (0, good)


@pytest.mark.parametrize("state, most", [("muto: il comando salute va in errore", 20), ("lento: non finisce mai di partire", 240)])
def test_a_version_that_never_gets_well_is_put_back(sv, state, most):
    sv.commit(state)
    code, now, log, out = sv.update()
    assert code == 1 and now == sv.first and "desk avvisa" in log and 5 < seconds(log) <= most, out


def test_going_back_restarts_the_desk_even_without_network(sv):
    """Le librerie di prima sono già sul disco: se scaricarle non riesce, il desk deve ripartire comunque."""
    sv.commit("rotto", lock="b")
    sv.tool("systemctl", f'echo "systemctl $*" >>{sv.log}; [ "$1" != stop ] || touch {sv.d}/senza-rete')
    code, now, log, out = sv.update()
    assert code == 1 and now == sv.first and log.index("systemctl stop") < log.index("systemctl start trading-desk"), out


def test_a_desk_that_has_just_started_is_checked_all_the_same(sv):
    """Nel primo minuto non si può ancora dire che stia bene: si aspetta, invece di aggiornarlo senza guardare come va a finire."""
    (sv.d / "parte").write_text("3")
    sv.commit("rotto")
    code, now, log, out = sv.update()
    assert code == 1 and now == sv.first and "desk avvisa" in log, out


def test_a_missing_network_is_not_a_broken_version(sv):
    x = sv.commit("sano, seconda", lock="b")
    (sv.d / "senza-rete").touch()
    code, now, log, out = sv.update()
    assert code == 1 and now == sv.first and "avvisa" not in log and "restart" not in log and "systemctl st" not in log, out      # quello acceso non se ne accorge
    (sv.d / "senza-rete").unlink()
    assert sv.update()[:2] == (0, x)


def test_a_stopped_desk_stays_stopped(sv):
    """Lo ha spento una persona: la versione cambia lo stesso, ma non si aspetta che parta e non si torna indietro."""
    (sv.d / "spento").touch()
    x = sv.commit("rotto o no, non si può sapere")
    code, now, log, out = sv.update()
    assert code == 0 and now == x and "systemctl start" not in log and " restart" not in log and "avvisa" not in log, out


def test_it_follows_the_branch_it_came_from_until_it_is_merged(sv):
    sv.installed_from_branch()
    a = sv.commit("sano, ancora sul ramo", "lavoro")
    assert sv.update()[:2] == (0, a)
    other = sv.commit("sano, altro in master")
    assert sv.update()[:2] == (0, a)                                   # master è andato per conto suo: passarci toglierebbe quello che c'è qui
    sv.git(sv.far, "merge", "-q", "-m", "unisce", "-X", "theirs", "lavoro")
    merged = sv.git(sv.far, "rev-parse", "HEAD")
    assert sv.update()[:2] == (0, merged) and merged != other
    sv.commit("sano, ma non ancora unito", "lavoro")                   # da qui in poi conta solo quello che si unisce
    assert sv.update()[:2] == (0, merged) and "RAMO=master" in (sv.d / "conf").read_text()


def test_a_branch_that_is_gone_leaves_master(sv):
    """Unito schiacciando i commit in uno solo, o cancellato: master non contiene la versione che c'è qui, ma è lì che si va avanti."""
    sv.installed_from_branch()
    a = sv.commit("sano, ancora sul ramo", "lavoro")
    assert sv.update()[:2] == (0, a)
    b = sv.commit("sano, schiacciato")
    sv.git(sv.far, "branch", "-D", "lavoro")
    assert sv.update()[:2] == (0, b)
