# tests/test_zart_piac_es_hiba_throttle.py
"""Két javítás a 2026-08-27-i valós esetből.

AMI TÖRTÉNT: a szerdáról ottmaradt TSLA short zárását a rendszer hajnali 05:23-tól
tíz órán át próbálta — ZÁRT tőzsdén, piaci megbízással, ami ott nem teljesülhet.
Minden kör törölte az előző megbízást és újat küldött. Két külön baj lett belőle:

  1. FÖLÖSLEGES MEGBÍZÁS-FORGALOM zárt piacon (a zárás úgysem mehetett végbe).
  2. 60 AZONOS HIBABEJEGYZÉS a naplóban — egyetlen valódi probléma, de a napló
     használhatatlanná vált. Ez a veszélyesebb: a zajban elveszik a ritka, fontos hiba.

A javítások:
  1. `zar_poziciot` zárt piacon (részvényre) NEM küld piaci megbízást — a GTC stop
     véd, a zárás a nyitás után lehetséges. Kriptó kivétel (24/7).
  2. `log_error` throttle: azonos hibát legfeljebb 15 percenként ír ki, és megszámolja
     az elnyomott ismétléseket.
"""

import time

import pytest

import trade_logger as tl


# ══════════════════════════════════════════════ 1. zárt piac
def zar_poziciot_szimulacio(symbol, piac, is_crypto=False):
    """Az app.py zar_poziciot() nyitó ellenőrzésének reprodukciója.
    Visszaad: 'ZÁRÁS_INDUL' vagy kivételt dob."""
    if not is_crypto:
        if piac.get("elerheto") and not piac.get("nyitva"):
            raise RuntimeError("a piac ZÁRVA — piaci megbízással most nem zárható. "
                               "A bróker-oldali (GTC) stop véd; a zárás a nyitás után lehetséges.")
    return "ZÁRÁS_INDUL"


NYITVA = {"elerheto": True, "nyitva": True}
ZARVA = {"elerheto": True, "nyitva": False}
ISMERETLEN = {"elerheto": False, "nyitva": False}


def test_nyitott_piacon_zarhato():
    assert zar_poziciot_szimulacio("TSLA", NYITVA) == "ZÁRÁS_INDUL"


def test_zart_piacon_NEM_probalkozik():
    """A JAVÍTÁS LÉNYEGE: zárt tőzsdén nem küldünk piaci megbízást."""
    with pytest.raises(RuntimeError, match="ZÁRVA"):
        zar_poziciot_szimulacio("TSLA", ZARVA)


def test_kripto_zart_piacon_is_zarhato():
    """A kriptó 24/7 megy — rá nem vonatkozik a tőzsdei nyitvatartás."""
    assert zar_poziciot_szimulacio("BTC/USD", ZARVA, is_crypto=True) == "ZÁRÁS_INDUL"


def test_ismeretlen_piacallapotnal_megprobaljuk():
    """Ha nem tudjuk, nyitva van-e (API-hiba), NE blokkoljuk a zárást —
    a zárás képessége fontosabb, mint a fölösleges próbálkozás elkerülése."""
    assert zar_poziciot_szimulacio("TSLA", ISMERETLEN) == "ZÁRÁS_INDUL"


# ══════════════════════════════════════════════ 2. hiba-throttle
@pytest.fixture(autouse=True)
def tiszta_throttle():
    tl._hiba_utolso.clear()
    yield
    tl._hiba_utolso.clear()


def test_azonos_hiba_kulcsa_egyezik():
    """A változó részek (azonosítók, számok) nem hozhatnak létre új kulcsot."""
    a = tl._hiba_kulcs("TSLA", "nincs stop megbízás, pótlási szint: 352.20")
    b = tl._hiba_kulcs("TSLA", "nincs stop megbízás, pótlási szint: 352.22")
    assert a == b


def test_kulonbozo_hiba_kulcsa_eltero():
    a = tl._hiba_kulcs("TSLA", "nincs stop megbízás")
    b = tl._hiba_kulcs("TSLA", "a bróker nem elérhető")
    assert a != b


def test_kulonbozo_symbol_kulon_kulcs():
    a = tl._hiba_kulcs("TSLA", "nincs stop megbízás")
    b = tl._hiba_kulcs("AAPL", "nincs stop megbízás")
    assert a != b


def test_masodik_azonos_hiba_elnyomva(tmp_path, monkeypatch):
    """A 2026-08-27-i eset: 60 azonos bejegyzés helyett 1 kiírás + számláló."""
    monkeypatch.setattr(tl, "LOG_DIR", str(tmp_path))
    elso = tl.log_error("TSLA", "nincs stop megbízás, a pótlás sem sikerült")
    assert elso is not None, "az ELSŐ előfordulást mindig ki kell írni"
    for _ in range(59):
        assert tl.log_error("TSLA", "nincs stop megbízás, a pótlás sem sikerült") is None
    # 60 hívásból 1 sor a naplóban
    assert len(tl.load_log("hibak.csv")) == 1


def test_elnyomott_darabszam_megjelenik(tmp_path, monkeypatch):
    """A következő kiírás mutatja, hány ismétlés maradt ki — ne vesszen el az információ."""
    monkeypatch.setattr(tl, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(tl, "HIBA_ISMETLES_MP", 0.05)     # gyors lejárat a teszthez
    tl.log_error("TSLA", "ugyanaz a hiba")
    for _ in range(4):
        tl.log_error("TSLA", "ugyanaz a hiba")
    time.sleep(0.06)
    tl.log_error("TSLA", "ugyanaz a hiba")
    sorok = tl.load_log("hibak.csv")
    assert len(sorok) == 2
    assert "+4 azonos ismétlés elnyomva" in str(sorok.iloc[-1]["hiba"])


def test_throttle_kikapcsolhato(tmp_path, monkeypatch):
    """Kritikus, egyedi hibánál a throttle megkerülhető."""
    monkeypatch.setattr(tl, "LOG_DIR", str(tmp_path))
    for _ in range(3):
        assert tl.log_error("TSLA", "kritikus", throttle=False) is not None
    assert len(tl.load_log("hibak.csv")) == 3


def test_kulonbozo_hibak_nem_nyomjak_el_egymast(tmp_path, monkeypatch):
    monkeypatch.setattr(tl, "LOG_DIR", str(tmp_path))
    tl.log_error("TSLA", "első fajta hiba")
    tl.log_error("TSLA", "második fajta hiba")
    tl.log_error("AAPL", "első fajta hiba")
    assert len(tl.load_log("hibak.csv")) == 3
