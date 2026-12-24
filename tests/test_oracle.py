"""La macchina gratuita su Oracle Cloud, contro un Oracle finto che controlla le firme e tiene i conti come quello vero."""
import base64
import hashlib
import json
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy"))
import oracle

KEY = rsa.generate_private_key(65537, 2048)
ME = "ocid1.tenancy.oc1..casa/ocid1.user.oc1..io/aa:bb"
FULL = (500, "InternalError", "Out of host capacity.")
CODE = "abcdefghijklmnopqrst.sb_publishable_x.segreto"


class Far:
    """Oracle, per quello che serve qui."""

    def __init__(self):
        self.things: dict[str, dict] = {}                    # ocid → risorsa
        self.kind: dict[str, str] = {}
        self.calls: list[tuple[str, str, dict]] = []
        self.answers: list[tuple] = []                       # cosa rispondere ai prossimi tentativi di creare la macchina
        self.fate: list[str] = []                            # come vanno a finire le macchine create: RUNNING se non detto
        self.home, self.n, self.bad = "eu-frankfurt-1", 0, []
        self.plan, self.refuse = {"planType": "FREE_TIER", "upgradeState": "PROMO"}, {}      # il tipo di conto; i modelli di macchina che non può avere

    def add(self, kind, **x):
        self.n += 1
        i = f"ocid1.{kind.lower()}.{self.n}"
        self.kind[i] = kind
        self.things[i] = {"id": i, "lifecycleState": "AVAILABLE", "timeCreated": f"2026-12-22T00:00:{self.n:02d}Z"} | x
        return self.things[i]

    def all(self, kind, **where):
        return [t for i, t in self.things.items() if self.kind[i] == kind and all(t.get(k) == v for k, v in where.items())]

    def check(self, h, method, path, body):
        """La firma di ogni richiesta, come la controlla Oracle."""
        a = dict(re.findall(r'(\w+)="([^"]*)"', h["authorization"]))
        names = a["headers"].split()
        assert a["keyId"] == ME and a["algorithm"] == "rsa-sha256" and a["version"] == "1"
        assert set(names) >= {"date", "(request-target)", "host"}
        if method in ("POST", "PUT"):
            assert set(names) >= {"content-length", "content-type", "x-content-sha256"}
            assert h["x-content-sha256"] == base64.b64encode(hashlib.sha256(body).digest()).decode()
        text = "\n".join(f"{n}: " + (f"{method.lower()} {path}" if n == "(request-target)" else h[n]) for n in names)
        KEY.public_key().verify(base64.b64decode(a["signature"]), text.encode(), padding.PKCS1v15(), hashes.SHA256())

    def do(self, method, path, q, b):
        p = path.split("/")[2:]
        kinds = {"instances": "INSTANCE", "vcns": "VCN", "internetGateways": "GATEWAY", "subnets": "SUBNET", "images": "IMAGE", "compartments": "COMPARTMENT", "bootVolumes": "BOOT", "volumes": "VOLUME", "vnicAttachments": "ATTACH"}
        if p[0] == "tenancies":
            return [{"regionName": "eu-milan-1", "isHomeRegion": False}, {"regionName": self.home, "isHomeRegion": True}]
        if p[0] == "subscriptions":
            assert path == "/20191001/subscriptions" and q == {"ospHomeRegion": "eu-frankfurt-1", "compartmentId": "ocid1.tenancy.oc1..casa"}
            return {"items": [self.plan]}
        if p[0] == "availabilityDomains":
            return [{"name": f"xx:EU-FRANKFURT-1-AD-{k}"} for k in (1, 2, 3)]
        if p[0] == "instances" and method == "POST":
            no = self.refuse.get(b["shape"]) or (self.answers.pop(0) if self.answers else None)
            if no:
                return no
            x = self.add("INSTANCE", **b, region=self.home) | {"lifecycleState": "PROVISIONING"}
            self.things[x["id"]] = x
            self.add("BOOT", sizeInGBs=b["sourceDetails"]["bootVolumeSizeInGBs"], compartmentId=b["compartmentId"])
            v = self.add("VNIC", publicIp="192.0.2.7")
            self.add("ATTACH", instanceId=x["id"], vnicId=v["id"], compartmentId=b["compartmentId"], lifecycleState="ATTACHED")
            return x
        if len(p) == 1 and method == "GET":
            f = {k: v for k, v in q.items() if k in ("vcnId", "displayName", "instanceId", "compartmentId", "availabilityDomain")}
            if p[0] == "images":
                f = {"arm": q["shape"] == "VM.Standard.A1.Flex"}
                assert q["operatingSystem"] == "Canonical Ubuntu" and q["operatingSystemVersion"] == "24.04"
            return self.all(kinds[p[0]], **f)
        if len(p) == 1:
            x = self.add(kinds[p[0]], **b)
            if p[0] == "vcns":
                x |= {"defaultRouteTableId": self.add("ROUTES", routeRules=[])["id"], "defaultSecurityListId": self.add("RULES", ingressSecurityRules=["ssh per tutti"], egressSecurityRules=["tutto"])["id"]}
            return x
        x = self.things.get(p[1])
        if x is None:
            return (404, "NotAuthorizedOrNotFound", "no")
        if method == "PUT":
            x |= b
        if method == "DELETE":
            x["lifecycleState"] = "TERMINATED"
        elif self.kind[p[1]] == "INSTANCE" and x["lifecycleState"] == "PROVISIONING":
            x["lifecycleState"] = self.fate.pop(0) if self.fate else "RUNNING"
        return x


@pytest.fixture
def far(tmp_path, monkeypatch):
    f = Far()

    class H(BaseHTTPRequestHandler):
        def reply(self):
            body = self.rfile.read(int(self.headers.get("content-length") or 0))
            u = urlsplit(self.path)
            b = json.loads(body) if body else {}
            try:
                f.check(self.headers, self.command, self.path, body)
                r = f.do(self.command, u.path, dict(parse_qsl(u.query)), b)
            except Exception as e:
                f.bad.append(f"{self.command} {self.path}: {e!r}")
                r = (401, "NotAuthenticated", "no")
            f.calls.append((self.command, "/".join(u.path.split("/")[2:]), b))
            code = 200
            if isinstance(r, tuple):
                code, r = r[0], {"code": r[1], "message": r[2]}
            raw = json.dumps(r).encode()
            self.send_response(code)
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        do_GET = do_POST = do_PUT = do_DELETE = reply

        def log_message(self, *_):
            pass
    s = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    for k in ("HTTP_PROXY", "http_proxy"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(oracle, "HOSTS", {k: f"http://127.0.0.1:{s.server_port}/" + v.rsplit("/", 1)[1] for k, v in oracle.HOSTS.items()})
    f.naps = []
    monkeypatch.setattr(oracle.time, "sleep", lambda t: f.naps.append(t))
    (tmp_path / "k.pem").write_bytes(KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    t, u, p = ME.split("/")
    (tmp_path / "config").write_text(f"[DEFAULT]\nuser={u}\nfingerprint={p}\ntenancy={t}\nregion=eu-frankfurt-1\nkey_file={tmp_path / 'k.pem'} # TODO\n")
    f.conf = tmp_path / "config"
    for n in ("Canonical-Ubuntu-24.04-aarch64-2026.10.01-0", "Canonical-Ubuntu-24.04-aarch64-2026.11.30-0"):
        f.add("IMAGE", displayName=n, arm=True)
    f.add("IMAGE", displayName="Canonical-Ubuntu-24.04-2026.11.30-0", arm=False)
    f.o = oracle.Oracle(f.conf)
    yield f
    s.shutdown()
    assert not f.bad


def tries(far):
    return [b["availabilityDomain"][-1] for m, p, b in far.calls if (m, p) == ("POST", "instances")]


def test_it_waits_for_a_free_place(far, capsys):
    far.answers = [FULL, FULL, (429, "TooManyRequests", "Too many requests for the user"), FULL, FULL, None]
    x = oracle.create(far.o, CODE, "lavoro")
    assert tries(far) == ["1", "2", "3", "3", "1", "2"]                                    # un posto può liberarsi in una qualunque delle tre sedi
    assert x["publicIp"] == "192.0.2.7" and x["lifecycleState"] == "RUNNING"
    i = far.all("INSTANCE")[0]
    assert (i["shape"], i["shapeConfig"], i["sourceDetails"]["bootVolumeSizeInGBs"]) == ("VM.Standard.A1.Flex", {"ocpus": 2, "memoryInGBs": 12}, 100)
    assert i["sourceDetails"]["imageId"] == far.all("IMAGE", displayName="Canonical-Ubuntu-24.04-aarch64-2026.11.30-0")[0]["id"]
    assert i["instanceOptions"] == {"areLegacyImdsEndpointsDisabled": True}
    script = base64.b64decode(i["metadata"]["user_data"]).decode()
    subprocess.run(["bash", "-n"], input=script, text=True, check=True)
    assert script.startswith("#!/bin/bash\n") and f"DESK_CODICE='{CODE}'" in script and "DESK_RAMO='lavoro'" in script and "ssh_authorized_keys" not in i["metadata"]
    assert CODE not in capsys.readouterr().out
    assert max(far.naps) <= 600 and sum(n >= 30 for n in far.naps) >= 5


def test_the_network_only_goes_out(far):
    oracle.create(far.o, CODE, "master")
    rules = far.all("RULES")[0]
    assert all(r["protocol"] == "1" for r in rules["ingressSecurityRules"]) and rules["egressSecurityRules"][0]["destination"] == "0.0.0.0/0"
    assert far.all("ROUTES")[0]["routeRules"][0]["networkEntityId"] == far.all("GATEWAY")[0]["id"]
    assert len(far.all("VCN")) == len(far.all("SUBNET")) == len(far.all("GATEWAY")) == 1


def test_a_key_opens_the_door_only_for_ssh(far):
    oracle.create(far.o, CODE, "master", ssh="ssh-ed25519 AAAA")
    tcp = [r["tcpOptions"]["destinationPortRange"] for r in far.all("RULES")[0]["ingressSecurityRules"] if r["protocol"] == "6"]
    assert tcp == [{"min": 22, "max": 22}] and far.all("INSTANCE")[0]["metadata"]["ssh_authorized_keys"] == "ssh-ed25519 AAAA"


def test_a_code_that_did_not_arrive_is_not_a_choice(monkeypatch, capsys):
    """Il codice si incolla senza vederlo: un campo rimasto vuoto non deve passare per la voglia di ripartire da zero."""
    made = []
    monkeypatch.setattr(oracle, "Oracle", lambda config: None)
    monkeypatch.setattr(oracle, "create", lambda o, code, *a: made.append(code) or {"publicIp": "192.0.2.7"})
    monkeypatch.setattr(oracle.sys, "argv", ["oracle.py", "crea"])
    monkeypatch.setattr(oracle.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    for typed, answer, want in ((CODE, None, [CODE]), ("", "", []), ("", "n", []), ("", "s", [""])):
        made.clear()
        monkeypatch.setattr(oracle.getpass, "getpass", lambda _, t=typed: t)
        monkeypatch.setattr("builtins.input", lambda _, a=answer: a)
        assert oracle.main() == (0 if want else 1) and made == want
    assert "Non ho creato niente" in capsys.readouterr().err


def test_running_it_again_does_not_make_two(far):
    far.answers = [FULL] * 2
    oracle.create(far.o, CODE, "master")
    n = len(tries(far))
    assert oracle.create(far.o, CODE, "master")["publicIp"] == "192.0.2.7" and len(tries(far)) == n
    assert len(far.all("VCN")) == len(far.all("SUBNET")) == len(far.all("GATEWAY")) == len(far.all("INSTANCE")) == 1


def test_a_machine_that_is_switched_off_is_said(far):
    far.add("INSTANCE", compartmentId=far.o.tenancy, displayName="trading-desk", shape=oracle.ARM, lifecycleState="STOPPED")
    with pytest.raises(oracle.Stop, match="spenta"):
        oracle.create(far.o, CODE, "master")
    assert not tries(far)


def test_a_machine_that_dies_at_birth_is_made_again(far):
    far.fate = ["TERMINATED", "RUNNING"]
    assert oracle.create(far.o, CODE, "master")["lifecycleState"] == "RUNNING"
    assert [i["lifecycleState"] for i in far.all("INSTANCE")] == ["TERMINATED", "RUNNING"]


@pytest.mark.parametrize("there", ["cpu", "disco"])
def test_it_never_goes_beyond_what_is_free(far, there):
    c = far.add("COMPARTMENT", compartmentId="ocid1.tenancy.oc1..casa", lifecycleState="ACTIVE")["id"]        # anche in un'altra cartella dello stesso conto
    if there == "cpu":
        far.add("INSTANCE", compartmentId=c, shape=oracle.ARM, shapeConfig={"ocpus": 1, "memoryInGBs": 6}, lifecycleState="RUNNING", displayName="altro")
        far.add("INSTANCE", compartmentId=c, shape=oracle.ARM, shapeConfig={"ocpus": 2, "memoryInGBs": 12}, lifecycleState="TERMINATED", displayName="cancellata")
    else:
        far.add("VOLUME", compartmentId=c, sizeInGBs=60)
        far.add("BOOT", compartmentId=c, sizeInGBs=50)
    with pytest.raises(oracle.Stop, match="gratuit"):
        oracle.create(far.o, CODE, "master")
    assert not tries(far) and not far.all("VCN")


def test_the_free_machine_lives_only_in_the_home_region(far):
    far.home = "eu-milan-1"
    with pytest.raises(oracle.Stop, match="eu-milan-1"):
        oracle.create(far.o, CODE, "master")
    assert not tries(far)


@pytest.mark.parametrize("no, says", [((400, "LimitExceeded", "standard-a1-core-count"), "standard-a1-core-count"), ((404, "NotAuthorizedOrNotFound", "no"), "404"), ((401, "NotAuthenticated", "no"), "chiave")])
def test_what_waiting_cannot_fix_stops_it(far, no, says):
    far.answers = [no]
    with pytest.raises(oracle.Stop, match=says):
        oracle.create(far.o, CODE, "master")
    assert len(tries(far)) == 1


def test_removing_takes_only_its_own_things(far):
    far.add("INSTANCE", compartmentId=far.o.tenancy, displayName="di altri", shape="VM.Standard.E2.1.Micro", lifecycleState="RUNNING")
    other = far.add("VCN", compartmentId=far.o.tenancy, displayName="di altri")
    oracle.create(far.o, CODE, "master")
    oracle.remove(far.o)
    assert [i["displayName"] for i in far.all("INSTANCE") if i["lifecycleState"] != "TERMINATED"] == ["di altri"]
    assert [v for v in far.all("VCN") if v["lifecycleState"] != "TERMINATED"] == [other]
    assert all(x["lifecycleState"] == "TERMINATED" for k in ("SUBNET", "GATEWAY") for x in far.all(k))


def test_the_trial_credit_keeps_the_desk_up_while_waiting(far, capsys):
    """Finché non si libera la macchina gratuita ne basta una pagata dal credito di prova. Poi il desk si sposta, e quella si toglie."""
    far.refuse = {oracle.TRIAL.shapes[0]: (400, "LimitExceeded", "standard-e5-core-count")}
    far.answers = [FULL, None]
    x = oracle.create(far.o, CODE, "master", kind=oracle.TRIAL)
    assert x["shape"] == oracle.TRIAL.shapes[1] and x["publicIp"] == "192.0.2.7" and tries(far) == ["1", "1", "2"]
    assert x["displayName"] == "trading-desk-credito" and x["sourceDetails"]["bootVolumeSizeInGBs"] == 50
    assert x["sourceDetails"]["imageId"] == far.all("IMAGE", arm=False)[0]["id"]
    assert oracle.create(far.o, CODE, "master", kind=oracle.TRIAL)["id"] == x["id"]

    far.answers = [FULL, None]
    free = oracle.create(far.o, CODE, "master")
    assert free["shape"] == "VM.Standard.A1.Flex" and len(far.all("VCN")) == len(far.all("SUBNET")) == 1
    oracle.remove(far.o, oracle.TRIAL)
    assert [i["displayName"] for i in far.all("INSTANCE") if i["lifecycleState"] == "RUNNING"] == ["trading-desk"]
    assert far.all("VCN")[0]["lifecycleState"] == "AVAILABLE"                                 # la rete serve ancora a quella gratuita
    oracle.remove(far.o)
    assert far.all("VCN")[0]["lifecycleState"] == "TERMINATED"


@pytest.mark.parametrize("plan", [{"planType": "PAYG", "upgradeState": "UPGRADED"}, {"planType": "FREE_TIER", "upgradeState": "SUBMITTED"}])
def test_a_paying_account_never_spends_by_mistake(far, plan):
    far.plan = plan
    with pytest.raises(oracle.Stop, match="a pagamento"):
        oracle.create(far.o, CODE, "master", kind=oracle.TRIAL)
    assert not tries(far) and not far.all("VCN")
    assert oracle.create(far.o, CODE, "master")["shape"] == "VM.Standard.A1.Flex"               # quella gratuita resta gratuita


def test_when_the_trial_is_over_it_says_so(far):
    far.refuse = {s: (400, "LimitExceeded", f"{s} non incluso") for s in oracle.TRIAL.shapes}
    with pytest.raises(oracle.Stop, match="non incluso"):
        oracle.create(far.o, CODE, "master", kind=oracle.TRIAL)
    assert len(tries(far)) == len(oracle.TRIAL.shapes)
