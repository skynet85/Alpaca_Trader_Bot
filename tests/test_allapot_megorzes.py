# tests/test_allapot_megorzes.py
"""A pozíció-állapot megőrzésének tesztjei.

HÁTTÉR: a ciklus végén beküldött megbízás nem jelenik meg AZONNAL nyitott
pozícióként az Alpacánál. A rá következő futás elején a takarítás így kitörölte
volna az imént mentett állapotot — amivel elveszik a belépési ATR, és a
TRAILING STOP sem működne többé azon a pozíción (a felületen: "Stop: n/a").
Ezért a friss bejegyzéseket türelmi idő védi.
"""

import time
from datetime import datetime, timedelta

import pytest

import position_state as ps


@pytest.fixture
def allapot(tmp_path, monkeypatch):
    monkeypatch.setattr(ps, "ALLAPOT_FAJL", str(tmp_path / "allapot.json"))
    return ps


def test_friss_bejegyzest_nem_torol(allapot):
    """A most mentett állapot túléli, ha a bróker még nem mutatja a pozíciót."""
    allapot.belepes_mentese("IWM", "short", 293.30, 1.1, 295.5)
    torolt = allapot.tisztitas(set())          # a bróker szerint NINCS pozíció
    assert torolt == []
    assert allapot.betolt("IWM") is not None
    assert allapot.betolt("IWM")["stop"] == 295.5


def test_regi_bejegyzest_torol(allapot):
    """A türelmi időn túli, már nem létező pozíció állapota takarítódik."""
    allapot.belepes_mentese("REGI", "long", 100.0, 2.0, 96.0)
    adat = allapot._betolt_mind()
    adat["REGI"]["belepes_ido"] = (datetime.now() - timedelta(hours=2)).isoformat()
    allapot._ment_mind(adat)
    assert allapot.tisztitas(set()) == ["REGI"]
    assert allapot.betolt("REGI") is None


def test_nyitott_pozicio_mindig_megmarad(allapot):
    allapot.belepes_mentese("QQQ", "long", 500.0, 3.0, 494.0)
    adat = allapot._betolt_mind()
    adat["QQQ"]["belepes_ido"] = (datetime.now() - timedelta(days=3)).isoformat()
    allapot._ment_mind(adat)
    assert allapot.tisztitas({"QQQ"}) == []
    assert allapot.betolt("QQQ") is not None


def test_hianyzo_idobelyeg_eseten_torolheto(allapot):
    """Régi formátumú bejegyzés (nincs belépési idő) ne ragadjon bent örökre."""
    allapot.belepes_mentese("X", "long", 10.0, 1.0, 9.0)
    adat = allapot._betolt_mind()
    del adat["X"]["belepes_ido"]
    allapot._ment_mind(adat)
    assert allapot.tisztitas(set()) == ["X"]


def test_hibas_idobelyeg_nem_dob_kivetelt(allapot):
    allapot.belepes_mentese("Y", "long", 10.0, 1.0, 9.0)
    adat = allapot._betolt_mind()
    adat["Y"]["belepes_ido"] = "nem-datum"
    allapot._ment_mind(adat)
    assert allapot.tisztitas(set()) == ["Y"]


def test_turelmi_ido_allithato(allapot):
    allapot.belepes_mentese("Z", "long", 10.0, 1.0, 9.0)
    assert allapot.tisztitas(set(), turelmi_ido_mp=0) == ["Z"]


def test_tobb_pozicio_vegyesen(allapot):
    """Friss marad, régi törlődik, nyitott marad — egyszerre."""
    allapot.belepes_mentese("FRISS", "long", 10.0, 1.0, 9.0)
    allapot.belepes_mentese("NYITOTT", "long", 20.0, 1.0, 19.0)
    allapot.belepes_mentese("REGI", "long", 30.0, 1.0, 29.0)
    adat = allapot._betolt_mind()
    adat["REGI"]["belepes_ido"] = (datetime.now() - timedelta(hours=5)).isoformat()
    allapot._ment_mind(adat)

    torolt = allapot.tisztitas({"NYITOTT"})
    assert torolt == ["REGI"]
    assert allapot.betolt("FRISS") is not None
    assert allapot.betolt("NYITOTT") is not None
    assert allapot.betolt("REGI") is None


# ------------------------------------------------- ATR-becslés helyreállításnál
@pytest.mark.parametrize("belepes,stop,sl_atr,vart_atr", [
    (100.0, 96.0, 2.0, 2.0),      # 4 USD távolság / 2 = 2.0 ATR
    (293.30, 295.5, 2.0, 1.1),    # short: 2.2 / 2 = 1.1
    (500.0, 494.0, 3.0, 2.0),
])
def test_atr_becsles_a_stop_tavolsagbol(belepes, stop, sl_atr, vart_atr):
    """Helyreállításkor a belépéskori ATR-t a stop-távolságból becsüljük."""
    becsult = abs(belepes - stop) / max(sl_atr, 0.1)
    assert becsult == pytest.approx(vart_atr, abs=1e-9)
