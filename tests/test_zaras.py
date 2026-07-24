# tests/test_zaras.py
"""A pozíció-zárási logika tesztjei: napvégi zárás és időalapú kilépés.

MIÉRT KRITIKUS a napvégi zárás: a bracket stop a brókernél ül, de éjszaka nem
él. Ha a pozíció átmegy a következő napra, a nyitási gap ÁTUGORHATJA a stopot —
az csak nyitás után aktiválódik újra. Daytrade botnál ez elfogadhatatlan.
"""

import pandas as pd
import pytest


def napvegi_zaras_esedekes(piac, perc_zaras_elott):
    """Az app.py implementációja, izoláltan tesztelve."""
    if not piac.get("elerheto") or not piac.get("nyitva") or piac.get("kovetkezo_zaras") is None:
        return False, None
    zaras = pd.Timestamp(piac["kovetkezo_zaras"])
    most = pd.Timestamp(piac["most"]) if piac.get("most") is not None else pd.Timestamp.now(tz="UTC")
    if zaras.tzinfo is None:
        zaras = zaras.tz_localize("UTC")
    if most.tzinfo is None:
        most = most.tz_localize("UTC")
    hatra = (zaras - most).total_seconds() / 60.0
    return (0 <= hatra <= perc_zaras_elott), hatra


def ido_alapu_kilepes_esedekes(allapot, max_perc):
    if not max_perc or not allapot or not allapot.get("belepes_ido"):
        return False, None
    try:
        belepes = pd.Timestamp(allapot["belepes_ido"])
    except (ValueError, TypeError):
        return False, None
    eltelt = (pd.Timestamp.now() - belepes).total_seconds() / 60.0
    return eltelt >= max_perc, eltelt


def _piac(perc_zarasig, nyitva=True, elerheto=True):
    most = pd.Timestamp("2026-07-21 19:00", tz="UTC")
    return {"elerheto": elerheto, "nyitva": nyitva, "most": most,
            "kovetkezo_zaras": most + pd.Timedelta(minutes=perc_zarasig)}


# ------------------------------------------------------------- napvégi zárás
@pytest.mark.parametrize("hatra,kuszob,vart", [
    (5, 10, True),     # 5 perc a zárásig, 10 perces küszöb -> zárni kell
    (10, 10, True),    # pontosan a küszöbön
    (11, 10, False),   # még korai
    (60, 10, False),
    (0, 10, True),     # épp záráskor
])
def test_napvegi_zaras_idozites(hatra, kuszob, vart):
    esedekes, _ = napvegi_zaras_esedekes(_piac(hatra), kuszob)
    assert esedekes is vart


def test_zart_piacon_nincs_napvegi_zaras():
    esedekes, _ = napvegi_zaras_esedekes(_piac(5, nyitva=False), 10)
    assert esedekes is False


def test_elerhetetlen_ora_eseten_nem_zar():
    """Ha a piaci óra nem elérhető, ne zárjunk vaktában."""
    esedekes, hatra = napvegi_zaras_esedekes(_piac(5, elerheto=False), 10)
    assert esedekes is False and hatra is None


def test_hianyzo_zarasi_ido():
    assert napvegi_zaras_esedekes(
        {"elerheto": True, "nyitva": True, "kovetkezo_zaras": None}, 10) == (False, None)


def test_hatralevo_perc_visszaadasa():
    _, hatra = napvegi_zaras_esedekes(_piac(37), 10)
    assert hatra == pytest.approx(37.0)


# ---------------------------------------------------------- időalapú kilépés
def _allapot(perce_nyitva):
    return {"belepes_ido": (pd.Timestamp.now() - pd.Timedelta(minutes=perce_nyitva)).isoformat()}


@pytest.mark.parametrize("nyitva_perc,limit,vart", [
    (100, 60, True),
    (60, 60, True),
    (30, 60, False),
    (5, 60, False),
])
def test_ido_alapu_kilepes(nyitva_perc, limit, vart):
    esedekes, _ = ido_alapu_kilepes_esedekes(_allapot(nyitva_perc), limit)
    assert esedekes is vart


def test_kikapcsolt_ido_kilepes():
    """0 perc = kikapcsolva, sosem zár."""
    assert ido_alapu_kilepes_esedekes(_allapot(9999), 0) == (False, None)


def test_hianyzo_allapot_vagy_belepesi_ido():
    """Régi, belépési idő nélküli állapot ne okozzon zárást vagy hibát."""
    assert ido_alapu_kilepes_esedekes(None, 60) == (False, None)
    assert ido_alapu_kilepes_esedekes({}, 60) == (False, None)
    assert ido_alapu_kilepes_esedekes({"entry_price": 100}, 60) == (False, None)


def test_hibas_idobelyeg_nem_dob_kivetelt():
    esedekes, _ = ido_alapu_kilepes_esedekes({"belepes_ido": "nem-datum"}, 60)
    assert esedekes is False


def test_eltelt_ido_visszaadasa():
    _, eltelt = ido_alapu_kilepes_esedekes(_allapot(45), 60)
    assert eltelt == pytest.approx(45.0, abs=1.0)
