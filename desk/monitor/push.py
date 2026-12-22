"""Notifiche sul telefono (Web Push). Le cifra e le firma il desk; Apple, Google o Mozilla le consegnano senza poterle leggere.

RFC 8291 per la cifratura, RFC 8188 per la busta, RFC 8292 per la firma. Nessuna libreria in più: bastano le primitive di `cryptography`.
"""
from __future__ import annotations

import base64
import json
import os
import re
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

CURVE = ec.SECP256R1()
# Gli unici posti dove una notifica può andare: l'indirizzo arriva da fuori, e il desk non deve chiamare chiunque.
HOSTS = re.compile(r"https://([a-z0-9-]+\.)*(push\.apple\.com|fcm\.googleapis\.com|push\.services\.mozilla\.com|notify\.windows\.com)/")
CONTACT = "mailto:desk@example.com"          # chi spedisce deve dichiarare un contatto: se ne può mettere uno proprio con DESK_PUSH_CONTACT


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def derive(secret: str, what: str) -> bytes:
    """Dal solo segreto in .env escono tutte le chiavi: il gettone verso il ponte, quella dei dati, la firma delle notifiche. Da una non si risale alle altre."""
    return HKDF(hashes.SHA256(), 32, None, b"trading-desk " + what.encode()).derive(unb64(secret))


def key(secret: str) -> str:
    """La chiave privata con cui il desk firma le notifiche."""
    order = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
    return b64((int.from_bytes(derive(secret, "firma")) % (order - 1) + 1).to_bytes(32))


def _private(key: str) -> ec.EllipticCurvePrivateKey:
    return ec.derive_private_key(int.from_bytes(unb64(key)), CURVE)


def _public(k: ec.EllipticCurvePrivateKey) -> bytes:
    return k.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)


def public(key: str) -> str:
    """La chiave che il telefono usa per accettare notifiche solo da questo desk."""
    return b64(_public(_private(key)))


def encrypt(sub: dict, text: bytes, *, me: ec.EllipticCurvePrivateKey | None = None, salt: bytes | None = None) -> bytes:
    """La busta che solo quel dispositivo può aprire. `me` e `salt` nuovi ogni volta: si passano solo per i vettori di prova."""
    me, salt = me or ec.generate_private_key(CURVE), salt or os.urandom(16)
    them, auth = unb64(sub["keys"]["p256dh"]), unb64(sub["keys"]["auth"])

    def derive(secret: bytes, mix: bytes, info: bytes, n: int) -> bytes:
        return HKDF(hashes.SHA256(), n, mix, info).derive(secret)
    shared = me.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(CURVE, them))
    ikm = derive(shared, auth, b"WebPush: info\0" + them + _public(me), 32)
    box = AESGCM(derive(ikm, salt, b"Content-Encoding: aes128gcm\0", 16))
    return salt + (4096).to_bytes(4) + bytes([65]) + _public(me) + box.encrypt(derive(ikm, salt, b"Content-Encoding: nonce\0", 12), text + b"\2", None)


def vapid(url: str, key: str, until: float) -> str:
    """La firma che dice al servizio di consegna chi spedisce. Vale solo per quel servizio e non oltre 24 ore."""
    u, k = urlsplit(url), _private(key)
    claims = {"aud": f"{u.scheme}://{u.netloc}", "exp": int(until), "sub": os.environ.get("DESK_PUSH_CONTACT") or CONTACT}
    t = ".".join(b64(json.dumps(x, separators=(",", ":")).encode()) for x in ({"typ": "JWT", "alg": "ES256"}, claims))
    r, s = utils.decode_dss_signature(k.sign(t.encode(), ec.ECDSA(hashes.SHA256())))
    return f"vapid t={t}.{b64(r.to_bytes(32) + s.to_bytes(32))}, k={b64(_public(k))}"


def message(title: str, body: str, page: str, *, badge: int = 0, silent: bool = False) -> bytes:
    """Il testo nel formato che iOS mostra da solo, senza eseguire codice della pagina. Il contatore sta in due punti: dove lo legge WebKit oggi e dove lo leggeva iOS 18.4."""
    n = {"title": title[:120], "body": body[:1500], "navigate": page, "lang": "it", "silent": silent}
    m: dict = {"web_push": 8030, "notification": n}
    if badge:
        m["app_badge"] = n["app_badge"] = str(badge)
    return json.dumps(m, ensure_ascii=False, separators=(",", ":")).encode()


def request(sub: dict, text: bytes, key: str, now: float, *, ttl: int = 86400, urgent: bool = False, valid: float = 43200) -> dict:
    """La consegna già pronta: chiunque la può spedire com'è, nessuno la può leggere o cambiare."""
    if not HOSTS.match(sub["endpoint"]):
        raise ValueError("servizio di notifiche non ammesso")
    return {"url": sub["endpoint"], "body": encrypt(sub, text), "expires": now + valid, "headers": {
        "Authorization": vapid(sub["endpoint"], key, now + valid), "Content-Encoding": "aes128gcm", "TTL": str(ttl), "Urgency": "high" if urgent else "normal"}}


def deliver(r: dict, timeout: float = 10) -> int:
    """Lo stato della risposta: 201 consegnata, 404 o 410 quel dispositivo non c'è più. Se manca la rete, l'errore passa a chi chiama."""
    q = urllib.request.Request(r["url"], r["body"], {**r["headers"], "Content-Type": "application/octet-stream", "User-Agent": "desk"})
    try:
        with urllib.request.urlopen(q, timeout=timeout) as x:
            return x.status
    except urllib.error.HTTPError as e:
        return e.code
