# tests/test_blackout_alaptermek.py
"""GYORSJELENTÉS-TILTÁS ÖRÖKLÉSE AZ ALAPTERMÉKTŐL.

Valós eset (2026-12-17): a MU-ra esemény-blackout volt érvényben (aznap jelentett),
a bot mégis nyitott egy MUU long pozíciót (Direxion 2× MU ETF) — −$309.
A MUU-nak nincs saját gyorsjelentése, de a MU-é kétszeres mozgással lövi át a stopot.
"""

import pandas as pd
import pytest

import data_sources as ds
from assets import ALAPTERMEK, INDEX_ALAPTERMEKEK, INVERZ


def _naptar(jelentok):
    """_get_json helyettesítő: csak a `jelentok` termékeknek van ma jelentése."""
    ma = pd.Timestamp.now().strftime("%Y-%m-%d")

    def get_json(url, params=None, **k):
        sym = (params or {}).get("symbol", "")
        if sym in jelentok:
            return {"earningsCalendar": [{"date": ma}]}
        return {"earningsCalendar": []}
    return get_json


@pytest.fixture(autouse=True)
def _kulcs(monkeypatch):
    monkeypatch.setattr(ds, "FINNHUB_API_KEY", "x")
    ds._cache.clear()
    yield
    ds._cache.clear()


def test_muu_orokli_a_mu_tiltasat(monkeypatch):
    monkeypatch.setattr(ds, "_get_json", _naptar({"MU"}))
    tiltva, indok = ds.earnings_blackout_dontes("MUU", pd.Timestamp.now(tz="UTC"), 48)
    assert tiltva is True
    assert "alaptermék: MU" in indok


def test_mu_maga_is_tiltott(monkeypatch):
    monkeypatch.setattr(ds, "_get_json", _naptar({"MU"}))
    assert ds.earnings_blackout_dontes("MU", pd.Timestamp.now(tz="UTC"), 48)[0] is True


def test_muu_szabad_ha_a_mu_nem_jelent(monkeypatch):
    monkeypatch.setattr(ds, "_get_json", _naptar({"NVDA"}))
    assert ds.earnings_blackout_dontes("MUU", pd.Timestamp.now(tz="UTC"), 48)[0] is False


@pytest.mark.parametrize("etf,alap", [("NVDL", "NVDA"), ("NVD", "NVDA"), ("TSLL", "TSLA"),
                                      ("MSTZ", "MSTR"), ("AMDL", "AMD"), ("GOOG", "GOOGL")])
def test_egyedi_reszvenyes_etf_ek_is_oroklik(monkeypatch, etf, alap):
    monkeypatch.setattr(ds, "_get_json", _naptar({alap}))
    tiltva, indok = ds.earnings_blackout_dontes(etf, pd.Timestamp.now(tz="UTC"), 48)
    assert tiltva is True and alap in indok


def test_index_etf_nem_kerdez_ra_az_indexre(monkeypatch):
    """A TQQQ alapterméke a QQQ (index) — annak nincs gyorsjelentése, nem kérdezzük le."""
    hivott = []

    def get_json(url, params=None, **k):
        hivott.append((params or {}).get("symbol"))
        return {"earningsCalendar": []}
    monkeypatch.setattr(ds, "_get_json", get_json)
    assert ds.earnings_blackout_dontes("TQQQ", pd.Timestamp.now(tz="UTC"), 48)[0] is False
    assert "QQQ" not in hivott


def test_alaptermek_adathiba_eseten_fail_closed(monkeypatch):
    """Ha a MUU saját lekérése jó, de a MU-é hibázik: tiltunk (fail-closed)."""
    def get_json(url, params=None, **k):
        return None if (params or {}).get("symbol") == "MU" else {"earningsCalendar": []}
    monkeypatch.setattr(ds, "_get_json", get_json)
    tiltva, indok = ds.earnings_blackout_dontes("MUU", pd.Timestamp.now(tz="UTC"), 48)
    assert tiltva is True and "MU" in indok


def test_kulcs_nelkul_semmit_nem_tilt(monkeypatch):
    monkeypatch.setattr(ds, "FINNHUB_API_KEY", "")
    assert ds.earnings_blackout_dontes("MUU", pd.Timestamp.now(tz="UTC"), 48)[0] is False


def test_terkep_konzisztens():
    assert ALAPTERMEK["MUU"] == "MU"
    assert INVERZ <= set(ALAPTERMEK)  # minden inverz termék alapterméke ismert
    assert all(a not in ALAPTERMEK for a in INDEX_ALAPTERMEKEK)
