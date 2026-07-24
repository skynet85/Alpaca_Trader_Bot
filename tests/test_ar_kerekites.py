# tests/test_ar_kerekites.py
"""A tick-méret (kerekítés) tesztjei — ESZKÖZOSZTÁLYONKÉNT eltérő szabály.

KÉT VALÓS HIBA vezetett ide, ELLENTÉTES irányban:

1) 2026-07-22 délelőtt — az atr_bracket fixen 2 tizedesre kerekített.
   Részvényre jó, olcsó kriptón katasztrofális:
     - LDO/USD $0,39-nél a stop RÁESETT a belépési árra (napló: ar=0.39 stop=0.39)
     - ADA/USD $0,41-nél belépés == stop == cél
     - SHIB/USD-nél a stop 0,0 lett volna

2) 2026-07-22 16:05 — a fenti javítás TÚLLŐTT: a részvényekre is finomabb
   felbontást engedett. SMCI $31,27-nél a cél 33.7707 lett, amit az Alpaca
   elutasított:
     "invalid take_profit.limit_price 33.7707.
      sub-penny increment does not fulfill minimum pricing criteria"
   OK: SEC Rule 612 — 1 dollár FELETTI részvény csak egész centben árazható.

A helyes szabály tehát NEM csak az árszinttől, hanem az ESZKÖZOSZTÁLYTÓL is függ.
"""

import pytest

from strategy import ar_tizedesek, atr_bracket


# ------------------------------------------------- RÉSZVÉNY: SEC sub-penny szabály
@pytest.mark.parametrize("ar,vart", [
    (517.59, 2), (31.27, 2), (12.5, 2), (1.0, 2),   # >= $1 -> egész cent
    (0.99, 4), (0.35, 4), (0.0004, 4),              # <  $1 -> 4 tizedes engedett
])
def test_reszveny_tizedesek(ar, vart):
    assert ar_tizedesek(ar, crypto=False) == vart


def test_reszveny_az_alapertelmezes():
    """crypto flag nélkül a BIZTONSÁGOS (részvény) szabály érvényes."""
    assert ar_tizedesek(31.27) == 2


@pytest.mark.parametrize("ar,atr", [
    (31.27, 0.62), (517.59, 0.735), (12.5, 0.08), (1.05, 0.01), (250.0, 3.4),
])
def test_reszveny_szintek_egesz_centre_esnek(ar, atr):
    """SEC Rule 612: $1 felett minden ár egész cent kell legyen."""
    for irany in ("VÉTEL", "ELADÁS"):
        s, t = atr_bracket(ar, atr, irany, sl_atr=2.0, tp_atr=4.0, crypto=False)
        if s is None:
            continue
        for szint in (s, t):
            assert round(szint, 2) == szint, f"{szint} nem egész cent ({irany})"


def test_smci_valos_hibaeset():
    """A naplóból: SMCI @ 31.27 -> a cél 33.7707 volt, az Alpaca elutasította."""
    s, t = atr_bracket(31.27, 0.62519, "VÉTEL", sl_atr=2.0, tp_atr=4.0, crypto=False)
    assert s == round(s, 2) and t == round(t, 2)
    assert t != 33.7707
    assert s < 31.27 < t


# ----------------------------------------------------------------- KRIPTÓ: finomabb
@pytest.mark.parametrize("ar,vart", [
    (66000, 2), (2138.93, 2), (100, 2),
    (99.5, 4), (1.0, 4),
    (0.41, 6), (0.01, 6),
    (0.000024, 8),
])
def test_kripto_tizedesek_arszint_szerint(ar, vart):
    assert ar_tizedesek(ar, crypto=True) == vart


def test_tizedesek_ervenytelen_bemenet():
    assert ar_tizedesek(0, crypto=True) == 8
    assert ar_tizedesek(None, crypto=True) == 8
    assert ar_tizedesek(None, crypto=False) == 4


def test_ada_stop_nem_esik_a_belepesre():
    """A naplóban: ADA $0,41 -> belépés == stop == cél volt."""
    stop, tp = atr_bracket(0.41, 0.0012, "VÉTEL", sl_atr=2.0, tp_atr=4.0, crypto=True)
    assert stop is not None and tp is not None
    assert stop < 0.41 < tp, f"stop={stop} tp={tp} — nem fogja közre a belépést"


def test_ldo_stop_elkulonul():
    """A naplóban: LDO $0,39 -> ar=0.39 stop=0.39."""
    stop, tp = atr_bracket(0.39, 0.0030, "VÉTEL", sl_atr=2.0, tp_atr=4.0, crypto=True)
    assert stop < 0.39 < tp


def test_shib_nem_lesz_nulla_stop():
    """Nagyon olcsó tokennél a stop nem eshet 0-ra."""
    stop, tp = atr_bracket(0.000024, 0.0000004, "VÉTEL", sl_atr=2.0, tp_atr=4.0, crypto=True)
    assert stop is None or stop > 0, "a stop nem lehet 0 vagy negatív"
    if stop is not None:
        assert stop < 0.000024 < tp


# ------------------------------------------------------------- közös invariánsok
@pytest.mark.parametrize("ar,atr,kripto", [
    (66000, 1200, True), (2138.93, 6.04, True), (0.39, 0.003, True),
    (0.41, 0.0012, True), (100.0, 2.0, False), (12.5, 0.08, False),
    (31.27, 0.625, False), (517.59, 0.735, False),
])
def test_stop_es_cel_mindig_kozrefogja_a_belepest(ar, atr, kripto):
    """LONG: stop < ár < cél.  SHORT: cél < ár < stop.  Minden árszinten."""
    s, t = atr_bracket(ar, atr, "VÉTEL", sl_atr=2.0, tp_atr=4.0, crypto=kripto)
    if s is not None:
        assert s < ar < t
    s, t = atr_bracket(ar, atr, "ELADÁS", sl_atr=2.0, tp_atr=4.0, crypto=kripto)
    if s is not None:
        assert t < ar < s


def test_tul_kicsi_atr_eseten_nincs_szint():
    """Ha az ATR olyan kicsi, hogy a kerekítés összeejtené: (None, None)."""
    s, t = atr_bracket(0.41, 1e-12, "VÉTEL", crypto=True)
    assert s is None and t is None
    # Részvénynél a 2 tizedes miatt ez már egy szerény ATR-nél is bekövetkezik
    s, t = atr_bracket(31.27, 0.001, "VÉTEL", crypto=False)
    assert s is None and t is None


def test_kivarasra_nincs_szint():
    assert atr_bracket(100.0, 2.0, "KIVÁRÁS") == (None, None)


# --------------------------------------------- a pipeline az eszközosztályt átadja
def test_pipeline_reszvenyre_egesz_centet_ad():
    """A pipeline-nak a Jel.is_crypto alapján kell kerekítenie."""
    import pipeline as pl
    jel = pl.Jel(symbol="SMCI", ervenyes=True, dontes="VÉTEL", pont=6, max_pont=6,
                 ar=31.27, elo_ar=31.27, atr=0.62519, is_crypto=False)
    d = pl.vegleges_dontes(jel, 100_000, pl.Parameterek(min_score=1))
    assert d.dontes == "VÉTEL"
    assert d.stop == round(d.stop, 2) and d.tp == round(d.tp, 2), \
        f"sub-penny szint: stop={d.stop} tp={d.tp}"


def test_pipeline_kriptora_finom_szintet_ad():
    import pipeline as pl
    jel = pl.Jel(symbol="ADA/USD", ervenyes=True, dontes="VÉTEL", pont=6, max_pont=6,
                 ar=0.41, elo_ar=0.41, atr=0.0012, is_crypto=True)
    d = pl.vegleges_dontes(jel, 100_000, pl.Parameterek(min_score=1))
    assert d.dontes == "VÉTEL"
    assert d.stop < 0.41 < d.tp


def test_pipeline_nem_lep_be_ervenytelen_szinttel():
    import pipeline as pl
    jel = pl.Jel(symbol="ADA/USD", ervenyes=True, dontes="VÉTEL", pont=6, max_pont=6,
                 ar=0.41, elo_ar=0.41, atr=1e-12, is_crypto=True)
    d = pl.vegleges_dontes(jel, 100_000, pl.Parameterek(min_score=1))
    assert d.dontes == "KIVÁRÁS"
    assert "érvénytelen stop" in d.megjegyzes
    assert pl.belepesre_kesz(d) is False


# ------------------------------------------------------- limit ár: ugyanaz a szabály
def test_limit_ar_reszvenyre_egesz_cent():
    """A limit árra is vonatkozik a sub-penny szabály."""
    import execution as ex
    q = {"elerheto": True, "bid": 31.253, "ask": 31.287, "mid": 31.27,
         "spread": 0.034, "spread_pct": 0.1}
    ar = ex.limit_ar(q, "VÉTEL", ex.MOD_MID, symbol="SMCI")
    assert ar == round(ar, 2), f"{ar} sub-penny limit ár"


def test_limit_ar_symbol_nelkul_reszvenykent_kerekit():
    import execution as ex
    q = {"elerheto": True, "bid": 31.253, "ask": 31.287, "mid": 31.27,
         "spread": 0.034, "spread_pct": 0.1}
    ar = ex.limit_ar(q, "VÉTEL", ex.MOD_MID)
    assert ar == round(ar, 2)


def test_limit_ar_kriptora_finomabb():
    import execution as ex
    q = {"elerheto": True, "bid": 0.4102, "ask": 0.4108, "mid": 0.4105,
         "spread": 0.0006, "spread_pct": 0.15}
    ar = ex.limit_ar(q, "VÉTEL", ex.MOD_MID, symbol="ADA/USD")
    assert ar == pytest.approx(0.4105, abs=1e-6), f"kriptón elveszett a felbontás: {ar}"
