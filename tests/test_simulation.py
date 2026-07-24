# tests/test_simulation.py
"""A szimulációs motor tesztjei.

A LEGFONTOSABB: NINCS LOOKAHEAD. A szimuláció csak azt láthatja, ami az adott
virtuális időpontig ismert volt — különben a visszajátszás önámítás.
"""

import numpy as np
import pandas as pd
import pytest

import simulation as sim
from strategy import NY_TZ, add_indicators


@pytest.fixture
def adat():
    rng = np.random.default_rng(3)
    n = 900
    close = np.linspace(100, 130, n) + np.cumsum(rng.standard_normal(n)) * 0.6
    df = pd.DataFrame({
        "timestamp": pd.date_range("2026-05-01 13:30", periods=n, freq="h", tz="UTC"),
        "open": close, "high": close + np.abs(rng.standard_normal(n)) * 0.5,
        "low": close - np.abs(rng.standard_normal(n)) * 0.5, "close": close,
        "volume": rng.integers(1000, 5000, n).astype(float)})
    return add_indicators(df)


# --------------------------------------------------------------- LOOKAHEAD
def test_csak_a_multat_latja(adat):
    ts = adat["timestamp"].iloc[500]
    resz = sim.gyertyak_eddig(adat, ts, csak_lezart=False)
    assert resz["timestamp"].max() <= ts
    assert len(resz) < len(adat)


def test_formalodo_gyertyat_elhagyja(adat):
    """Fél órával a gyertya kezdete után az még nem zárult le."""
    ts = adat["timestamp"].iloc[500] + pd.Timedelta(minutes=30)
    resz = sim.gyertyak_eddig(adat, ts, csak_lezart=True, gyertya_perc=60)
    assert resz["timestamp"].iloc[-1] <= ts - pd.Timedelta(minutes=30)


@pytest.mark.parametrize("oszlop", ["sma50", "sma200", "rsi", "macd", "atr", "adx"])
def test_eloszamolt_indikator_azonos_a_szeletelttel(adat, oszlop):
    """Az indikátorok kauzálisak: az előszámítás NEM okoz lookahead-et."""
    ts = adat["timestamp"].iloc[600]
    nyers = adat[adat["timestamp"] <= ts][["timestamp", "open", "high", "low", "close", "volume"]]
    ujraszamolt = add_indicators(nyers.copy())
    a = float(ujraszamolt[oszlop].iloc[-1])
    b = float(adat[adat["timestamp"] == ts][oszlop].iloc[0])
    assert a == pytest.approx(b, abs=1e-6)


def test_ures_es_korai_idopont(adat):
    korai = adat["timestamp"].iloc[0] - pd.Timedelta(days=5)
    assert sim.gyertyak_eddig(adat, korai) is None


# ------------------------------------------------------------------ BRÓKER
def _broker(**kw):
    return sim.SimBroker(kezdo_toke=100_000, slippage_bps=kw.pop("slippage_bps", 5), **kw)


T0 = pd.Timestamp("2026-06-01 14:00", tz="UTC")


def test_belepes_slippage_rontja_az_arat():
    b = _broker()
    b.submit_bracket_order("A", "VÉTEL", 100, 96.0, 108.0, ar=100.0, atr=2.0, ido=T0)
    assert b.poziciok["A"].avg_entry_price > 100.0
    b.submit_bracket_order("B", "ELADÁS", 100, 104.0, 92.0, ar=100.0, atr=2.0, ido=T0)
    assert b.poziciok["B"].avg_entry_price < 100.0


def test_duplikalt_pozicio_tiltva():
    b = _broker()
    assert b.submit_bracket_order("A", "VÉTEL", 10, 96, 108, ar=100, ido=T0)
    assert not b.submit_bracket_order("A", "VÉTEL", 10, 96, 108, ar=100, ido=T0)


def test_stop_kiutes():
    b = _broker()
    b.submit_bracket_order("A", "VÉTEL", 100, 96.0, 108.0, ar=100.0, atr=2.0, ido=T0)
    assert b.gyertya_feldolgozas("A", {"low": 95, "high": 101, "close": 97}, T0) == "STOP"
    assert "A" not in b.poziciok and b.trade_naplo[-1]["pnl"] < 0


def test_cel_talalat():
    b = _broker()
    b.submit_bracket_order("A", "VÉTEL", 100, 96.0, 108.0, ar=100.0, atr=2.0, ido=T0)
    assert b.gyertya_feldolgozas("A", {"low": 99, "high": 109, "close": 108.5}, T0) == "CÉL"
    assert b.trade_naplo[-1]["pnl"] > 0


def test_egy_gyertyan_belul_stop_nyer():
    """Konzervatív feltevés: a sorrend ismeretlen, a rosszabbat vesszük."""
    b = _broker()
    b.submit_bracket_order("A", "VÉTEL", 100, 96.0, 108.0, ar=100.0, atr=2.0, ido=T0)
    assert b.gyertya_feldolgozas("A", {"low": 95, "high": 109, "close": 100}, T0) == "STOP"


def test_short_cel_nyereseges():
    b = _broker()
    b.submit_bracket_order("S", "ELADÁS", 50, 104.0, 92.0, ar=100.0, atr=2.0, ido=T0)
    assert b.poziciok["S"].qty == -50
    assert b.gyertya_feldolgozas("S", {"low": 91, "high": 101, "close": 92}, T0) == "CÉL"
    assert b.trade_naplo[-1]["pnl"] > 0


def test_trailing_stop_felhuz_es_nem_enged_vissza():
    b = _broker(slippage_bps=0)
    b.submit_bracket_order("T", "VÉTEL", 10, 96.0, 120.0, ar=100.0, atr=2.0, ido=T0)
    regi = b.poziciok["T"].stop
    b.gyertya_feldolgozas("T", {"low": 104, "high": 110, "close": 109}, T0,
                          trail_atr=3.0, breakeven=True, sl_atr=2.0)
    uj = b.poziciok["T"].stop
    assert uj > regi
    # olyan gyertya, ami NEM üti ki a stopot
    b.gyertya_feldolgozas("T", {"low": 105, "high": 108, "close": 106}, T0,
                          trail_atr=3.0, breakeven=True, sl_atr=2.0)
    assert b.poziciok["T"].stop == uj


def test_felhuzott_stop_ki_is_ut():
    """Ha az ár visszaesik a felhúzott stopig, a pozíció záródik."""
    b = _broker(slippage_bps=0)
    b.submit_bracket_order("T", "VÉTEL", 10, 96.0, 120.0, ar=100.0, atr=2.0, ido=T0)
    b.gyertya_feldolgozas("T", {"low": 104, "high": 110, "close": 109}, T0, trail_atr=3.0)
    stop = b.poziciok["T"].stop
    assert b.gyertya_feldolgozas("T", {"low": stop - 1, "high": 108, "close": 104}, T0,
                                 trail_atr=3.0) == "STOP"
    assert "T" not in b.poziciok


def test_kezi_zaras():
    b = _broker()
    b.submit_bracket_order("A", "VÉTEL", 10, 96, 108, ar=100, ido=T0)
    assert b.close_position("A", ar=105, ok="kézi", ido=T0)
    assert "A" not in b.poziciok
    assert not b.close_position("NINCS")


# ------------------------------------------------------- napi PnL, equity
def test_napvaltaskor_nullazodik_a_napi_pnl():
    b = _broker()
    b.napvaltas_ellenorzes(pd.Timestamp("2026-06-01 14:00", tz="UTC"), NY_TZ)
    b.keszpenz -= 500
    assert b.napi_pnl() == pytest.approx(-500)
    assert b.napvaltas_ellenorzes(pd.Timestamp("2026-06-02 14:00", tz="UTC"), NY_TZ)
    assert b.napi_pnl() == pytest.approx(0)


def test_ugyanazon_a_napon_nincs_nullazas():
    b = _broker()
    b.napvaltas_ellenorzes(pd.Timestamp("2026-06-01 14:00", tz="UTC"), NY_TZ)
    b.keszpenz -= 300
    assert not b.napvaltas_ellenorzes(pd.Timestamp("2026-06-01 18:00", tz="UTC"), NY_TZ)
    assert b.napi_pnl() == pytest.approx(-300)


def test_equity_naplo(adat):
    b = _broker()
    b.equity_rogzites(T0)
    assert len(b.equity_naplo) == 1 and b.equity_naplo[0]["equity"] == 100_000


def test_lepesek_idorendben(adat):
    idok = sim.idopontok({"X": adat}, adat["timestamp"].iloc[100], adat["timestamp"].iloc[200])
    assert idok == sorted(idok) and len(idok) == 101
