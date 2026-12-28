"""Il broker contro i tipi veri di Nautilus: gira nel suo ambiente, che non è quello delle prove."""
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PY = ROOT / "envs/nautilus/bin/python"
CODE = """
from types import SimpleNamespace as N
from desk.nt.host import Host, NautilusBroker, Quantity, exact

bad = [n for n in range(1, 3_000_000, 37) if exact(Quantity(float(n), 0)) != n]
assert not bad, bad[:3]
assert Quantity(517365.0, 0).as_double() != 517365.0, "as_double ora è esatto: `exact` non serve più"

def broker(order, t=100.0):
    sent = []
    s = N(clock=N(timestamp_ns=lambda: int(t * 1e9)), cache=N(order=lambda c: order), live_orders={"D1": N(client_order_id="D1")}, cancel_order=sent.append)
    b = NautilusBroker()
    b.s = s
    return b, sent

b, sent = broker(None)                                                   # tolto dalla memoria del motore
assert b.cancel("D1") is False and not sent and not b.s.live_orders
assert b.cancel("D1") is False                                           # il desk lo chiede ancora: la risposta è la stessa
b, sent = broker(N(is_closed=True, ts_last=int(90e9)))                   # finito da dieci secondi
assert b.cancel("D1") is False and not sent
b, sent = broker(N(is_closed=True, ts_last=int(99.9e9)))                 # appena finito: la notizia può essere ancora in viaggio
assert b.cancel("D1") is None and not sent and b.s.live_orders
b, sent = broker(N(is_closed=False, ts_last=int(90e9)))
assert b.cancel("D1") is None and sent == ["D1"]
"""


@pytest.mark.skipif(not PY.exists(), reason="manca l'ambiente nautilus")
def test_broker_with_the_real_types():
    r = subprocess.run([PY, "-c", CODE], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
