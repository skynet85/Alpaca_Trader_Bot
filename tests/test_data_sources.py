# tests/test_data_sources.py
"""A külső adatréteg tesztjei — kulcs és hálózat nélkül, mockolt HTTP-vel.

A LEGFONTOSABB elvárás: külső adat SOHA nem állíthatja meg a botot hibával.
Kulcs hiányában, hálózati hiba esetén is semleges eredményt kell adnia.
"""

import importlib
import sys
import types

import pytest


@pytest.fixture
def ds_kulcs_nelkul():
    sys.modules["config"].FRED_API_KEY = ""
    sys.modules["config"].FINNHUB_API_KEY = ""
    import data_sources
    return importlib.reload(data_sources)


@pytest.fixture
def ds_kulccsal():
    sys.modules["config"].FRED_API_KEY = "teszt"
    sys.modules["config"].FINNHUB_API_KEY = "teszt"
    import data_sources
    modul = importlib.reload(data_sources)
    modul._cache.clear()
    return modul


class FakeValasz:
    def __init__(self, payload, kod=200):
        self._p, self.status_code = payload, kod

    def json(self):
        return self._p


def _fake_get(vix="31.5", dgs10="3.90", dgs2="4.35"):
    def get(url, params=None, timeout=None):
        if "fred" in url:
            ertek = {"VIXCLS": vix, "DGS10": dgs10, "DGS2": dgs2}[params["series_id"]]
            # az első megfigyelés szándékosan érvénytelen (".") — át kell ugrani
            return FakeValasz({"observations": [{"value": "."}, {"value": ertek}]})
        if "calendar/earnings" in url:
            return FakeValasz({"earningsCalendar": [
                {"date": "2026-08-05"}, {"date": "hibás"}, {"date": "2026-05-06"}]})
        if "news-sentiment" in url:
            return FakeValasz({"sentiment": {"bullishPercent": 0.62, "bearishPercent": 0.38},
                               "buzz": {"buzz": 1.4, "articlesInLastWeek": 27},
                               "sectorAverageBullishPercent": 0.55})
        return FakeValasz({}, 404)
    return get


# ------------------------------------------------- kulcs nélküli működés
def test_kulcs_nelkul_semleges_rezsim(ds_kulcs_nelkul):
    """KULCS NÉLKÜL az őr TUDATOSAN kikapcsolt (konfigurációs döntés, nem adathiba),
    ezért itt továbbra is semleges 1,0 a helyes — különben a bot kulcs nélkül
    egyáltalán nem kereskedne. (Adathibára lásd: fail-closed tesztek.)"""
    r = ds_kulcs_nelkul.macro_rezsim()
    assert r["elerheto"] is False
    assert r["kockazat_szorzo"] == 1.0
    assert "ISMERETLEN" in r["rezsim"]


def test_kulcs_nelkul_ures_esemenyek_es_szentiment(ds_kulcs_nelkul):
    assert ds_kulcs_nelkul.earnings_datumok("QQQ") == []
    assert ds_kulcs_nelkul.hir_szentiment("QQQ") == {"elerheto": False}
    assert ds_kulcs_nelkul.szentiment_szoveg("QQQ") == ""


# ------------------------------------------------------------ makró rezsim
@pytest.mark.parametrize("vix,vart_rezsim,vart_szorzo", [
    ("12", "NYUGODT", 1.0), ("20", "NORMÁL", 1.0),
    ("30", "STRESSZES", 0.5), ("40", "PÁNIK", 0.0)])
def test_vix_savok(ds_kulccsal, vix, vart_rezsim, vart_szorzo):
    ds_kulccsal.requests.get = _fake_get(vix=vix)
    ds_kulccsal._cache.clear()
    r = ds_kulccsal.macro_rezsim()
    assert r["rezsim"] == vart_rezsim and r["kockazat_szorzo"] == vart_szorzo


def test_invertalt_hozamgorbe_figyelmeztet(ds_kulccsal):
    ds_kulccsal.requests.get = _fake_get(dgs10="3.90", dgs2="4.35")
    r = ds_kulccsal.macro_rezsim()
    assert r["hozamgorbe"] == pytest.approx(-0.45)
    assert "Invertált" in r["figyelmeztetes"]


def test_ervenytelen_ertek_atugrasa(ds_kulccsal):
    """A FRED '.' értéke hiányzó adatot jelent — a következő érvényeset kell venni."""
    ds_kulccsal.requests.get = _fake_get(vix="31.5")
    assert ds_kulccsal.macro_rezsim()["vix"] == 31.5


# ------------------------------------------------------ earnings + szentiment
def test_earnings_rendezve_es_hibas_sor_nelkul(ds_kulccsal):
    ds_kulccsal.requests.get = _fake_get()
    e = ds_kulccsal.earnings_datumok("AAPL")
    assert len(e) == 2 and e[0] < e[1]


def test_szentiment_szoveg_tartalma(ds_kulccsal):
    ds_kulccsal.requests.get = _fake_get()
    sz = ds_kulccsal.szentiment_szoveg("AAPL")
    assert "bullish: 62%" in sz and "cikkek/hét: 27" in sz


# --------------------------------------------------------- cache és hibatűrés
def test_cache_nem_hiv_ujra(ds_kulccsal):
    hivasok = {"n": 0}
    alap = _fake_get()

    def szamlalo(url, params=None, timeout=None):
        hivasok["n"] += 1
        return alap(url, params, timeout)

    ds_kulccsal.requests.get = szamlalo
    ds_kulccsal.macro_rezsim()
    elso = hivasok["n"]
    ds_kulccsal.macro_rezsim()
    assert hivasok["n"] == elso


def test_halozati_hiba_eseten_FAIL_CLOSED(ds_kulccsal):
    """MEGVÁLTOZOTT VISELKEDÉS (2026-08-22, külső átolvasás nyomán).

    KORÁBBAN: hálózati hiba esetén a kockázati szorzó 1,0 maradt (semleges).
    Ez visszafelé sült el: az adatkiesés és a piaci stressz együtt jár, tehát a
    fék pont a legrosszabb pillanatban nyílt ki.

    MOST: VAN kulcs + nincs adat -> FELEZETT kockázat (fail-closed).
    A rendszer továbbra sem dob kivételt és nem áll le — csak óvatosabb lesz.
    """
    def hibas(url, params=None, timeout=None):
        raise RuntimeError("hálózat le")

    ds_kulccsal._cache.clear()
    ds_kulccsal._utolso_jo.clear()
    ds_kulccsal.requests.get = hibas
    r = ds_kulccsal.macro_rezsim()
    assert r["elerheto"] is False
    assert r["kockazat_szorzo"] == 0.5, "adathiánynál felezni kell, nem 1,0-n futni"
    # az earnings-lista továbbra is üres, DE az állapot jelzi, hogy ez HIBA volt
    assert ds_kulccsal.earnings_datumok("AAPL") == []
    assert ds_kulccsal.earnings_allapottal("AAPL")[1] == "hiba"


def test_hibas_statuszkod_eseten_semleges(ds_kulccsal):
    ds_kulccsal._cache.clear()
    ds_kulccsal.requests.get = lambda url, params=None, timeout=None: FakeValasz({}, 500)
    assert ds_kulccsal.macro_rezsim()["elerheto"] is False
