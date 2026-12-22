import asyncio

import pytest

from desk.data.hyperliquid import every


def test_basket_is_all_or_nothing():
    calls = {}

    async def flaky(c):                                # una moneta fallisce la prima volta: si riprova solo quella
        calls[c] = calls.get(c, 0) + 1
        if c == "B" and calls[c] == 1:
            raise RuntimeError("429")
        return c.lower()
    assert asyncio.run(every(flaky, ["A", "B", "C"], wait=0)) == ["a", "b", "c"]
    assert calls == {"A": 1, "B": 2, "C": 1}

    async def dead(c):
        if c == "B":
            raise RuntimeError("429")
        return c
    with pytest.raises(RuntimeError, match="dati mancanti per B"):
        asyncio.run(every(dead, ["A", "B"], wait=0))


def test_the_candle_that_just_closed_must_be_there():
    """Alle 00:02 la candela delle 23 può non essere ancora pubblicata: senza questo controllo si terrebbe per un giorno la decisione di ieri."""
    from desk.data.hyperliquid import closed
    h = 3_600_000
    m = 1_800_000_000_000 // (24 * h) * 24 * h                            # una mezzanotte UTC
    closed([m - h] * 45, "1h", m + 120_000)
    closed([m - h] * 40 + [m - 2 * h] * 5, "1h", m + 120_000)               # qualche moneta poco scambiata può mancare
    with pytest.raises(SystemExit, match="solo per 0 monete su 45"):
        closed([m - 2 * h] * 45, "1h", m + 120_000)
    closed([m - 2 * h] * 45, "1h", m - 1)                                 # un istante prima della mezzanotte la candela delle 23 è ancora aperta
