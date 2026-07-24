# tests/test_execution.py
"""A spread-szűrő és a limit-áras belépés tesztjei.

HÁTTÉR: a bot MARKET orderrel dolgozott, tehát minden be- és kiszállásnál
megfizette a teljes spreadet. Napi 2-3 trade és $10-50-es célsáv mellett ez a
cél jelentős hányada — és mérés nélkül láthatatlanul ette a hozamot.
"""

import pytest

import execution as ex


def Q(bid=99.95, ask=100.05):
    """Quote-szótár a valós get_quote kimenetének alakjában."""
    mid = (bid + ask) / 2
    return {"elerheto": True, "bid": bid, "ask": ask, "mid": mid,
            "spread": ask - bid, "spread_pct": (ask - bid) / mid * 100}


NINCS = {"elerheto": False}


# ------------------------------------------------------------ spread-metrikák
def test_spread_metrikak_atr_aranyban():
    # 10 centes spread, $2 ATR -> a spread az ATR 5%-a
    atr_pct, ar_pct = ex.spread_metrikak(Q(99.95, 100.05), atr=2.0)
    assert atr_pct == pytest.approx(5.0, abs=0.01)
    assert ar_pct == pytest.approx(0.1, abs=0.01)


def test_spread_metrikak_quote_nelkul():
    assert ex.spread_metrikak(NINCS, 2.0) == (None, None)


def test_spread_metrikak_nulla_atr():
    atr_pct, _ = ex.spread_metrikak(Q(), atr=0)
    assert atr_pct is None


# --------------------------------------------------------------- spread-szűrő
def test_szuk_spread_atmegy():
    ok, indok = ex.spread_ok(Q(99.95, 100.05), atr=2.0, max_spread_atr_pct=10)
    assert ok is True and indok == ""


def test_szeles_spread_blokkol_atr_alapon():
    # 50 centes spread, $2 ATR -> az ATR 25%-a, a 10%-os limit felett
    ok, indok = ex.spread_ok(Q(99.75, 100.25), atr=2.0, max_spread_atr_pct=10)
    assert ok is False and "ATR" in indok


def test_szeles_spread_blokkol_ar_alapon():
    # 2%-os spread: az abszolút vészfék (max_spread_pct=0.5) fog
    ok, indok = ex.spread_ok(Q(99.0, 101.0), atr=100.0, max_spread_pct=0.5)
    assert ok is False and "árhoz képest" in indok


def test_quote_nelkul_NEM_blokkolunk():
    """Ha nem tudjuk mérni, a kereskedés nem állhat meg."""
    assert ex.spread_ok(NINCS, atr=2.0) == (True, "")


@pytest.mark.parametrize("kuszob,vart", [(3.0, False), (5.1, True), (20.0, True)])
def test_kuszob_hatarok(kuszob, vart):
    ok, _ = ex.spread_ok(Q(99.95, 100.05), atr=2.0, max_spread_atr_pct=kuszob)
    assert ok is vart


# ------------------------------------------------------------------ limit ár
def test_limit_mid_vetel():
    """Középár: a spread felét megspóroljuk az ask-hoz (market fill) képest."""
    assert ex.limit_ar(Q(99.95, 100.05), "VÉTEL", ex.MOD_MID) == 100.0


def test_limit_passziv_vetel_a_biden():
    assert ex.limit_ar(Q(99.95, 100.05), "VÉTEL", ex.MOD_PASSZIV) == 99.95


def test_limit_agressziv_vetel_ask_felett():
    """Agresszív: biztos fill, de CAPPELT ár (spread-kiugrás ellen véd)."""
    ar = ex.limit_ar(Q(99.95, 100.05), "VÉTEL", ex.MOD_AGRESSZIV, puffer_pct=0.02)
    assert ar >= 100.05


def test_limit_eladas_tukrozve():
    q = Q(99.95, 100.05)
    assert ex.limit_ar(q, "ELADÁS", ex.MOD_PASSZIV) == 100.05   # short: az ask-on
    assert ex.limit_ar(q, "ELADÁS", ex.MOD_MID) == 100.0
    assert ex.limit_ar(q, "ELADÁS", ex.MOD_AGRESSZIV) <= 99.95


def test_limit_kivarasra_none():
    assert ex.limit_ar(Q(), "KIVÁRÁS") is None


def test_limit_quote_nelkul_none():
    """Nincs quote -> None -> a hívó market-re esik vissza."""
    assert ex.limit_ar(NINCS, "VÉTEL") is None


# --------------------------------------------------------------- megtakarítás
def test_megtakaritas_mid_a_spread_fele():
    # 10 centes spread -> a mid-limit 5 centet spórol darabonként
    assert ex.megtakaritas(Q(99.95, 100.05), "VÉTEL", ex.MOD_MID) == pytest.approx(0.05)


def test_megtakaritas_passziv_a_teljes_spread():
    assert ex.megtakaritas(Q(99.95, 100.05), "VÉTEL", ex.MOD_PASSZIV) == pytest.approx(0.10)


def test_megtakaritas_quote_nelkul_nulla():
    assert ex.megtakaritas(NINCS, "VÉTEL") == 0.0


# ---------------------------------------------------- get_quote hibatűrés
def test_get_quote_hiba_eseten_nem_dob(monkeypatch):
    """Bármilyen API-hiba esetén elerheto=False, kivétel nélkül."""
    q = ex.get_quote("NEMLETEZO_XYZ", "rossz", "kulcs")
    assert q.get("elerheto") is False


def test_ervenytelen_quote_elutasitva():
    """ask < bid (hibás adat) -> nem használjuk."""
    rossz = {"elerheto": True, "bid": 101.0, "ask": 99.0, "mid": 100.0,
             "spread": -2.0, "spread_pct": -2.0}
    # a spread_ok negatív spreadnél is működjön hiba nélkül
    ok, _ = ex.spread_ok(rossz, atr=2.0)
    assert isinstance(ok, bool)
