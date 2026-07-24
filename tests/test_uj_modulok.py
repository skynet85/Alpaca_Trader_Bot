# tests/test_uj_modulok.py
"""A korreláció-szűrő, az értesítések és az attribúció tesztjei."""

import sys
import types

import pandas as pd
import pytest

from strategy import korrelacios_konfliktus

CSOPORTOK = {
    "US_INDEX": ["QQQ", "SPY", "IWM", "DIA", "XLK"],
    "NEMESFEM": ["GLD", "SLV"],
}


# ------------------------------------------------------- korreláció-szűrő
def test_azonos_csoport_blokkol():
    konfl, ok = korrelacios_konfliktus("SPY", {"QQQ"}, CSOPORTOK)
    assert konfl is True and "US_INDEX" in ok and "QQQ" in ok


def test_mas_csoport_nem_blokkol():
    assert korrelacios_konfliktus("GLD", {"QQQ"}, CSOPORTOK) == (False, "")


def test_ures_foglalt_nem_blokkol():
    assert korrelacios_konfliktus("QQQ", set(), CSOPORTOK)[0] is False


def test_sajat_maga_nem_konfliktus():
    """A saját szimbólum a foglaltak közt nem számít (duplikációt más guard fogja)."""
    assert korrelacios_konfliktus("QQQ", {"QQQ"}, CSOPORTOK)[0] is False


def test_csoporton_kivuli_termek():
    assert korrelacios_konfliktus("XLE", {"QQQ", "GLD"}, CSOPORTOK)[0] is False


def test_max_ketto_engedelyezheto():
    assert korrelacios_konfliktus("SPY", {"QQQ"}, CSOPORTOK, max_egy_csoportbol=2)[0] is False
    assert korrelacios_konfliktus("IWM", {"QQQ", "SPY"}, CSOPORTOK, max_egy_csoportbol=2)[0] is True


def test_ures_csoportok():
    assert korrelacios_konfliktus("QQQ", {"SPY"}, {})[0] is False
    assert korrelacios_konfliktus("QQQ", {"SPY"}, None)[0] is False


def test_a_valos_csoportok_lefedik_az_osszes_termeket():
    from assets import TRADABLE_ASSETS, KORRELACIOS_CSOPORTOK
    lefedett = {s for tagok in KORRELACIOS_CSOPORTOK.values() for s in tagok}
    hianyzo = set(TRADABLE_ASSETS) - lefedett
    assert not hianyzo, f"csoport nélküli termékek: {hianyzo}"


# ----------------------------------------------------------- értesítések
def test_ertesites_kulcs_nelkul_noop(monkeypatch):
    import notifications as notif
    monkeypatch.setattr(notif, "TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setattr(notif, "TELEGRAM_CHAT_ID", "")
    monkeypatch.setattr(notif, "SMTP_HOST", "")
    assert notif.ertesit("teszt", "üzenet") is False


def test_ertesites_telegram_hivas(monkeypatch):
    import notifications as notif
    monkeypatch.setattr(notif, "TELEGRAM_BOT_TOKEN", "T")
    monkeypatch.setattr(notif, "TELEGRAM_CHAT_ID", "C")
    monkeypatch.setattr(notif, "SMTP_HOST", "")
    hivasok = []

    class Valasz:
        status_code = 200

    monkeypatch.setattr(notif.requests, "post",
                        lambda url, json=None, timeout=None: hivasok.append((url, json)) or Valasz())
    assert notif.ertesit("CÍM", "SZÖVEG", hatterben=False) is True
    assert len(hivasok) == 1
    assert "botT/sendMessage" in hivasok[0][0]
    assert "CÍM" in hivasok[0][1]["text"] and "SZÖVEG" in hivasok[0][1]["text"]


def test_ertesitesi_hiba_nem_dob_kivetelt(monkeypatch):
    import notifications as notif
    monkeypatch.setattr(notif, "TELEGRAM_BOT_TOKEN", "T")
    monkeypatch.setattr(notif, "TELEGRAM_CHAT_ID", "C")
    monkeypatch.setattr(notif, "SMTP_HOST", "")

    def robban(*a, **k):
        raise RuntimeError("hálózat le")

    monkeypatch.setattr(notif.requests, "post", robban)
    assert notif.ertesit("x", "y", hatterben=False) is True  # nem dob kivételt


def test_belepes_uzenet_formatum(monkeypatch):
    import notifications as notif
    monkeypatch.setattr(notif, "TELEGRAM_BOT_TOKEN", "T")
    monkeypatch.setattr(notif, "TELEGRAM_CHAT_ID", "C")
    monkeypatch.setattr(notif, "SMTP_HOST", "")
    rogzitett = {}

    class Valasz:
        status_code = 200

    monkeypatch.setattr(notif.requests, "post",
                        lambda url, json=None, timeout=None: rogzitett.update(json) or Valasz())
    # monkeypatch-csel cseréljük, hogy a teszt után visszaálljon (kézi átírás
    # beszennyezné a többi tesztet!)
    monkeypatch.setattr(notif, "ertesit",
                        lambda cim, uzenet, hatterben=True: notif._telegram(cim, uzenet))
    notif.belepes("QQQ", "VÉTEL", 5, 700.0, 694.0, 712.0, ag="A")
    assert "QQQ" in rogzitett["text"] and "VÉTEL" in rogzitett["text"]


# ------------------------------------------------------------ attribúció
def test_szavazatok_ujraszamitasa():
    import attribution as at
    df = pd.DataFrame([
        {"dontes": "VÉTEL", "ar": 100.0, "sma50": 95.0, "sma200": 90.0, "adx": 25.0,
         "rsi": 55.0, "volumen": 2000.0, "vol_atlag": 1000.0, "atr_pct": 0.5},
        {"dontes": "ELADÁS", "ar": 100.0, "sma50": 105.0, "sma200": 110.0, "adx": 15.0,
         "rsi": 25.0, "volumen": 500.0, "vol_atlag": 1000.0, "atr_pct": 0.98},
    ])
    ki = at.szavazatok_ujraszamitasa(df)
    # 1. sor: long, minden szabály igaz
    assert ki.iloc[0]["szab_trend_sma50"] == True      # noqa: E712
    assert ki.iloc[0]["szab_adx"] == True              # noqa: E712
    assert ki.iloc[0]["szab_volumen"] == True          # noqa: E712
    assert ki.iloc[0]["szab_volatilitas"] == True      # noqa: E712
    # 2. sor: short — trend ok (ár < sma50), de ADX gyenge, RSI túladott, volumen kevés
    assert ki.iloc[1]["szab_trend_sma50"] == True      # noqa: E712
    assert ki.iloc[1]["szab_adx"] == False             # noqa: E712
    assert ki.iloc[1]["szab_rsi"] == False             # noqa: E712
    assert ki.iloc[1]["szab_volatilitas"] == False     # noqa: E712


def test_szavazat_hianyzo_adatnal_none():
    import attribution as at
    df = pd.DataFrame([{"dontes": "VÉTEL", "ar": 100.0, "sma50": None, "sma200": 90.0,
                        "adx": 25.0, "rsi": 55.0, "volumen": None, "vol_atlag": 1000.0,
                        "atr_pct": 0.5}])
    ki = at.szavazatok_ujraszamitasa(df)
    # a pandas a None-t NaN-né alakíthatja az oszlopban — mindkettő "nincs adat"
    assert pd.isna(ki.iloc[0]["szab_trend_sma50"]) or ki.iloc[0]["szab_trend_sma50"] is None
    assert pd.isna(ki.iloc[0]["szab_volumen"]) or ki.iloc[0]["szab_volumen"] is None


def test_attribucio_kulonbseg_szamitas():
    import attribution as at
    ts = pd.Timestamp("2026-07-20 15:00")
    dont = pd.DataFrame([
        {"idopont": ts, "symbol": "T", "dontes": "VÉTEL", "ar": 100.0, "sma50": 95.0,
         "sma200": 90.0, "adx": 25.0, "rsi": 55.0, "volumen": 2000.0,
         "vol_atlag": 1000.0, "atr_pct": 0.5, "pont": 5},
        {"idopont": ts + pd.Timedelta(hours=1), "symbol": "T", "dontes": "VÉTEL",
         "ar": 100.0, "sma50": 95.0, "sma200": 90.0, "adx": 10.0, "rsi": 55.0,
         "volumen": 2000.0, "vol_atlag": 1000.0, "atr_pct": 0.5, "pont": 4},
    ])
    dont = at.szavazatok_ujraszamitasa(dont)
    trades = pd.DataFrame([
        {"idopont": ts, "symbol": "T", "R": 2.0},
        {"idopont": ts + pd.Timedelta(hours=1), "symbol": "T", "R": -1.0},
    ])
    tabla, ossz = at.attribucio(trades, dont)
    adx_sor = tabla[tabla["szabály"].str.contains("ADX")].iloc[0]
    # ADX igaz -> R=2.0; ADX hamis -> R=-1.0; különbség = 3.0
    assert adx_sor["＋db"] == 1 and adx_sor["－db"] == 1
    assert adx_sor["különbség_R"] == pytest.approx(3.0)
    pb = at.pontszam_bontas(ossz)
    assert len(pb) == 2 and pb[pb["pont"] == 5].iloc[0]["atlag_R"] == pytest.approx(2.0)
