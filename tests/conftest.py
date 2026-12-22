import pytest

from desk.core.journal import Journal
from desk.core.killswitch import KillSwitch
from desk.core.ledger import Ledger
from desk.core.risk import RiskEngine
from desk.core.types import Instrument

T0 = 1_800_000_000.0


@pytest.fixture
def desk(tmp_path):
    """Desk minimo da 100k con uno strumento per classe, tutti quotati."""
    lg = Ledger(100_000)
    for iid, cls, cl, px in [("BTC", "crypto", "", 50_000), ("ETH", "crypto", "", 2_000), ("SPX", "index", "", 7_000),
                             ("NVDA", "equity", "", 140), ("EUR", "fx", "-usd", 1.07), ("JPY", "fx", "usd", 160),
                             ("OIL", "commodity", "", 80), ("YES", "prediction", "", 0.40)]:
        lg.add_instrument(Instrument(iid, cls, 0.0005, 0.0002, cl))
        half = 0.005 if cls == "prediction" else px * 1e-4
        lg.on_mark(iid, px - half, px + half, T0)
    j = Journal(tmp_path / "j")
    r = RiskEngine(lg, KillSwitch(tmp_path / "v"), j)
    r.tick(T0)
    yield r
    j.close()
