# tests/test_belepesi_ablak_14.py
"""BELÉPÉSI ABLAK: utolsó új belépés 14:00 NY (2026-12-19 óta).

Indok: a 14:00 ET utáni valós kötések (22 db) átlaga −0,21R volt, a szimulációban
a szűrő kis, de mindkét félévben azonos irányú javulást adott. Csak az ÚJ
belépéseket érinti — a nyitott pozíciók kezelése és a 15:35-ös napvégi zárás marad.
"""

from datetime import time as dtime

import pandas as pd
import pytest

import strategy
from strategy import session_ok, UTOLSO_BELEPES, BELEPES_KEZDES


def test_konstansok():
    assert BELEPES_KEZDES == dtime(10, 0)
    assert UTOLSO_BELEPES == dtime(14, 0)


@pytest.mark.parametrize("ny_ido,vart", [
    ("10:00", True), ("13:59", True), ("14:00", True),
    ("14:01", False), ("14:30", False), ("15:29", False), ("15:30", False),
])
def test_nyari_es_teli_ido(ny_ido, vart):
    for nap in ("2026-07-20", "2026-12-15"):        # nyári (EDT) és téli (EST) idő
        ts = pd.Timestamp(f"{nap} {ny_ido}", tz="America/New_York").tz_convert("UTC")
        assert session_ok(ts) is vart, (nap, ny_ido)


def test_kripto_tovabbra_is_24_7():
    ts = pd.Timestamp("2026-12-15 15:00", tz="America/New_York")
    assert session_ok(ts, crypto=True) is True


def test_napvegi_zaras_ideje_nem_valtozott():
    """A szűrő csak a belépést zárja le; a napvégi zárás továbbra is zárás előtt
    25 perccel fut — ez a konstans nem lehet a belépési ablakhoz kötve."""
    assert UTOLSO_BELEPES < dtime(15, 35)
