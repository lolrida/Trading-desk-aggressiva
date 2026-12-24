"""Crea su Oracle Cloud il server gratuito del desk. Se non c'è posto, riprova finché non si libera.

    envs/desk/bin/python deploy/oracle.py crea <codice        # il codice di «python -m desk trasloco». Senza, nasce un desk nuovo
    envs/desk/bin/python deploy/oracle.py stato               # com'è la macchina e cosa ha scritto accendendosi
    envs/desk/bin/python deploy/oracle.py togli --si          # cancella la macchina e la sua rete
    ... --credito                                             # la stessa cosa, con una macchina di ripiego

Legge ~/.oci/config, come lo mostra Oracle quando si aggiunge una chiave API al proprio utente.
Resta in quello che Oracle regala: 2 processori ARM, 12 GB di memoria e 200 GB di disco, contando tutto ciò che c'è già nel conto.
La macchina non accetta collegamenti da fuori, salvo SSH se si dà una chiave con --ssh.

Il ripiego, --credito, è una macchina Intel o AMD pagata dai 300 dollari di prova che Oracle dà per 30 giorni: di quelle c'è quasi sempre posto.
Alla fine della prova Oracle la cancella. Quando si libera quella gratuita, «crea» con lo stesso codice ci sposta il desk. Su un conto a pagamento il ripiego si rifiuta.
"""
from __future__ import annotations

import argparse
import base64
import configparser
import getpass
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from email.utils import formatdate
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding



@dataclass(frozen=True)
class Kind:
    name: str
    shapes: tuple[str, ...]                                                          # i modelli che vanno bene, dal preferito
    disk: int


NAME, ARM = "trading-desk", "VM.Standard.A1.Flex"
CPU, GB = 2, 12
GIFT = Kind(NAME, (ARM,), 100)
TRIAL = Kind(NAME + "-credito", ("VM.Standard.E5.Flex", "VM.Standard.E4.Flex", "VM.Standard3.Flex"), 50)
FREE = {"processori": 2, "GB di memoria": 12, "GB di disco": 200}                    # docs.oracle.com, «Always Free Resources»
HOSTS = {"iaas": "https://iaas.{}.oraclecloud.com/20160918", "identity": "https://identity.{}.oci.oraclecloud.com/20160918", "account": "https://osp-oci-integ.osp.{}.oci.oraclecloud.com/20191001"}
GONE = ("TERMINATING", "TERMINATED", "DELETING", "DELETED")
END = ("TERMINATED", "DELETED", "FAILED", "STOPPED")                                 # da qui non si muove più da solo
FIRST = """#!/bin/bash
# Il primo avvio: scarica l'installazione del desk e la lancia. Poi va avanti lei, anche dopo un riavvio.
export DESK_CODICE='{code}' DESK_RAMO='{branch}'
cd /root
until for r in "$DESK_RAMO" master; do
  curl -fsSL -o server.sh "https://raw.githubusercontent.com/lolrida/Trading-desk-aggressiva/refs/heads/$r/deploy/server.sh" && break
done; [ -s server.sh ]; do sleep 20; done
bash server.sh
"""


class No(Exception):
    """Oracle ha risposto di no."""

    def __init__(self, status: int, code: str, text: str) -> None:
        super().__init__(f"{status} {code}: {text}")
        self.status, self.code, self.text = status, code, text


class Stop(Exception):
    """Aspettare non serve: tocca a una persona."""


def say(text: str) -> None:
    print(time.strftime("%H:%M ", time.gmtime()) + text, flush=True)


class Oracle:
    def __init__(self, conf: Path) -> None:
        c = configparser.ConfigParser(inline_comment_prefixes="#")                   # accanto al percorso della chiave Oracle scrive «# TODO»
        c.read_string(conf.read_text())
        s = c["DEFAULT"]
        self.tenancy, self.region = s["tenancy"], s["region"]
        self.id = f"{s['tenancy']}/{s['user']}/{s['fingerprint']}"
        self.key = serialization.load_pem_private_key(Path(s["key_file"]).expanduser().read_bytes(), None)

    def ask(self, method: str, path: str, body: dict | None = None, host: str = "iaas", **query) -> tuple[bytes, str]:
        """Una richiesta firmata. Ridà la risposta e, se è un elenco che continua, il segno della pagina dopo."""
        url = HOSTS[host].format(self.region) + f"/{path}" + (f"?{urlencode(query)}" if query else "")
        u, raw = urlsplit(url), None if body is None else json.dumps(body).encode()
        h = {"date": formatdate(usegmt=True), "(request-target)": f"{method.lower()} {u.path}" + (f"?{u.query}" if u.query else ""), "host": u.netloc}
        if raw is not None:
            h |= {"content-length": str(len(raw)), "content-type": "application/json", "x-content-sha256": base64.b64encode(hashlib.sha256(raw).digest()).decode()}
        sign = base64.b64encode(self.key.sign("\n".join(f"{k}: {v}" for k, v in h.items()).encode(), padding.PKCS1v15(), hashes.SHA256())).decode()
        auth = f'Signature algorithm="rsa-sha256",headers="{" ".join(h)}",keyId="{self.id}",signature="{sign}",version="1"'
        del h["(request-target)"]
        try:
            with urllib.request.urlopen(urllib.request.Request(url, raw, h | {"authorization": auth}, method=method), timeout=60) as r:
                return r.read(), r.headers.get("opc-next-page") or ""
        except urllib.error.HTTPError as e:
            try:
                x = json.loads(e.read())
            except ValueError:
                x = {}
            if e.code == 401:
                raise Stop("Oracle non riconosce la chiave: l'hai aggiunta al tuo utente, e le righe di configurazione sono quelle giuste? Una chiave nuova può metterci qualche minuto") from None
            raise No(e.code, x.get("code", ""), x.get("message", "")) from None

    def call(self, method: str, path: str, body: dict | None = None, **k) -> dict:
        """Come ask, ma se la rete inciampa o Oracle chiede di rallentare riprova. Non va bene per creare la macchina."""
        for n in range(6):
            try:
                return json.loads(self.ask(method, path, body, **k)[0] or b"{}")
            except (No, OSError) as e:
                if n == 5 or isinstance(e, No) and e.status != 429 and e.status < 500:
                    raise
                time.sleep(3 * 2 ** n)
        raise AssertionError

    def all(self, path: str, **k) -> list[dict]:
        out, page = [], ""
        while True:
            raw, page = self.ask("GET", path, **k | ({"page": page} if page else {}))
            out += json.loads(raw)
            if not page:
                return out

    def mine(self, path: str, name: str = NAME, **k) -> dict | None:
        """Quello che ha fatto questo script e c'è ancora."""
        return next((x for x in self.all(path, compartmentId=self.tenancy, displayName=name, **k) if x["lifecycleState"] not in GONE), None)

    def until(self, path: str, want: str) -> dict:
        """Aspetta che arrivi a quello stato, o che non ci possa più arrivare."""
        while True:
            try:
                x = self.call("GET", path)
            except No as e:
                if e.status == 404 and want in GONE:
                    return {"lifecycleState": want}
                raise
            if x["lifecycleState"] in (want, *END):
                return x
            time.sleep(5)

    def make(self, path: str, want: str = "AVAILABLE", **body) -> dict:
        return self.until(f"{path}/{self.call('POST', path, {'compartmentId': self.tenancy, 'displayName': NAME} | body)['id']}", want)


def room(o: Oracle) -> None:
    """Quanto del regalo è già preso, in tutto il conto. Se la macchina non ci sta non si crea: costerebbe."""
    used = dict.fromkeys(FREE, 0.0)
    for c in [o.tenancy] + [c["id"] for c in o.all("compartments", host="identity", compartmentId=o.tenancy, compartmentIdInSubtree="true") if c["lifecycleState"] == "ACTIVE"]:
        for i in o.all("instances", compartmentId=c):
            if i["shape"] == ARM and i["lifecycleState"] not in GONE:
                used["processori"] += i["shapeConfig"]["ocpus"]
                used["GB di memoria"] += i["shapeConfig"]["memoryInGBs"]
        used["GB di disco"] += sum(v["sizeInGBs"] for kind in ("bootVolumes", "volumes") for v in o.all(kind, compartmentId=c) if v["lifecycleState"] not in GONE)
    for (what, free), new in zip(FREE.items(), (CPU, GB, GIFT.disk), strict=True):
        if used[what] + new > free:
            raise Stop(f"Nel conto ci sono già {used[what]:.0f} {what} in uso: con altri {new} si supererebbero i {free} gratuiti")


def trial(o: Oracle) -> None:
    """Il credito di prova non tocca la carta finché il conto non diventa a pagamento. Se lo è già, questa macchina si pagherebbe."""
    plans = o.call("GET", "subscriptions", host="account", ospHomeRegion=o.region, compartmentId=o.tenancy)["items"]
    if not plans or any(p["planType"] != "FREE_TIER" or p.get("upgradeState") not in (None, "PROMO") for p in plans):
        raise Stop("Questo conto Oracle è a pagamento, o lo sta diventando: con --credito la macchina si pagherebbe davvero. Senza --credito resta gratuita")


def network(o: Oracle, ssh: str) -> str:
    """Una rete da cui si può solo uscire. Con una chiave entra anche SSH."""
    vcn = o.mine("vcns") or o.make("vcns", cidrBlocks=["10.0.0.0/24"])
    gate = o.mine("internetGateways", vcnId=vcn["id"]) or o.make("internetGateways", vcnId=vcn["id"], isEnabled=True)
    o.call("PUT", f"routeTables/{vcn['defaultRouteTableId']}", {"routeRules": [{"destination": "0.0.0.0/0", "destinationType": "CIDR_BLOCK", "networkEntityId": gate["id"]}]})
    enter = [{"protocol": "1", "source": "0.0.0.0/0", "icmpOptions": {"type": 3, "code": 4}}]                 # «il pacchetto è troppo grande»: senza, certi collegamenti si bloccano
    if ssh:
        enter.append({"protocol": "6", "source": "0.0.0.0/0", "tcpOptions": {"destinationPortRange": {"min": 22, "max": 22}}})
    o.call("PUT", f"securityLists/{vcn['defaultSecurityListId']}", {"ingressSecurityRules": enter, "egressSecurityRules": [{"protocol": "all", "destination": "0.0.0.0/0"}]})
    return (o.mine("subnets", vcnId=vcn["id"]) or o.make("subnets", vcnId=vcn["id"], cidrBlock="10.0.0.0/24"))["id"]


def show(o: Oracle, x: dict) -> dict:
    """La macchina, con il suo indirizzo."""
    for a in o.all("vnicAttachments", compartmentId=o.tenancy, instanceId=x["id"]):
        if a["lifecycleState"] == "ATTACHED":
            x["publicIp"] = o.call("GET", f"vnics/{a['vnicId']}").get("publicIp")
    return x


def create(o: Oracle, code: str, branch: str, ssh: str = "", kind: Kind = GIFT) -> dict:
    home = next(r["regionName"] for r in o.all(f"tenancies/{o.tenancy}/regionSubscriptions", host="identity") if r["isHomeRegion"])
    if home != o.region:
        raise Stop(f"La macchina gratuita esiste solo nella regione principale del conto, che è {home}. Nella configurazione c'è {o.region}")
    if x := o.mine("instances", kind.name):
        if o.until(f"instances/{x['id']}", "RUNNING")["lifecycleState"] != "RUNNING":
            raise Stop("La macchina c'è già, ma è spenta: si riaccende dal pannello di Oracle, Compute, Instances, Start")
        say("La macchina c'è già, ed è accesa")
        return show(o, x)
    room(o) if kind is GIFT else trial(o)
    places = [a["name"] for a in o.all("availabilityDomains", host="identity", compartmentId=o.tenancy)]
    ubuntu = {s: o.all("images", compartmentId=o.tenancy, operatingSystem="Canonical Ubuntu", operatingSystemVersion="24.04", shape=s) for s in kind.shapes}
    image = {s: max(x, key=lambda i: i["timeCreated"]) for s, x in ubuntu.items() if x}
    meta = {"user_data": base64.b64encode(FIRST.format(code=code, branch=branch).encode()).decode()} | ({"ssh_authorized_keys": ssh} if ssh else {})
    body = {"compartmentId": o.tenancy, "displayName": kind.name, "shapeConfig": {"ocpus": CPU, "memoryInGBs": GB},
            "createVnicDetails": {"subnetId": network(o, ssh), "assignPublicIp": True}, "metadata": meta, "instanceOptions": {"areLegacyImdsEndpointsDisabled": True}}
    say(f"Chiedo una macchina {' o '.join(image)} con {CPU} processori, {GB} GB di memoria e {kind.disk} GB di disco" + (", pagata dal credito di prova" if kind is TRIAL else ""))
    turns, k, wait, told, no = [(s, p) for s in image for p in places], 0, 60, 0.0, "non c'è un'immagine di Ubuntu 24.04"
    while turns:
        shape, place = turns[k % len(turns)]
        try:
            x = o.until("instances/" + json.loads(o.ask("POST", "instances", body | {
                "availabilityDomain": place, "shape": shape, "sourceDetails": {"sourceType": "image", "imageId": image[shape]["id"], "bootVolumeSizeInGBs": kind.disk}})[0])["id"], "RUNNING")
            if x["lifecycleState"] == "RUNNING":
                return show(o, x)
            why = "la macchina è morta appena nata"
        except No as e:
            if e.status == 429:                                                      # troppe domande: si rallenta, senza perdere il turno
                wait = min(600, wait * 2)
                time.sleep(wait)
                continue
            if e.status < 500:                                                       # quel modello questo conto non lo può avere: aspettare non serve
                turns, no = [t for t in turns if t[0] != shape], str(e)
                continue
            why = e.text
        except OSError as e:                                                         # la richiesta può essere arrivata lo stesso
            why = f"la rete ha inciampato ({e})"
            if x := o.mine("instances", kind.name):
                return show(o, o.until(f"instances/{x['id']}", "RUNNING"))
        k += 1
        if time.time() - told > 3600:
            told = time.time()
            say(f"Ancora niente ({why}). Tentativi fatti: {k}. Riprovo da solo, ogni minuto o due")
        wait = max(60, wait - 15)
        time.sleep(wait)
    raise Stop(f"Oracle rifiuta: {no}")


def console(o: Oracle, x: dict) -> str:
    """Quello che la macchina ha scritto accendendosi: su Ubuntu è l'unico modo di guardarci dentro senza entrare."""
    h = o.call("POST", "instanceConsoleHistories", {"instanceId": x["id"]})
    o.until(f"instanceConsoleHistories/{h['id']}", "SUCCEEDED")
    raw, _ = o.ask("GET", f"instanceConsoleHistories/{h['id']}/data", length=1 << 20)
    o.call("DELETE", f"instanceConsoleHistories/{h['id']}")
    return raw.decode(errors="replace")


def remove(o: Oracle, kind: Kind = GIFT) -> None:
    if x := o.mine("instances", kind.name):
        o.call("DELETE", f"instances/{x['id']}", preserveBootVolume="false")
        o.until(f"instances/{x['id']}", "TERMINATED")
    if any(o.mine("instances", k.name) for k in (GIFT, TRIAL)):                      # la rete è una sola, e serve ancora all'altra
        return
    if vcn := o.mine("vcns"):
        o.call("PUT", f"routeTables/{vcn['defaultRouteTableId']}", {"routeRules": []})
        for kind in ("subnets", "internetGateways"):
            if x := o.mine(kind, vcnId=vcn["id"]):
                o.call("DELETE", f"{kind}/{x['id']}")
                o.until(f"{kind}/{x['id']}", "TERMINATED")
        o.call("DELETE", f"vcns/{vcn['id']}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cosa", choices=("crea", "stato", "togli"))
    ap.add_argument("--config", type=Path, default=Path("~/.oci/config").expanduser())
    ap.add_argument("--ramo", default="master")
    ap.add_argument("--ssh", type=Path, help="chiave pubblica con cui entrare: apre la porta 22")
    ap.add_argument("--credito", action="store_true", help="la macchina di ripiego, pagata dal credito di prova")
    ap.add_argument("--si", action="store_true", help="con «togli»: cancella davvero")
    a = ap.parse_args()
    kind = TRIAL if a.credito else GIFT
    try:
        o = Oracle(a.config)
        if a.cosa == "crea":
            ask = sys.stdin.isatty()
            code = (getpass.getpass("Codice del trasloco (mentre lo incolli non si vede): ") if ask else sys.stdin.read()).strip()
            if ask and not code and input("Non è arrivato nessun codice. Così nasce un desk nuovo, che parte da zero. È quello che vuoi? [s/N] ").strip().lower()[:1] not in ("s", "y"):
                raise Stop("Non ho creato niente. Rilancia, e quando lo chiede incolla il codice")
            if not re.fullmatch(r"[\w~.-]*", code) or not re.fullmatch(r"[\w./-]+", a.ramo):
                raise Stop("Il codice o il ramo hanno caratteri che non possono avere")
            x = create(o, code, a.ramo, a.ssh.read_text().strip() if a.ssh else "", kind)
            say(f"La macchina è accesa: {x.get('publicIp')}. Il desk ci arriva in pochi minuti: python -m desk trasloco --stato")
        elif a.cosa == "stato":
            if (x := o.mine("instances", kind.name)) is None:
                raise Stop("La macchina non c'è")
            say(f"{show(o, x)['lifecycleState']}, {x.get('publicIp')}")
            print("\n".join(console(o, x).splitlines()[-40:]))
        elif a.si:
            remove(o, kind)
            say("Cancellata")
        else:
            raise Stop("Cancella la macchina e il suo disco. Se è quello che vuoi, aggiungi --si")
    except (Stop, No, OSError) as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
