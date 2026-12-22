# tests/test_fail_closed_orok.py
"""A KOCKÁZATI ŐRÖK HIBATŰRÉSI IRÁNYA (fail-closed).

Egy független külső átolvasás (2026-08-22) mutatott rá a hibára:

    „Azt írod, hogy ha egy külső forrás nem elérhető, a rendszer semleges értékkel
    fut tovább. A hír-szentimentnél ez helyes, mert az kontextus. A két KOCKÁZATI
    ŐRNÉL viszont ez visszafelé sül el."

Konkrétan:
  - EARNINGS: az `earnings_datumok` üres listát adott vissza akkor is, ha NINCS
    esemény, és akkor is, ha az adatot NEM SIKERÜLT lekérni. A blackout így némán
    kikapcsolt, és a bot vakon beléphetett egy gyorsjelentés elé. Egy earnings-gap
    átlövi a 2×ATR stopot: a tervezett 1% kockázatból 3-5% is lehet.
  - VIX: adathiány esetén a kockázati szorzó 1,0 (semleges) lett. Csakhogy az
    adatkiesés és a piaci stressz EGYÜTT JÁR — a fék pont a legrosszabb
    pillanatban nyílt volna ki.

AZ ELV: kontextusnál fail-open, ŐRNÉL fail-closed.

FONTOS KIVÉTEL: ha nincs API-kulcs beállítva, az őr TUDATOSAN kikapcsolt
(konfigurációs döntés, nem adathiba) — olyankor nem büntetünk, különben a bot
kulcs nélkül egyáltalán nem kereskedne.
"""

import pandas as pd
import pytest

import data_sources as ds


@pytest.fixture(autouse=True)
def tiszta():
    """Minden teszt tiszta cache-sel és eredeti kulcsokkal induljon."""
    fred, finn = ds.FRED_API_KEY, ds.FINNHUB_API_KEY
    get = ds._get_json
    ds._cache.clear(); ds._utolso_jo.clear()
    yield
    ds.FRED_API_KEY, ds.FINNHUB_API_KEY = fred, finn
    ds._get_json = get
    ds._cache.clear(); ds._utolso_jo.clear()


# ══════════════════════════════════════════════════════ VIX / makró-rezsim
def test_nincs_fred_kulcs_nem_buntet():
    """Kulcs nélkül az őr tudatosan kikapcsolt — ne fékezzünk feleslegesen."""
    ds.FRED_API_KEY = ""
    r = ds.macro_rezsim()
    assert r["kockazat_szorzo"] == 1.0


def test_adathiba_eseten_felezett_kockazat():
    """VAN kulcs, de nincs adat és nincs korábbi érték -> FELEZETT méret.
    A régi viselkedés 1,0 volt (semleges) — ez volt a hiba."""
    ds.FRED_API_KEY = "x"
    ds._get_json = lambda *a, **k: None
    r = ds.macro_rezsim()
    assert r["kockazat_szorzo"] == 0.5
    assert r["elerheto"] is False
    assert "fail-closed" in r["figyelmeztetes"]


def test_utolso_ismert_erteket_hasznalja_ha_van():
    """A tegnapi VIX sokkal jobb becslés, mint a 'semleges' feltételezés.
    Ha a tegnapi érték pánikot mutat, a fék MARADJON zárva."""
    ds.FRED_API_KEY = "x"
    ds._utolso_jo["VIXCLS"] = 40.0            # tegnapi pánik-szint
    ds._get_json = lambda *a, **k: None       # ma nem jön le adat
    r = ds.macro_rezsim()
    assert r["kockazat_szorzo"] == 0.0        # PÁNIK -> nincs új pozíció
    assert r["forras"] == "utolsó ismert"
    assert r["friss"] is False


def test_utolso_ismert_nyugodt_ertek_nem_fekez_feleslegesen():
    ds.FRED_API_KEY = "x"
    ds._utolso_jo["VIXCLS"] = 12.0
    ds._get_json = lambda *a, **k: None
    r = ds.macro_rezsim()
    assert r["kockazat_szorzo"] == 1.0
    assert r["friss"] is False


def test_a_kesleltetes_dokumentalva_van():
    """A FRED VIX napi ZÁRÓ adat — jellemzően az előző napi érték.
    Ezt tudatosan vállaljuk, de a válasz jelezze, hogy ne számoljunk vele aznapiként."""
    ds.FRED_API_KEY = ""
    assert "előző napi" in ds.macro_rezsim()["kesleltetes"]


# ══════════════════════════════════════════════════════ earnings
def test_nincs_finnhub_kulcs_nem_tilt():
    """Kulcs nélkül az őr tudatosan kikapcsolt."""
    ds.FINNHUB_API_KEY = ""
    datumok, allapot = ds.earnings_allapottal("AAPL")
    assert (datumok, allapot) == ([], "nincs_kulcs")
    assert ds.earnings_blackout_dontes("AAPL", pd.Timestamp.now(tz="UTC"))[0] is False


def test_adathiba_eseten_TILTUNK():
    """A JAVÍTÁS LÉNYEGE: ha van kulcs, de az adat nem jön le, NEM lépünk be —
    nem tudhatjuk, van-e ma gyorsjelentés."""
    ds.FINNHUB_API_KEY = "x"
    ds._get_json = lambda *a, **k: None
    datumok, allapot = ds.earnings_allapottal("AAPL")
    assert allapot == "hiba"
    tiltva, indok = ds.earnings_blackout_dontes("AAPL", pd.Timestamp.now(tz="UTC"))
    assert tiltva is True
    assert "nem elérhető" in indok


def test_varatlan_valaszformatum_is_hibanak_szamit():
    ds.FINNHUB_API_KEY = "x"
    ds._get_json = lambda *a, **k: {"valami_mas": 1}
    assert ds.earnings_allapottal("AAPL")[1] == "hiba"


def test_sikeres_ures_valasz_NEM_tilt():
    """A valódi 'nincs esemény' esetet meg kell különböztetni az adathibától."""
    ds.FINNHUB_API_KEY = "x"
    ds._get_json = lambda *a, **k: {"earningsCalendar": []}
    datumok, allapot = ds.earnings_allapottal("AAPL")
    assert (datumok, allapot) == ([], "ok")
    assert ds.earnings_blackout_dontes("AAPL", pd.Timestamp.now(tz="UTC"))[0] is False


def test_valodi_earnings_kozelseg_tilt():
    """A megszokott blackout továbbra is működik."""
    ds.FINNHUB_API_KEY = "x"
    holnap = (pd.Timestamp.now() + pd.Timedelta(hours=6)).strftime("%Y-%m-%d")
    ds._get_json = lambda *a, **k: {"earningsCalendar": [{"date": holnap}]}
    tiltva, indok = ds.earnings_blackout_dontes(
        "AAPL", pd.Timestamp.now(tz="UTC"), ora_elotte=48)
    assert tiltva is True
    assert "blackout" in indok


def test_tavoli_earnings_nem_tilt():
    ds.FINNHUB_API_KEY = "x"
    kesobb = (pd.Timestamp.now() + pd.Timedelta(days=20)).strftime("%Y-%m-%d")
    ds._get_json = lambda *a, **k: {"earningsCalendar": [{"date": kesobb}]}
    assert ds.earnings_blackout_dontes("AAPL", pd.Timestamp.now(tz="UTC"))[0] is False
