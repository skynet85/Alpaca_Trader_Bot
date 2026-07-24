# tests/test_vegrehajtas_ellenorzes.py
"""A végrehajtás előtti épszerűségi ellenőrzés tesztjei.

HÁTTÉR: a stop és a cél a JEL-GYERTYA záróárából számolódik, de a végrehajtás
a ciklus VÉGÉN történik (rangsoros kiosztás). Egy hosszabb ciklus alatt az ár
elmozdulhat annyira, hogy a stop már a rossz oldalon legyen — ilyenkor a
pozíció a beküldés pillanatában kiütne. Ezt szűrjük ki.
"""

import pytest


def kihagyando(dontes, elo_ar, stop, tp):
    """Az app.py ellenőrzése, izoláltan. True = ne küldjük be a megbízást."""
    rossz_oldal = ((dontes == "VÉTEL" and elo_ar <= stop) or
                   (dontes == "ELADÁS" and elo_ar >= stop))
    cel_elerve = ((dontes == "VÉTEL" and elo_ar >= tp) or
                  (dontes == "ELADÁS" and elo_ar <= tp))
    return rossz_oldal or cel_elerve


# ------------------------------------------------------------------ LONG
def test_long_normal_eset_beküldheto():
    # belépés 100, stop 96, cél 108 — az ár 100.5-re mozdult: rendben
    assert kihagyando("VÉTEL", 100.5, 96.0, 108.0) is False


def test_long_ar_a_stop_ala_esett():
    """Az ár már a stop alatt -> azonnal kiütne, ne küldjük be."""
    assert kihagyando("VÉTEL", 95.5, 96.0, 108.0) is True


def test_long_ar_pontosan_a_stopon():
    assert kihagyando("VÉTEL", 96.0, 96.0, 108.0) is True


def test_long_ar_mar_elerte_a_celt():
    """A mozgás lefutott — belépni már értelmetlen."""
    assert kihagyando("VÉTEL", 108.5, 96.0, 108.0) is True


# ----------------------------------------------------------------- SHORT
def test_short_normal_eset_bekuldheto():
    # short belépés 100, stop 104, cél 92 — az ár 99.5: rendben
    assert kihagyando("ELADÁS", 99.5, 104.0, 92.0) is False


def test_short_ar_a_stop_fole_ment():
    assert kihagyando("ELADÁS", 104.5, 104.0, 92.0) is True


def test_short_ar_pontosan_a_stopon():
    assert kihagyando("ELADÁS", 104.0, 104.0, 92.0) is True


def test_short_ar_mar_elerte_a_celt():
    assert kihagyando("ELADÁS", 91.5, 104.0, 92.0) is True


# ------------------------------------------------------------- határesetek
@pytest.mark.parametrize("elo_ar,vart", [
    (96.01, False),   # épp a stop felett
    (107.99, False),  # épp a cél alatt
    (96.0, True),
    (108.0, True),
])
def test_long_hatarok(elo_ar, vart):
    assert kihagyando("VÉTEL", elo_ar, 96.0, 108.0) is vart


def test_kis_elmozdulas_nem_akadaly():
    """A normál, jel utáni kis elmozdulás nem blokkolhat."""
    for ar in (99.0, 100.0, 101.0, 105.0):
        assert kihagyando("VÉTEL", ar, 96.0, 108.0) is False
