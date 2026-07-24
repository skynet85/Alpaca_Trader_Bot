# tests/test_trade_stream.py
"""A valós idejű trade_updates stream tesztjei.

MIÉRT FONTOS: a stream a kitöltés PILLANATÁBAN értesít. Ez oldja meg a
gyökerénél azt a versenyhelyzetet, ami miatt egy frissen nyitott pozíció
állapota elveszhetett (nincs stop-kijelzés, nem működik a trailing).

A stream SOHA nem állhat meg hibára — a bot a régi (polling) úton működik tovább.
"""

import types

import pytest

import position_state as pstate
import trade_stream as ts


class FakeOrder:
    def __init__(self, symbol="QQQ", side="sell", order_type="stop", id="o1"):
        self.symbol, self.side, self.order_type, self.id = symbol, side, order_type, id


class FakeUpdate:
    def __init__(self, event, symbol="QQQ", position_qty=None, price=None,
                 qty=None, order_type="market", side="buy"):
        self.event = event
        self.order = FakeOrder(symbol, side, order_type)
        self.position_qty = position_qty
        self.price = price
        self.qty = qty


@pytest.fixture(autouse=True)
def tiszta(tmp_path, monkeypatch):
    """Izolált napló és állapot minden teszthez."""
    monkeypatch.setattr(pstate, "ALLAPOT_FAJL", str(tmp_path / "allapot.json"))
    import trade_logger
    monkeypatch.setattr(trade_logger, "LOG_DIR", str(tmp_path))
    # értesítés kikapcsolva
    monkeypatch.setattr(ts.notif, "zaras", lambda *a, **k: False)
    monkeypatch.setattr(ts.notif, "hiba", lambda *a, **k: False)
    with ts._lock:
        ts._utolso_esemenyek.clear()
        ts._allapot.update({"fut": False, "csatlakozva": False,
                            "utolso_hiba": "", "esemenyek": 0})
    yield


# ------------------------------------------------------- esemény-rögzítés
def test_esemeny_rogzul():
    ts._feldolgoz(FakeUpdate("new", "QQQ"))
    ese = ts.utolso_esemenyek()
    assert len(ese) == 1 and ese[0]["symbol"] == "QQQ" and ese[0]["esemeny"] == "new"
    assert ts.allapot()["esemenyek"] == 1


def test_esemenyek_forditott_sorrendben():
    ts._feldolgoz(FakeUpdate("new", "A"))
    ts._feldolgoz(FakeUpdate("new", "B"))
    assert [e["symbol"] for e in ts.utolso_esemenyek()] == ["B", "A"]


def test_memoria_korlat():
    for i in range(250):
        ts._feldolgoz(FakeUpdate("new", f"S{i}"))
    with ts._lock:
        assert len(ts._utolso_esemenyek) <= 200


# ------------------------------------------------- állapot-karbantartás
def test_pozicio_zarasa_torli_az_allapotot():
    """position_qty=0 -> a pozíció lezárult (stop/cél teljesült)."""
    pstate.belepes_mentese("QQQ", "long", 500.0, 3.0, 494.0)
    ts._feldolgoz(FakeUpdate("fill", "QQQ", position_qty=0, price=494.0))
    assert pstate.betolt("QQQ") is None


def test_belepes_pontositja_a_fill_arat():
    """A tényleges fill-ár felülírja a jel-gyertya árát."""
    pstate.belepes_mentese("QQQ", "long", 500.0, 3.0, 494.0)
    ts._feldolgoz(FakeUpdate("fill", "QQQ", position_qty=10, price=500.42))
    a = pstate.betolt("QQQ")
    assert a["entry_price"] == pytest.approx(500.42)
    assert a["extremum"] == pytest.approx(500.42)
    assert a["stop"] == 494.0          # a stop megmarad


def test_belepes_megorzi_az_atr_t():
    pstate.belepes_mentese("QQQ", "long", 500.0, 3.25, 494.0)
    ts._feldolgoz(FakeUpdate("fill", "QQQ", position_qty=10, price=501.0))
    assert pstate.betolt("QQQ")["entry_atr"] == pytest.approx(3.25)


def test_allapot_nelkuli_fill_nem_dob_hibat():
    ts._feldolgoz(FakeUpdate("fill", "ISMERETLEN", position_qty=5, price=100.0))
    assert ts.allapot()["esemenyek"] == 1


def test_elutasitas_kezelese():
    ts._feldolgoz(FakeUpdate("rejected", "QQQ"))
    assert ts.utolso_esemenyek()[0]["esemeny"] == "rejected"


@pytest.mark.parametrize("esemeny", ["canceled", "expired", "partial_fill", "accepted"])
def test_egyeb_esemenyek_nem_dobnak(esemeny):
    ts._feldolgoz(FakeUpdate(esemeny, "QQQ"))
    assert ts.allapot()["esemenyek"] == 1


def test_hibas_esemeny_nem_all_meg():
    """Hiányos adat esetén se szálljon el a feldolgozás."""
    class Csonka:
        event = "fill"
        order = None
    ts._feldolgoz(Csonka())
    assert ts.allapot()["esemenyek"] == 1


# ------------------------------------------------------------- indítás
def test_indit_idempotens(monkeypatch):
    """Kétszeri indítás nem indít két szálat (Streamlit újrafuttatás!)."""
    monkeypatch.setattr(ts, "_futtat", lambda paper=True: None)
    assert ts.indit() is True
    assert ts.indit() is False
    ts.leallit()
    assert ts.allapot()["fut"] is False


def test_allapot_masolatot_ad():
    a = ts.allapot()
    a["fut"] = "hamis"
    assert ts.allapot()["fut"] is not "hamis"
