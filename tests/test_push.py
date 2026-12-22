"""Notifiche push: la busta è quella dello standard, la firma regge, e non partono verso indirizzi qualunque."""
import json

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from desk.monitor import push

SECRET = push.b64(bytes(range(32)))


class Browser:
    """Un dispositivo iscritto alle notifiche: ha le chiavi per aprire quelle destinate a lui."""

    def __init__(self, url: str = "https://web.push.apple.com/prova") -> None:
        self.k, self.auth = ec.generate_private_key(push.CURVE), bytes(range(16))
        self.sub = {"endpoint": url, "keys": {"p256dh": push.b64(push._public(self.k)), "auth": push.b64(self.auth)}}

    def open(self, b: bytes) -> dict:
        salt, them, box = b[:16], b[21:21 + b[20]], b[21 + b[20]:]

        def derive(secret, mix, info, n):
            return HKDF(hashes.SHA256(), n, mix, info).derive(secret)
        ikm = derive(self.k.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(push.CURVE, them)), self.auth, b"WebPush: info\0" + push._public(self.k) + them, 32)
        text = AESGCM(derive(ikm, salt, b"Content-Encoding: aes128gcm\0", 16)).decrypt(derive(ikm, salt, b"Content-Encoding: nonce\0", 12), box, None)
        assert text[-1:] == b"\2"
        return json.loads(text[:-1])


def test_the_envelope_matches_the_official_example():
    """RFC 8291, appendice A: stesse chiavi, stesso sale, stessi byte."""
    sub = {"endpoint": "https://push.example.net/", "keys": {"auth": "BTBZMqHH6r4Tts7J_aSIgg", "p256dh": "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"}}
    got = push.encrypt(sub, b"When I grow up, I want to be a watermelon", me=push._private("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), salt=push.unb64("DGv6ra1nlYgDCS1FRnbzlw"))
    assert push.b64(got) == ("DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNW"
                             "QexSgSxsj_Qulcy4a-fN")


def test_only_the_right_phone_can_read_it():
    a, b = Browser(), Browser()
    r = push.request(a.sub, push.message("Titolo", "Testo è così", "https://x.example/#avvisi", badge=3), push.key(SECRET), 1000.0, urgent=True)
    m = a.open(r["body"])
    assert m["web_push"] == 8030 and m["notification"]["title"] == "Titolo" and m["notification"]["navigate"] == "https://x.example/#avvisi"
    assert m["app_badge"] == m["notification"]["app_badge"] == "3" and r["headers"]["Urgency"] == "high"      # i due punti in cui iOS cerca il numero
    with pytest.raises(Exception):  # noqa: B017
        b.open(r["body"])
    quiet = a.open(push.request(a.sub, push.message("R", "t", "https://x.example/", silent=True), push.key(SECRET), 0.0)["body"])
    assert quiet["notification"]["silent"] is True and "app_badge" not in quiet


def test_the_signature_is_ours_and_expires():
    k = push.key(SECRET)
    r = push.request(Browser().sub, b"{}", k, 1_000_000.0, valid=3600)
    t = r["headers"]["Authorization"].removeprefix("vapid t=").split(", k=")
    head, claims, sig = t[0].split(".")
    assert json.loads(push.unb64(claims)) == {"aud": "https://web.push.apple.com", "exp": 1_003_600, "sub": push.CONTACT} and t[1] == push.public(k)
    s = push.unb64(sig)
    pub = ec.EllipticCurvePublicKey.from_encoded_point(push.CURVE, push.unb64(push.public(k)))
    pub.verify(utils.encode_dss_signature(int.from_bytes(s[:32]), int.from_bytes(s[32:])), f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))


@pytest.mark.parametrize("url", ["https://example.com/x", "http://web.push.apple.com/x", "https://web.push.apple.com.example.com/x", "https://web.push.apple.com@example.com/x",
                                 "https://example.com/web.push.apple.com/", "https://evilpush.apple.com.it/x", "file:///etc/passwd", "https://127.0.0.1/", "https://xpush.apple.com/x"])
def test_it_only_calls_the_browser_makers(url):
    with pytest.raises(ValueError):
        push.request(Browser(url).sub, b"{}", push.key(SECRET), 0.0)


def test_one_secret_many_keys():
    """Dal segreto escono chiavi diverse e sempre le stesse: un riavvio non scollega nessuno."""
    assert push.key(SECRET) == push.key(SECRET) != push.key(push.b64(bytes(32)))
    assert len({push.key(SECRET), push.b64(push.derive(SECRET, "gettone")), push.b64(push.derive(SECRET, "dati")), SECRET}) == 4
    assert len(push.unb64(push.public(push.key(SECRET)))) == 65
