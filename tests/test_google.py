"""Il desk su Google Cloud: deploy/google.sh parla con un Google finto, che ricorda cosa gli è stato chiesto."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

D = Path(__file__).resolve().parents[1] / "deploy"
sys.path.insert(0, str(D))
import oracle  # noqa: E402

CODE = "abcdefghijklmnopqrst.sb_publishable_x-y_z." + "k" * 43
OLD_KEY = "abcdefghijklmnopqrst.eyJhb-G_c.eyJpc3M.s1gn-a_ture." + "k" * 43       # i progetti di qualche anno fa hanno ancora chiavi così
ARRIVED = ["[   80.4] installa[700]: Copia ricevuta: 57 file, 73 MB. Chiedo al desk di passare qui", "[   85.0] installa[700]: Il desk è su questa macchina, pronto a ripartire"]
ON = "[   90.2] installa[700]: Il desk è acceso qui: tutti i servizi sono in funzione"
GCLOUD = '''#!/usr/bin/env python3
"""Un gcloud che non esce da questa cartella."""
import json, sys
from pathlib import Path
F = Path(__file__).with_name("stato.json"); s = json.loads(F.read_text())
a = [x for x in sys.argv[1:] if not x.startswith("-")]
o = dict((x[2:].split("=", 1) + [""])[:2] for x in sys.argv[1:] if x.startswith("--"))
def out(text="", err="", rc=0):
    F.write_text(json.dumps(s)); print(text, end="\\n" if text else ""); print(err, end="\\n" if err else "", file=sys.stderr); sys.exit(rc)
what = " ".join(a[:3]); s["calls"].append([what, a[3:], o])
if what == "projects list":
    out(rc=1, err="ERROR: You do not currently have an active account selected.") if s["locked"] else out("\\n".join(s["projects"]))
p = o.get("project")
if what.startswith("services enable"):
    if p not in s["paid"]: out(rc=1, err="ERROR: Billing account for project is not found. Billing must be enabled for activation of service(s)")
    s["on"].append(p); out(err="Operation finished successfully.")
if p not in s["on"]: out(rc=1, err="ERROR: Compute Engine API has not been used in project before or it is disabled")
if s["slow"]: s["slow"] -= 1; out(rc=1, err="ERROR: Compute Engine API has not been used in project before or it is disabled. If you enabled this API recently, wait a few minutes")
kind, verb, name = a[1], a[2], (a + [""])[3]
have = s["have"].setdefault(p, {})
if verb == "list": out(" ".join(have["instances"][k] for k in ("zone", "status")) if "instances" in have else "")
if verb == "get-serial-port-output":
    s["read"] += 1
    if s["read"] == s["deaf"]: out(rc=1, err="ERROR: The resource is not ready")
    out("\\r\\n".join(s["console"][:s["read"]]))
if verb == "describe": out(rc=0 if kind in have else 1)
if verb == "create":
    if kind == "instances":
        if o["zone"] in s["full"]: out(rc=1, err="ERROR: Could not fetch resource:\\n - The zone does not have enough resources available to fulfill the request. ZONE_RESOURCE_POOL_EXHAUSTED")
        if s["no"]: out(rc=1, err="ERROR: Could not fetch resource:\\n - " + s["no"])
        k, _, f = o["metadata-from-file"].partition("="); o = o | {k: Path(f).read_text()}
    have[kind] = o | {"status": "RUNNING"}; out(err="Created.")
if verb == "remove-metadata": have[kind].pop(o["keys"]); out()
if verb == "delete": del have[kind]; out()
out(rc=2, err="comando non previsto: " + what)
'''


class Google:
    def __init__(self, d):
        self.d = d
        (d / "gcloud").write_text(GCLOUD)
        (d / "sleep").write_text("#!/bin/sh\n")
        for f in ("gcloud", "sleep"):
            (d / f).chmod(0o755)
        self.put(projects=["my-first-project"], paid=["my-first-project"], on=[], have={}, full=[], no="", slow=0, deaf=0, locked=False, calls=[], read=0, console=[
            "[    1.0] Linux version", "[   20.1] installa[700]: Server acceso: Ubuntu 24.04", *ARRIVED, ON, "[   99.9] altro"])

    def put(self, **k):
        s = json.loads((self.d / "stato.json").read_text()) if (self.d / "stato.json").exists() else {}
        (self.d / "stato.json").write_text(json.dumps(s | k))

    def __getattr__(self, k):
        return json.loads((self.d / "stato.json").read_text())[k]

    def run(self, *a, typed=f"s\n{CODE}\n", **env):
        e = {k: v for k, v in os.environ.items() if k not in ("DEVSHELL_PROJECT_ID", "DESK_RAMO")} | {"PATH": f"{self.d}:{os.environ['PATH']}"} | env
        return subprocess.run(["bash", D / "google.sh", *a], input=typed, env=e, capture_output=True, text=True, timeout=50)

    def asked(self, what):
        return [o for w, _, o in self.calls if w == what]


@pytest.fixture
def g(tmp_path):
    return Google(tmp_path)


def test_one_command_and_the_desk_is_there(g):
    r = g.run()
    assert r.returncode == 0, r.stderr
    m = g.have["my-first-project"]
    assert m["instances"]["machine-type"] == "e2-standard-2" and m["instances"]["zone"] == "europe-west1-b" and m["instances"]["network"] == "trading-desk"
    assert "no-service-account" in m["instances"] and "no-scopes" in m["instances"]                              # la macchina non ha chiavi di Google
    assert m["firewall-rules"]["source-ranges"] == "35.235.240.0/20" and m["firewall-rules"]["allow"] == "tcp:22" and len(g.asked("compute firewall-rules create")) == 1
    assert "Server acceso: Ubuntu 24.04" in r.stdout and "Il desk è acceso qui" in r.stdout and "Linux version" not in r.stdout
    assert "user-data" not in m["instances"]                                                                    # il codice non resta scritto là
    assert "Codice ricevuto" in r.stdout and CODE not in r.stdout + r.stderr and "--tunnel-through-iap" in r.stdout
    assert "si segue dal telefono" in r.stdout and "desk nuovo" not in r.stdout
    assert "non premere «Attiva»" in r.stdout                                                                   # quel pulsante di Google passa al conto a pagamento


def test_the_first_boot_is_the_same_as_everywhere(g):
    g.put(console=[])
    r = g.run(DESK_RAMO="claude/prova")
    m = g.have["my-first-project"]["instances"]
    assert m["user-data"] == oracle.FIRST.format(code=CODE, branch="claude/prova")
    assert "bash google.sh stato" in r.stderr and r.returncode == 1                                              # non ha ancora finito: lo dice, e il codice resta finché serve


def test_a_missed_reading_repeats_nothing(g):
    g.put(deaf=3)
    r = g.run()
    assert r.returncode == 0 and r.stdout.count("Server acceso") == 1 and r.stdout.count("Il desk è acceso qui") == 1
    assert r.stdout.startswith("Un momento") and "Autorizza" in r.stdout.splitlines()[0]                        # si sa subito cosa fare della finestra che si apre


def test_mangled_accents_do_not_hide_the_end(g):
    """La console di una macchina può non rendere bene le lettere accentate."""
    g.put(console=["[   90.2] installa[700]: Il desk \ufffd\ufffd acceso qui: tutti i servizi sono in funzione"])
    r = g.run()
    assert r.returncode == 0 and "Fatto" in r.stdout


def test_nothing_happens_without_a_yes(g):
    for typed in ("\n", "n\n", ""):
        r = g.run(typed=typed)
        assert r.returncode == 1 and "65 dollari al mese" in r.stdout and "Non ho creato niente" in r.stderr
    assert not g.asked("compute instances create") and not g.asked("compute networks create")


@pytest.mark.parametrize("code", ["CODICE DEL TRASLOCO DEL TRADING DESK", CODE[:-1], "a.b", CODE + "'; reboot; '", CODE * 2, OLD_KEY * 2])     # non vedendolo, si può incollare due volte
def test_a_wrong_paste_is_noticed_before_creating_anything(g, code):
    r = g.run(typed=f"s\n{code}\n")
    assert r.returncode == 1 and "codice" in r.stderr and not g.have.get("my-first-project")


def test_the_older_kind_of_key_is_fine_too(g):
    g.put(console=[])
    g.run(typed=f"s\n{OLD_KEY}\n")
    assert f"DESK_CODICE='{OLD_KEY}'" in g.have["my-first-project"]["instances"]["user-data"]


def test_a_code_that_did_not_arrive_is_not_a_choice(g):
    """Mentre lo si incolla non si vede niente: un campo rimasto vuoto non deve passare per la voglia di ripartire da zero."""
    for more in ("", "\n", "n\n"):
        r = g.run(typed="s\n\n" + more)
        assert r.returncode == 1 and "nessun codice" in r.stdout and "desk nuovo" in r.stdout and "Non ho creato niente" in r.stderr
    assert not g.asked("compute instances create") and not g.asked("compute networks create")


def test_a_new_desk_needs_no_code(g):
    g.put(console=[])
    g.run(typed="s\n\ns\n")
    assert "DESK_CODICE=''" in g.have["my-first-project"]["instances"]["user-data"]


def test_a_new_desk_is_not_mistaken_for_the_one_you_had(g):
    """«Il desk è acceso qui» lo dice anche un desk appena nato: chi aspettava il suo lo deve sapere, anche rilanciando il comando più tardi."""
    g.put(console=[ON])
    for r in (g.run(typed="s\n\ns\n"), g.run(typed=""), g.run("stato", typed="")):
        assert r.returncode == 0 and "desk nuovo, che parte da zero" in r.stdout and "bash google.sh togli" in r.stdout and "si segue dal telefono" not in r.stdout


def test_a_code_refused_over_there_is_not_waited_for(g):
    """La macchina riprova ogni due minuti, ma un codice che non vale non guarirà: si dice subito cosa fare."""
    no = ["[   80.4] installa[700]: Il codice non vale: è scaduto, è stato annullato, o manca un pezzo", "[   81.5] installa[700]: Fermo alla riga 169 di server.sh, riprovo fra due minuti"]
    g.put(console=no)
    for r in (g.run(), g.run("stato", typed="")):
        assert r.returncode == 1 and "bash google.sh togli" in r.stderr and "Ci mette più" not in r.stderr
    g.put(console=[*no, *ARRIVED, ON], read=9)
    r = g.run("stato", typed="")                                                                                # se poi invece è arrivato, conta quello
    assert r.returncode == 0 and "si segue dal telefono" in r.stdout


def test_a_full_zone_is_not_the_end(g):
    g.put(full=["europe-west1-b", "europe-west1-c", "europe-west1-d"])
    assert g.run().returncode == 0 and g.have["my-first-project"]["instances"]["zone"] == "europe-west4-a"


def test_a_project_just_enabled_gets_a_moment(g):
    """Appena abilitato, il servizio delle macchine può rifiutare ancora per un minuto."""
    g.put(slow=4)
    r = g.run()
    assert r.returncode == 0, r.stderr
    assert len(g.asked("compute networks create")) == 1 and len(g.asked("compute instances create")) == 1
    assert g.asked("services enable iap.googleapis.com")                                                        # senza, il comando per guardarci dentro non va


def test_when_google_says_no_it_says_why(g):
    g.put(no="Quota 'CPUS_ALL_REGIONS' exceeded.")
    r = g.run()
    assert r.returncode == 1 and "CPUS_ALL_REGIONS" in r.stderr and len(g.asked("compute instances create")) == 1
    g.put(no="", full=re.findall(r"europe-west\d-\w", (D / "google.sh").read_text()))
    r = g.run()
    assert r.returncode == 1 and "posto" in r.stderr


def test_the_trial_must_be_on(g):
    g.put(paid=[])
    r = g.run()
    assert r.returncode == 1 and "https://console.cloud.google.com/freetrial" in r.stderr and "Billing" in r.stderr
    g.put(locked=True)
    r = g.run()
    assert r.returncode == 1 and "utorizza" in r.stderr


def test_it_finds_the_project_that_can_pay(g):
    g.put(projects=["gemini-api", "my-first-project"])
    assert g.run().returncode == 0 and list(g.have) == ["my-first-project"]


def test_the_project_open_in_the_terminal_comes_first(g):
    g.put(projects=["altro", "my-first-project"], paid=["altro", "my-first-project"])
    assert g.run(DEVSHELL_PROJECT_ID="my-first-project").returncode == 0 and "my-first-project" in g.have and "instances" not in g.have.get("altro", {})


def test_launching_it_again_makes_no_second_machine(g):
    g.run()
    for a in ((), ("stato",)):
        r = g.run(*a, typed="")
        assert r.returncode == 0 and "Il desk è acceso qui" in r.stdout
    assert len(g.asked("compute instances create")) == 1
    h = g.have
    h["my-first-project"]["instances"]["status"] = "TERMINATED"
    g.put(have=h)
    r = g.run("stato")
    assert r.returncode == 1 and "gcloud compute instances start" in r.stderr


def test_removing_takes_only_its_own_things(g):
    assert "non c'è" in g.run("stato").stderr
    g.run()
    assert g.run("togli", typed="n\n").returncode == 1 and "instances" in g.have["my-first-project"]
    r = g.run("togli", typed="s\n")
    assert r.returncode == 0 and g.have["my-first-project"] == {}
    assert {n for w, x, _ in g.calls if w.endswith("delete") for n in x} == {"trading-desk", "trading-desk-google"}
