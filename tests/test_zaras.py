# tests/test_zaras.py
"""A pozíció-zárási logika tesztjei: napvégi zárás és időalapú kilépés.

MIÉRT KRITIKUS a napvégi zárás: a bracket stop a brókernél ül, de éjszaka nem
él. Ha a pozíció átmegy a következő napra, a nyitási gap ÁTUGORHATJA a stopot —
az csak nyitás után aktiválódik újra. Daytrade botnál ez elfogadhatatlan.
"""

import pandas as pd
import pytest


from zoneinfo import ZoneInfo

NY_TZ = ZoneInfo("America/New_York")


def _helyi_ora_zarasig(most=None):
    """Az app.py tartalék-becslője, izoláltan."""
    most = pd.Timestamp.now(tz=NY_TZ) if most is None else pd.Timestamp(most).tz_convert(NY_TZ)
    if most.weekday() >= 5:
        return None
    nyitas = most.normalize() + pd.Timedelta(hours=9, minutes=30)
    zaras = most.normalize() + pd.Timedelta(hours=16)
    if not (nyitas <= most <= zaras):
        return None
    return (zaras - most).total_seconds() / 60.0


def napvegi_zaras_esedekes(piac, perc_zaras_elott, most=None):
    """Az app.py implementációja, izoláltan tesztelve.
    Visszaad: (esedékes, hátra_perc, forras)."""
    if piac.get("elerheto") and piac.get("kovetkezo_zaras") is not None:
        if not piac.get("nyitva"):
            return False, None, "zarva"
        zaras = pd.Timestamp(piac["kovetkezo_zaras"])
        mo = pd.Timestamp(piac["most"]) if piac.get("most") is not None else pd.Timestamp.now(tz="UTC")
        if zaras.tzinfo is None:
            zaras = zaras.tz_localize("UTC")
        if mo.tzinfo is None:
            mo = mo.tz_localize("UTC")
        hatra = (zaras - mo).total_seconds() / 60.0
        return (0 <= hatra <= perc_zaras_elott), hatra, "naptar"
    hatra = _helyi_ora_zarasig(most)
    if hatra is None:
        return False, None, "nincs"
    return (0 <= hatra <= perc_zaras_elott), hatra, "helyi_ora"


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
    esedekes, _, forras = napvegi_zaras_esedekes(_piac(hatra), kuszob)
    assert esedekes is vart
    assert forras == "naptar"


def test_zart_piacon_nincs_napvegi_zaras():
    esedekes, _, forras = napvegi_zaras_esedekes(_piac(5, nyitva=False), 10)
    assert esedekes is False and forras == "zarva"


def test_hatralevo_perc_visszaadasa():
    _, hatra, _ = napvegi_zaras_esedekes(_piac(37), 10)
    assert hatra == pytest.approx(37.0)


# ══════════════════════════════════════ FAIL-CLOSED (2026-09-16 tanulsága)
# A RÉGI VISELKEDÉS — és a régi teszt, ami ELVÁRÁSKÉNT rögzítette:
#     def test_elerhetetlen_ora_eseten_nem_zar():
#         """Ha a piaci óra nem elérhető, ne zárjunk vaktában."""
#         assert napvegi_zaras_esedekes(_piac(5, elerheto=False), 10) == (False, None)
#
# Ez FAIL-OPEN volt: ha a bróker órája bármiért nem jött meg (2026-09-16-án 18:38-kor
# 30 termékre dobott DNS-hibát a gép), a rendszer úgy viselkedett, mintha nem lenne
# zárási teendő — se zárás, se figyelmeztetés, a `None` hátralévő perc miatt még a
# "zárás X perc múlva" kiírás sem. Aznap egy MSTR short átragadt éjszakára.
#
# A napvégi zárás a nap legfontosabb védelmi lépése; nem maradhat el NÉMÁN.
# Egy fölösleges zárási kísérlet olcsó (zárt piacon a zar_poziciot elutasítja),
# egy elmaradt zárás viszont egy éjszakán át gap-nek kitett pozíciót jelent.

def test_naptar_nelkul_a_HELYI_ORA_dont():
    """A javítás lényege: nincs naptár -> nem hallgatunk, hanem becslünk."""
    most = pd.Timestamp("2026-09-16 15:30", tz=NY_TZ)          # 30 perc a zárásig
    esedekes, hatra, forras = napvegi_zaras_esedekes(
        _piac(5, elerheto=False), 30, most=most)
    assert esedekes is True
    assert forras == "helyi_ora", "a hívónak tudnia kell, hogy tartalékból dolgozunk"
    assert hatra == pytest.approx(30.0)


def test_naptar_nelkul_korai_idoben_meg_nem_zar():
    most = pd.Timestamp("2026-09-16 12:00", tz=NY_TZ)          # 240 perc a zárásig
    esedekes, hatra, forras = napvegi_zaras_esedekes(
        _piac(5, elerheto=False), 30, most=most)
    assert esedekes is False and forras == "helyi_ora"
    assert hatra == pytest.approx(240.0)


def test_hianyzo_zarasi_ido_is_a_tartalekra_esik():
    most = pd.Timestamp("2026-09-16 15:45", tz=NY_TZ)
    esedekes, _, forras = napvegi_zaras_esedekes(
        {"elerheto": True, "nyitva": True, "kovetkezo_zaras": None}, 30, most=most)
    assert esedekes is True and forras == "helyi_ora"


@pytest.mark.parametrize("cimke,ido", [
    ("szombat", "2026-09-19 15:30"),
    ("vasárnap", "2026-09-20 15:30"),
    ("nyitás előtt", "2026-09-16 08:00"),
    ("zárás után", "2026-09-16 17:00"),
])
def test_kereskedesi_idon_kivul_nincs_teendo(cimke, ido):
    """A tartalék nem riaszthat éjjel-nappal — csak kereskedési időben."""
    esedekes, hatra, forras = napvegi_zaras_esedekes(
        _piac(5, elerheto=False), 30, most=pd.Timestamp(ido, tz=NY_TZ))
    assert esedekes is False and hatra is None and forras == "nincs"


def test_a_NAPTAR_elsobbseget_elvez():
    """Ha a bróker órája megvan, azt használjuk — a tartalék csak vészhelyzetre van.
    (A naptár ismeri az ünnepnapokat és a fél napos zárásokat, a helyi óra nem.)"""
    most = pd.Timestamp("2026-09-16 15:30", tz=NY_TZ)          # helyi óra: 30 perc
    _, hatra, forras = napvegi_zaras_esedekes(_piac(120), 30, most=most)
    assert forras == "naptar"
    assert hatra == pytest.approx(120.0), "a naptár szerinti értéket kell visszaadni"


def test_fel_napos_zaras_a_naptarbol_jon():
    """Fél napos kereskedés (13:00 ET): a naptár tudja, a helyi óra nem — ezért
    fontos, hogy a naptár elsőbbséget élvezzen."""
    esedekes, hatra, forras = napvegi_zaras_esedekes(_piac(20), 30)
    assert esedekes is True and forras == "naptar" and hatra == pytest.approx(20.0)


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
