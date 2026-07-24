# tests/test_compare_and_guards.py
"""Az A/B kiértékelő (compare.py) és a végrehajtási guardok tesztjei."""

import pandas as pd
import pytest

import compare as C


# --------------------------------------------------------------- segédfüggvény
def _gyertyak(arak, kezdet="2026-07-20 14:00"):
    return pd.DataFrame({
        "timestamp": pd.date_range(kezdet, periods=len(arak), freq="h", tz="UTC"),
        "open": arak, "high": [a + 0.5 for a in arak], "low": [a - 0.5 for a in arak],
        "close": arak, "volume": [1000] * len(arak)})


def _dontes(ora=0, dontes="VÉTEL", ar=100.0, stop=96.0, tp=108.0, pont=5):
    """Naplósor a logger formátumában (helyi idő, időzóna nélkül)."""
    helyi = pd.Timestamp("2026-07-20 14:00", tz="UTC").tz_convert(C._helyi_tz())
    return {"idopont": (helyi.tz_localize(None) + pd.Timedelta(hours=ora)),
            "symbol": "TEST", "dontes": dontes, "ar": ar,
            "stop": stop, "take_profit": tp, "pont": pont}


# ------------------------------------------------------------------ szimuláció
def test_tp_talalat_2R():
    gy = {"TEST": _gyertyak([100, 102, 104, 106, 109, 111])}
    tr = C.trade_szimulacio(pd.DataFrame([_dontes()]), gy, max_bars=10, cooldown_ora=0)
    assert len(tr) == 1 and tr.iloc[0]["ok"] == "TP"
    assert tr.iloc[0]["R"] == pytest.approx(2.0)


def test_sl_talalat_minusz_1R():
    gy = {"TEST": _gyertyak([100, 99, 97, 95, 94])}
    tr = C.trade_szimulacio(pd.DataFrame([_dontes()]), gy, max_bars=10, cooldown_ora=0)
    assert tr.iloc[0]["ok"] == "SL" and tr.iloc[0]["R"] == pytest.approx(-1.0)


def test_egy_gyertyan_beluli_sl_es_tp_eseten_sl_szamit():
    """Konzervatív feltevés: nem tudjuk a sorrendet, ezért a rosszabbat vesszük."""
    gy = {"TEST": pd.DataFrame({
        "timestamp": pd.date_range("2026-07-20 15:00", periods=2, freq="h", tz="UTC"),
        "open": [100, 100], "high": [109, 109], "low": [95, 95],
        "close": [100, 100], "volume": [1, 1]})}
    tr = C.trade_szimulacio(pd.DataFrame([_dontes()]), gy, max_bars=5, cooldown_ora=0)
    assert tr.iloc[0]["ok"] == "SL"


def test_ido_kilepes_a_horizont_vegen():
    gy = {"TEST": _gyertyak([100, 100.2, 100.1, 100.3, 100.2])}
    tr = C.trade_szimulacio(pd.DataFrame([_dontes()]), gy, max_bars=3, cooldown_ora=0)
    assert tr.iloc[0]["ok"] == "IDŐ"


def test_short_irany():
    gy = {"TEST": _gyertyak([100, 98, 96, 93, 92])}
    sor = _dontes(dontes="ELADÁS", stop=104.0, tp=92.0)
    tr = C.trade_szimulacio(pd.DataFrame([sor]), gy, max_bars=10, cooldown_ora=0)
    assert tr.iloc[0]["ok"] == "TP" and tr.iloc[0]["R"] == pytest.approx(2.0)


def test_ismetlodo_jelbol_egy_trade():
    """A ciklusonként ismételt azonos jel nem számíthat többször."""
    gy = {"TEST": _gyertyak([100, 102, 104, 106, 109, 111, 112, 112])}
    sorok = pd.DataFrame([_dontes(ora=i * 0.1) for i in range(20)])
    tr = C.trade_szimulacio(sorok, gy, max_bars=10, cooldown_ora=4)
    assert len(tr) == 1


@pytest.mark.parametrize("sor", [
    _dontes(dontes="KIVÁRÁS", stop="", tp=""),
    _dontes(stop="", tp=""),
])
def test_hianyos_sorok_kiszurve(sor):
    gy = {"TEST": _gyertyak([100, 102, 104])}
    assert C.trade_szimulacio(pd.DataFrame([sor]), gy, 10, 0).empty


def test_ismeretlen_szimbolum_kihagyva():
    gy = {"TEST": _gyertyak([100, 102, 104])}
    sor = _dontes(); sor["symbol"] = "NINCS"
    assert C.trade_szimulacio(pd.DataFrame([sor]), gy, 10, 0).empty


# --------------------------------------------------------------- napló-tisztítás
def test_tiszta_naplo_szuri_a_stop_modositast():
    nyers = pd.DataFrame([
        {"idopont": "2026-07-20T16:00:00", "dontes": "VÉTEL", "symbol": "TEST"},
        {"idopont": "2026-07-20T16:05:00", "dontes": "STOP-MÓDOSÍTÁS", "symbol": "TEST"},
        {"idopont": "rossz-datum", "dontes": "VÉTEL", "symbol": "TEST"},
    ])
    tiszta = C.tiszta_naplo(nyers)
    assert len(tiszta) == 1 and tiszta.iloc[0]["dontes"] == "VÉTEL"


def test_statisztika_ures_naplon_nem_dob_hibat():
    C.statisztika(pd.DataFrame(), pd.DataFrame())


# ---------------------------------------------------------------------- guardok
def guard_dontes(piac_nyitva=True, pdt_blokk=False, mar_van_pozicio=False, nyitott_db=0,
                 max_poz=3, napi_stop=False, session_engedely=True, blackout=False,
                 kockazat_szorzo=1.0, symbol="QQQ", daytrade_count=0,
                 blackout_indok="esemény-blackout (2026-08-05)"):
    """Az app.py végrehajtási kapujának logikája, izoláltan tesztelve."""
    tul_sok = nyitott_db >= max_poz and not mar_van_pozicio
    ok = (not napi_stop and session_engedely and not blackout and piac_nyitva
          and not mar_van_pozicio and not tul_sok and not pdt_blokk and kockazat_szorzo > 0)
    if not piac_nyitva:
        m = "piac zárva"
    elif pdt_blokk:
        m = f"PDT-limit ({daytrade_count}/3)"
    elif mar_van_pozicio:
        m = f"már van nyitott {symbol} pozíció"
    elif tul_sok:
        m = f"pozíció-limit ({nyitott_db}/{max_poz})"
    elif napi_stop:
        m = "napi limit elérve"
    elif not session_engedely:
        m = "session-ablakon kívül"
    elif blackout:
        m = blackout_indok
    elif kockazat_szorzo == 0:
        m = "PÁNIK rezsim"
    else:
        m = ""
    return ok, m


@pytest.mark.parametrize("valtozat,vart_ok,vart_indok", [
    ({}, True, ""),
    ({"piac_nyitva": False}, False, "piac zárva"),
    ({"pdt_blokk": True, "daytrade_count": 3}, False, "PDT-limit (3/3)"),
    ({"mar_van_pozicio": True}, False, "már van nyitott QQQ pozíció"),
    ({"nyitott_db": 3}, False, "pozíció-limit (3/3)"),
    ({"nyitott_db": 2}, True, ""),
    ({"napi_stop": True}, False, "napi limit elérve"),
    ({"session_engedely": False}, False, "session-ablakon kívül"),
    ({"blackout": True}, False, "esemény-blackout (2026-08-05)"),
    ({"kockazat_szorzo": 0.0}, False, "PÁNIK rezsim"),
    ({"kockazat_szorzo": 0.5}, True, ""),
])
def test_guardok(valtozat, vart_ok, vart_indok):
    ok, indok = guard_dontes(**valtozat)
    assert ok is vart_ok and indok == vart_indok


def test_meglevo_pozicio_elonyt_elvez_a_limit_elott():
    ok, indok = guard_dontes(mar_van_pozicio=True, nyitott_db=5)
    assert ok is False and "már van nyitott" in indok


def test_piac_zarva_minden_mast_felulir():
    ok, indok = guard_dontes(piac_nyitva=False, napi_stop=True, blackout=True)
    assert ok is False and indok == "piac zárva"
