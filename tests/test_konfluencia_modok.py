# tests/test_konfluencia_modok.py
"""A KONFLUENCIA-MÓDOK (6/6, kapu+irányos, auto) tesztjei.

HÁTTÉR: egy szakmai kritika szerint a 6/6-ban a MACD és az SMA részben ugyanabból
jön, az ADX/ATR pedig IRÁNYTALAN — azokat inkább szűrni/méretezni kéne, nem
szavaztatni. Ezért készült egy alternatív modell (iránytalan jelek = KEMÉNY KAPU,
csak az irányos jelek szavaznak), és egy rezsim-váltó (auto).

A LEGFONTOSABB INVARIÁNS: az alapértelmezés NEM változhat — az éles bot 6/6-tal fut.
"""

import pandas as pd
import pytest

import pipeline as pl
from strategy import (MAX_SCORE, MAX_SCORE_IRANYOS, score_entry, score_entry_auto,
                      score_entry_iranyos, veto_dontes)


def _sor(price=100, sma50=99, sma200=99, rsi=50, adx=25, volume=1e6, vol_sma20=9e5,
         atr_pct=0.5, atr=1.0, macd=1.0, signal=0.0):
    return pd.Series(dict(close=price, sma50=sma50, sma200=sma200, rsi=rsi, adx=adx,
                          volume=volume, vol_sma20=vol_sma20, atr_pct=atr_pct,
                          atr=atr, macd=macd, signal=signal))


# a bull-kereszteződéshez: az ELŐZŐ gyertyán a macd a signal ALATT van
PREV = _sor(macd=-1.0, signal=0.0)


# ---------------------------------------------------------------- alapértelmezés
def test_pipeline_alapertelmezes_kapu_2_3():
    """AZ ÉLES ALAP NEM VÁLTOZHAT MEG ÉSZREVÉTLENÜL.

    2026-08-18-tól tudatos döntéssel a "kapu_2_3" az éles alapértelmezés
    (visszamérés: +6,30% vs +1,15%, PF 1,34 vs 1,09, 4-ből 3 walk-forward
    szakaszban jobb). A `min_score=6` megmarad: az a "6/6" ág küszöbe, és az
    `auto` mód szigorú ágát is ez vezérli.

    2026-11-07: az irányos küszöb 2 -> 3. A teljes futási történetben (135 valós
    kötés) a 2/3-as jelek voltak a leggyengébbek (−0,20R/kötés, mindkét félévben
    negatív). Tudatos döntés, nem szignifikáns bizonyíték — lásd strategia_elemzes/.
    """
    p = pl.Parameterek()
    assert p.konfluencia_mod == "kapu_2_3"
    assert p.irany_kuszob == 3
    assert p.min_score == 6


def test_irany_kuszob_alap_egyezik_app_runner_pipeline():
    """Az app, a runner és a pipeline ugyanazzal a küszöbbel induljon — különben a
    headless futás és a szimulátor más stratégiát mérne, mint az éles app."""
    import pathlib, re
    gy = pathlib.Path(__file__).resolve().parent.parent
    app = (gy / "app.py").read_text(encoding="utf-8")
    runner = (gy / "runner.py").read_text(encoding="utf-8")
    i = app.index("irany_kuszob = st.sidebar.slider(")
    m = re.search(r'\bvalue=(\d)', app[i:i + 400])
    assert m and int(m.group(1)) == 3, "az app irányos-küszöb csúszkájának alapja nem 3"
    m = re.search(r'"--irany-kuszob", type=int, default=(\d)', runner)
    assert m and int(m.group(1)) == 3, "a runner --irany-kuszob alapja nem 3"
    assert pl.Parameterek().irany_kuszob == 3


# ---------------------------------------------------------------- ekvivalencia
@pytest.mark.parametrize("a50,a200,rsi_ok,adx_ok,vol_ok,volat_ok", [
    (1, 1, 1, 1, 1, 1), (0, 1, 1, 1, 1, 1), (1, 0, 1, 1, 1, 1),
    (1, 1, 0, 1, 1, 1), (1, 1, 1, 0, 1, 1), (1, 1, 1, 1, 0, 1),
    (1, 1, 1, 1, 1, 0), (0, 0, 0, 0, 0, 0),
])
def test_kapu_3_3_ekvivalens_a_6_6_tal(a50, a200, rsi_ok, adx_ok, vol_ok, volat_ok):
    """6/6 == kapu + 3/3: mindkettő mind a 3 kaput ÉS mind a 3 irányos jelet kéri.

    Ez a kontroll bizonyítja, hogy a szétválasztás (kapu vs szavazat) önmagában
    NEM változtat a stratégián — csak a küszöb lazítása változtat.
    """
    row = _sor(sma50=99 if a50 else 101, sma200=99 if a200 else 101,
               rsi=50 if rsi_ok else 80, adx=25 if adx_ok else 10,
               volume=1e6 if vol_ok else 8e5, atr_pct=0.5 if volat_ok else 0.05)
    assert score_entry(PREV, row, min_score=6)[0] == \
           score_entry_iranyos(PREV, row, min_score=3)[0]


def test_max_pontszamok():
    assert MAX_SCORE == 6 and MAX_SCORE_IRANYOS == 3


# ---------------------------------------------------------------- kapuk
def test_gyenge_adx_kapu_blokkol():
    """Az ADX iránytalan -> KAPU: bukása minden irányos jel ellenére is blokkol."""
    d, _, _, reszl = score_entry_iranyos(PREV, _sor(adx=10), min_score=1)
    assert d == "KIVÁRÁS" and "KAPU" in reszl[-1]


def test_volumen_kapu_blokkol():
    d, _, _, reszl = score_entry_iranyos(PREV, _sor(volume=5e5), min_score=1)
    assert d == "KIVÁRÁS" and "volumen" in reszl[-1]


def test_volatilitas_kapu_blokkol():
    d, _, _, reszl = score_entry_iranyos(PREV, _sor(atr_pct=0.02), min_score=1)
    assert d == "KIVÁRÁS" and "volatilitás" in reszl[-1]


def test_lazitas_tobb_belepest_enged():
    """2/3-nál egy irányos jel hiányozhat; 3/3-nál nem."""
    row = _sor(sma200=101)                      # az SMA200 szavazat bukik
    assert score_entry_iranyos(PREV, row, min_score=3)[0] == "KIVÁRÁS"
    assert score_entry_iranyos(PREV, row, min_score=2)[0] == "VÉTEL"


# ---------------------------------------------------------------- auto (rezsim)
def test_auto_eros_trendben_a_lazabb_modellt_hasznalja():
    _, _, mx, reszl = score_entry_auto(PREV, _sor(adx=30), min_score=2,
                                       rezsim_adx_kuszob=25.0)
    assert mx == MAX_SCORE_IRANYOS and "erős trend" in reszl[0]


def test_auto_oldalazasban_a_szigoru_6_6_ot_hasznalja():
    _, _, mx, reszl = score_entry_auto(PREV, _sor(adx=18), min_score=2,
                                       rezsim_adx_kuszob=25.0)
    assert mx == MAX_SCORE and "oldalazás" in reszl[0]


def test_auto_hatareset_a_kuszobon_trendnek_szamit():
    """A küszöb >= — pontosan a határon még trendnek vesszük."""
    assert score_entry_auto(PREV, _sor(adx=25), min_score=2,
                            rezsim_adx_kuszob=25.0)[2] == MAX_SCORE_IRANYOS


def test_auto_hianyzo_adx_a_szigoru_agra_esik():
    """Hiányzó ADX-nél a BIZTONSÁGOS (szigorú) ág fut — nem lazítunk vakon."""
    assert score_entry_auto(PREV, _sor(adx=float("nan")), min_score=2)[2] == MAX_SCORE


# ---------------------------------------------------------------- vétó-skálázás
def test_veto_kuszob_skalazodik_a_modell_maximumahoz():
    """VALÓS HIBA VOLT: a vétó-küszöb (5) a 6-os skálához készült. A kapu-modellben
    a maximum 3, így az 5-öt SOHA nem lehetett elérni -> a vétó-mentesség némán
    kikapcsolt, és az LLM óvatoskodása még a tökéletes 3/3-at is blokkolta."""
    # tökéletes jel a saját skáláján -> vétó-mentes MINDKÉT skálán
    assert veto_dontes("VÉTEL", 6, 6, "KIVÁRÁS", veto_bypass_kuszob=5)[0] == "VÉTEL"
    assert veto_dontes("VÉTEL", 3, 3, "KIVÁRÁS", veto_bypass_kuszob=5)[0] == "VÉTEL"


def test_veto_gyenge_jelnel_tovabbra_is_blokkol():
    assert veto_dontes("VÉTEL", 2, 3, "KIVÁRÁS", veto_bypass_kuszob=5)[0] == "KIVÁRÁS"
    assert veto_dontes("VÉTEL", 4, 6, "KIVÁRÁS", veto_bypass_kuszob=5)[0] == "KIVÁRÁS"


def test_ellentmondo_llm_dontes_a_tokeletes_jelet_is_blokkolja():
    """A skálázás NEM lazíthatja fel a valódi nézeteltérés blokkolását."""
    assert veto_dontes("VÉTEL", 3, 3, "ELADÁS", veto_bypass_kuszob=5)[0] == "KIVÁRÁS"
    assert veto_dontes("VÉTEL", 6, 6, "ELADÁS", veto_bypass_kuszob=5)[0] == "KIVÁRÁS"
