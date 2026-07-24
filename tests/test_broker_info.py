# tests/test_broker_info.py
"""Az eszköz-ellenőrzés és a kereskedési naptár tesztjei.

HÁTTÉR: a bot eddig VAKON küldött short megbízást. Ha egy papír nem shortolható
(shortable=False) vagy hard-to-borrow, a megbízás a brókernél szállt volna el —
feleslegesen, egy előre ellenőrizhető okból.
"""

import pandas as pd
import pytest

import broker_info as binfo


class FakeAsset:
    def __init__(self, tradable=True, shortable=True, easy_to_borrow=True,
                 fractionable=False, marginable=True):
        self.tradable = tradable
        self.shortable = shortable
        self.easy_to_borrow = easy_to_borrow
        self.fractionable = fractionable
        self.marginable = marginable


class FakeClient:
    def __init__(self, asset=None, dob=False):
        self._asset, self._dob = asset or FakeAsset(), dob
        self.hivasok = 0

    def get_asset(self, symbol):
        self.hivasok += 1
        if self._dob:
            raise RuntimeError("API hiba")
        return self._asset


@pytest.fixture(autouse=True)
def tiszta_cache():
    binfo._cache.clear()
    yield
    binfo._cache.clear()


# --------------------------------------------------------------- eszközinfó
def test_normal_eszkoz_minden_engedelyezett():
    c = FakeClient(FakeAsset())
    assert binfo.belepes_engedelyezett(c, "QQQ", "VÉTEL") == (True, "")
    assert binfo.belepes_engedelyezett(c, "QQQ", "ELADÁS") == (True, "")


def test_nem_shortolhato_papir_blokkolja_a_shortot():
    c = FakeClient(FakeAsset(shortable=False))
    ok, indok = binfo.belepes_engedelyezett(c, "XYZ", "ELADÁS")
    assert ok is False and "nem shortolható" in indok
    # de a VÉTEL mehet
    assert binfo.belepes_engedelyezett(c, "XYZ", "VÉTEL")[0] is True


def test_hard_to_borrow_blokkolja_a_shortot():
    c = FakeClient(FakeAsset(shortable=True, easy_to_borrow=False))
    ok, indok = binfo.belepes_engedelyezett(c, "XYZ", "ELADÁS")
    assert ok is False and "kölcsönözhető" in indok


def test_nem_kereskedheto_papir_mindket_iranyt_blokkolja():
    c = FakeClient(FakeAsset(tradable=False))
    assert binfo.belepes_engedelyezett(c, "XYZ", "VÉTEL")[0] is False
    assert binfo.belepes_engedelyezett(c, "XYZ", "ELADÁS")[0] is False


def test_api_hiba_eseten_ENGEDUNK():
    """Ha nem tudjuk ellenőrizni, ne blokkoljunk vakon — a bróker úgyis szűr."""
    c = FakeClient(dob=True)
    assert binfo.belepes_engedelyezett(c, "QQQ", "ELADÁS") == (True, "")
    assert binfo.eszkoz_info(c, "QQQ")["elerheto"] is False


def test_cache_nem_hiv_ujra():
    c = FakeClient(FakeAsset())
    binfo.eszkoz_info(c, "QQQ")
    binfo.eszkoz_info(c, "QQQ")
    binfo.eszkoz_info(c, "QQQ")
    assert c.hivasok == 1


def test_kulon_symbol_kulon_cache():
    c = FakeClient(FakeAsset())
    binfo.eszkoz_info(c, "QQQ")
    binfo.eszkoz_info(c, "SPY")
    assert c.hivasok == 2


# ------------------------------------------------------------------ naptár
class FakeNap:
    def __init__(self, datum, nyit="09:30", zar="16:00"):
        self.date, self.open, self.close = datum, nyit, zar


class NaptarClient:
    def __init__(self, napok=None, dob=False):
        self._napok, self._dob = napok, dob

    def get_calendar(self, keres):
        if self._dob:
            raise RuntimeError("API hiba")
        return self._napok if self._napok is not None else []


def test_rendes_kereskedesi_nap():
    c = NaptarClient([FakeNap("2026-07-21")])
    n = binfo.mai_kereskedesi_nap(c, "2026-07-21")
    assert n["kereskedesi_nap"] is True and n["fel_napos"] is False
    assert n["zaras"].hour == 16


def test_fel_napos_zaras_felismerese():
    """Hálaadás utáni péntek: 13:00 ET zárás — a fix 16:00 feltevés hibás lenne."""
    c = NaptarClient([FakeNap("2026-11-27", zar="13:00")])
    n = binfo.mai_kereskedesi_nap(c, "2026-11-27")
    assert n["fel_napos"] is True and n["zaras"].hour == 13


def test_unnepnap_nincs_bejegyzes():
    c = NaptarClient([])
    n = binfo.mai_kereskedesi_nap(c, "2026-07-04")
    assert n["elerheto"] is True and n["kereskedesi_nap"] is False


def test_naptar_hiba_eseten_nem_dob():
    c = NaptarClient(dob=True)
    n = binfo.mai_kereskedesi_nap(c, "2026-07-21")
    assert n["elerheto"] is False and n["kereskedesi_nap"] is None


def test_belepesi_ablak_fel_napos_naphoz_igazodik():
    """Fél napos zárásnál az ablak vége is korábbra csúszik."""
    c = NaptarClient([FakeNap(pd.Timestamp.now(tz="America/New_York").date().isoformat(),
                              zar="13:00")])
    _ablakban, kezdet, veg = binfo.belepesi_ablak(c, kezdes_perc=30, veg_perc=30)
    assert kezdet.hour == 10 and kezdet.minute == 0
    assert veg.hour == 12 and veg.minute == 30


def test_belepesi_ablak_unnepnapon_false():
    c = NaptarClient([])
    ablakban, kezdet, veg = binfo.belepesi_ablak(c)
    assert ablakban is False and kezdet is None
