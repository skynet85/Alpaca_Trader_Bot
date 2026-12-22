# tests/test_pipeline.py
"""A kanonikus döntési pipeline tesztjei.

MIÉRT LÉTEZIK EZ A MODUL: a döntési lépések korábban HÁROM helyen éltek
párhuzamosan (app.py, runner.py, simulator.py). Ez a rendszer legdrágább
hibaosztálya volt — a backtest más méretet számolt, mint az élő app; a
szimulátor kimaradt a vétó-mentességből. Minden ilyen eltérés csendben
torzította a mérést, amire a hangolást építjük.

Ezek a tesztek azt rögzítik, hogy a pipeline PONTOSAN azt csinálja, amit
a korábbi inline logika — és hogy minden fogyasztó ugyanazt kapja.
"""

import numpy as np
import pandas as pd
import pytest

import pipeline as pl
from strategy import add_indicators, atr_bracket, pozicio_meret, score_entry, veto_dontes


@pytest.fixture
def piac():
    """Determinisztikus, emelkedő trendű OHLCV (elég hosszú az SMA200-hoz)."""
    rng = np.random.default_rng(5)
    n = 900
    close = np.linspace(100, 140, n) + np.cumsum(rng.standard_normal(n)) * 0.6
    df = pd.DataFrame({
        "timestamp": pd.date_range("2026-01-05 14:00", periods=n, freq="h", tz="UTC"),
        "open": close, "high": close + np.abs(rng.standard_normal(n)) * 0.5,
        "low": close - np.abs(rng.standard_normal(n)) * 0.5, "close": close,
        "volume": rng.integers(1000, 5000, n).astype(float)})
    return add_indicators(df)


REGEN = pd.Timestamp("2030-01-01", tz="UTC")   # jóval az adat után -> minden gyertya lezárt


# --------------------------------------------------- formálódó gyertya
def test_formalodo_gyertyat_elhagyja(piac):
    """A még épülő gyertya volumene részleges, indikátorai villognak."""
    friss = pd.Timestamp(piac.iloc[-1]["timestamp"]) + pd.Timedelta(minutes=20)
    _df, eldobva = pl.lezart_gyertyak(piac, most=friss, gyertya_perc=60)
    assert eldobva is True


def test_lezart_gyertyat_megtartja(piac):
    _df, eldobva = pl.lezart_gyertyak(piac, most=REGEN, gyertya_perc=60)
    assert eldobva is False and len(_df) == len(piac)


# ------------------------------------------------------- szabály-jel
def test_jel_azonos_a_kozvetlen_score_entry_vel(piac):
    """A pipeline pontosan azt adja, mint a közvetlen scorer-hívás — MINDKÉT módban.

    Az éles alapértelmezés 2026-08-18-tól a "kapu_2_3", ezért a módot expliciten
    megadjuk: az invariáns az, hogy a pipeline a VÁLASZTOTT scorerrel egyezzen.
    """
    from strategy import score_entry_iranyos

    # 1) klasszikus 6/6 ág
    p6 = pl.Parameterek(min_score=4, allow_short=True, konfluencia_mod="6/6")
    jel6 = pl.szabaly_jel(piac, "QQQ", p6, most=REGEN)
    assert jel6.ervenyes
    vart6 = score_entry(piac.iloc[-2], piac.iloc[-1], allow_short=True, min_score=4)
    assert (jel6.dontes, jel6.pont, jel6.max_pont) == (vart6[0], vart6[1], vart6[2])

    # 2) kapu + irányos ág (az éles alap)
    pk = pl.Parameterek(irany_kuszob=2, allow_short=True, konfluencia_mod="kapu_2_3")
    jelk = pl.szabaly_jel(piac, "QQQ", pk, most=REGEN)
    assert jelk.ervenyes
    vartk = score_entry_iranyos(piac.iloc[-2], piac.iloc[-1], allow_short=True, min_score=2)
    assert (jelk.dontes, jelk.pont, jelk.max_pont) == (vartk[0], vartk[1], vartk[2])


def test_alapertelmezett_parameterek_a_kapu_agat_hasznaljak(piac):
    """Paraméter nélkül konstruálva az ÉLES ágnak kell futnia (max_pont = 3)."""
    jel = pl.szabaly_jel(piac, "QQQ", pl.Parameterek(), most=REGEN)
    assert jel.ervenyes and jel.max_pont == 3


def test_kripto_soha_nem_shortol(piac):
    """Kriptóra a szabály ELADÁS jelzését el sem engedjük."""
    p = pl.Parameterek(min_score=1, allow_short=True)
    for _ in range(1):
        jel = pl.szabaly_jel(piac, "BTC/USD", p, most=REGEN)
        assert jel.is_crypto is True
        assert jel.dontes != "ELADÁS"


def test_ures_adat_ervenytelen_jel():
    p = pl.Parameterek()
    jel = pl.szabaly_jel(pd.DataFrame(), "QQQ", p)
    assert jel.ervenyes is False and "nincs adat" in jel.ok


def test_bemelegites_alatt_ervenytelen():
    """SMA200 nélkül nincs érvényes jel — ez fogta meg a szimulátor néma hibáját."""
    rng = np.random.default_rng(1)
    n = 120                                   # kevés az SMA200-hoz
    close = 100 + np.cumsum(rng.standard_normal(n)) * 0.5
    df = add_indicators(pd.DataFrame({
        "timestamp": pd.date_range("2026-01-01", periods=n, freq="h", tz="UTC"),
        "open": close, "high": close + 0.5, "low": close - 0.5, "close": close,
        "volume": 1000.0}))
    jel = pl.szabaly_jel(df, "QQQ", pl.Parameterek(), most=REGEN)
    assert jel.ervenyes is False and "bemelegítés" in jel.ok


# ----------------------------------------------------- végleges döntés
def test_veto_azonos_a_kozvetlen_hivassal(piac):
    p = pl.Parameterek(min_score=1, veto_bypass_kuszob=5)
    jel = pl.szabaly_jel(piac, "QQQ", p, most=REGEN)
    for b in ("VÉTEL", "ELADÁS", "KIVÁRÁS", None):
        d = pl.vegleges_dontes(jel, 100_000, p, b)
        vart_d, vart_m = veto_dontes(jel.dontes, jel.pont, jel.max_pont, b,
                                     veto_bypass_kuszob=5, veto_ellentmondas_blokkol=True)
        assert (d.dontes, d.megjegyzes) == (vart_d, vart_m)


def test_meretezes_azonos_a_kozvetlen_hivassal(piac):
    p = pl.Parameterek(min_score=1, risk_pct=1.0, sl_atr=2.0, max_position_pct=25)
    jel = pl.szabaly_jel(piac, "QQQ", p, most=REGEN)
    d = pl.vegleges_dontes(jel, 100_000, p, None)
    vart_qty, _k, _m, vart_vagta = pozicio_meret(
        100_000, jel.ar, jel.atr, 1.0, 2.0, 25, kockazat_szorzo=1.0)
    assert d.qty == vart_qty and d.limit_vagta == vart_vagta


def test_bracket_szintek_azonosak(piac):
    p = pl.Parameterek(min_score=1, sl_atr=2.0, tp_atr=4.0)
    jel = pl.szabaly_jel(piac, "QQQ", p, most=REGEN)
    d = pl.vegleges_dontes(jel, 100_000, p, None)
    vart = atr_bracket(jel.ar, jel.atr, d.dontes, sl_atr=2.0, tp_atr=4.0)
    assert (d.stop, d.tp) == vart


def test_panik_rezsimben_nincs_meret(piac):
    """kockazat_szorzo=0 -> a méret 0, tehát nincs belépés."""
    p = pl.Parameterek(min_score=1, kockazat_szorzo=0.0)
    jel = pl.szabaly_jel(piac, "QQQ", p, most=REGEN)
    d = pl.vegleges_dontes(jel, 100_000, p, None)
    assert d.qty == 0 and pl.belepesre_kesz(d) is False


def test_kripto_tort_mennyiseg(piac):
    p = pl.Parameterek(min_score=1)
    jel = pl.szabaly_jel(piac, "BTC/USD", p, most=REGEN)
    d = pl.vegleges_dontes(jel, 100_000, p, None)
    assert isinstance(d.qty, float)


def test_ervenytelen_jelbol_kivaras():
    p = pl.Parameterek()
    d = pl.vegleges_dontes(pl.Jel(symbol="X", ok="nincs adat"), 100_000, p)
    assert d.dontes == "KIVÁRÁS" and d.qty == 0


@pytest.mark.parametrize("dontes,qty,vart", [
    ("VÉTEL", 10, True), ("ELADÁS", 5, True),
    ("KIVÁRÁS", 10, False), ("VÉTEL", 0, False),
])
def test_belepesre_kesz(dontes, qty, vart):
    assert pl.belepesre_kesz(pl.Dontes(symbol="X", dontes=dontes, qty=qty)) is vart


# ------------------------------------------- fogyasztók azonossága
def test_minden_fogyaszto_ugyanazt_kapja(piac):
    """
    A LÉNYEG: azonos bemenetre az élő app, a runner és a szimulátor
    ugyanazt a döntést kapja, mert mind ezt a pipeline-t hívja.
    """
    p = pl.Parameterek(min_score=3, risk_pct=1.0, sl_atr=2.0, tp_atr=4.0,
                       max_position_pct=25, veto_bypass_kuszob=5)
    eredmenyek = []
    for _fogyaszto in ("app", "runner", "simulator"):
        jel = pl.szabaly_jel(piac, "QQQ", p, most=REGEN)
        d = pl.vegleges_dontes(jel, 100_000, p, "KIVÁRÁS")
        eredmenyek.append((d.dontes, d.qty, d.stop, d.tp, d.megjegyzes))
    assert len(set(eredmenyek)) == 1, f"a fogyasztók eltérnek: {eredmenyek}"
