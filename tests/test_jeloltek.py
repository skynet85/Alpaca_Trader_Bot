# tests/test_jeloltek.py
"""A jelöltszűrő tesztjei — a 2026-07-22-én ELEMZETT 30 részvény valós adatával.

A PROBLÉMA: aznap 45 irányjelzés született, amiből 1 lett pozíció. A screener
illikvid mikrocapeket hozott, a stratégia 6/6 pontot adott rájuk, aztán a
spread-szűrő kidobta őket. Egyedül az INLF 8 jelzést és 8 LLM-hívást evett meg.

A KÜSZÖBÖK EMPIRIKUSAK. Az aznapi adat kézi címkézés NÉLKÜL kettéválik:

    18 kereskedhető :  ATR%  0,13– 2,37 %   forgalom  $33,4M–849,9M
    12 problémás    :  ATR%  5,41–52,28 %   forgalom  $ 0,1M–  7,9M

Ezek a tesztek a teljes aznapi listát átengedik a szűrőn, és megkövetelik,
hogy a törésvonalat pontosan reprodukálja. Ha valaki elállítja a küszöböket,
itt derül ki, melyik valós papírt engedné be vagy zárná ki tévesen.
"""

import pytest

import jeloltek as jel

# (symbol, ár, gyertya-forgalom $, ATR az ár %-ában) — a 2026-07-22-i naplóból
KERESKEDHETO = [
    ("QQQ", 707.50, 379.0e6, 0.13), ("AAPL", 324.44, 213.6e6, 0.17),
    ("GOOGL", 345.31, 312.6e6, 0.21), ("MSFT", 389.42, 447.6e6, 0.23),
    ("TSLA", 374.81, 290.3e6, 0.31), ("NVDA", 213.35, 849.9e6, 0.32),
    ("AMD", 558.68, 464.6e6, 0.49), ("INTC", 104.39, 224.6e6, 0.50),
    ("PLTR", 124.73, 114.3e6, 0.56), ("MU", 972.77, 717.9e6, 0.60),
    ("SKHY", 166.34, 56.6e6, 0.72), ("SOXL", 164.00, 97.6e6, 0.94),
    ("DRAM", 58.22, 140.8e6, 0.96), ("SPCX", 116.61, 392.4e6, 0.99),
    ("SNDK", 1617.34, 466.9e6, 1.04), ("SMCI", 30.86, 69.5e6, 1.09),
    ("SOXS", 43.42, 33.4e6, 1.61), ("SNXX", 17.61, 126.5e6, 2.37),
]

PROBLEMAS = [
    ("VIVK", 2.29, 0.3e6, 5.41), ("SXTC", 2.08, 0.1e6, 6.78),
    ("INLF", 3.51, 0.4e6, 6.86), ("INM", 1.66, 0.6e6, 7.22),
    ("LABT", 3.26, 1.0e6, 7.31), ("KUST", 1.36, 3.9e6, 11.11),
    ("CHAI", 0.46, 1.3e6, 12.54), ("AEHL", 0.84, 7.9e6, 12.62),
    ("ADVB", 12.34, 2.9e6, 17.85), ("ZBAO", 0.27, 1.1e6, 19.81),
    ("ZCMD", 3.99, 4.4e6, 33.37), ("CPHI", 2.07, 2.2e6, 52.28),
]


def m(symbol, ar, forgalom, atr_pct, **kw):
    """Metrikák a fenti (már kiszámolt) értékekből."""
    volumen = forgalom / ar
    atr = ar * atr_pct / 100.0
    return jel.metrikak(symbol, ar, volumen=volumen, atr=atr, **kw)


# ======================================================================
# A törésvonal reprodukálása
# ======================================================================
@pytest.mark.parametrize("symbol,ar,forgalom,atr_pct", KERESKEDHETO)
def test_kereskedheto_papirok_atmennek(symbol, ar, forgalom, atr_pct):
    ok, indok = jel.megfelel(m(symbol, ar, forgalom, atr_pct))
    assert ok, f"{symbol} kereskedhető, mégis elutasítva: {indok}"


@pytest.mark.parametrize("symbol,ar,forgalom,atr_pct", PROBLEMAS)
def test_problemas_papirok_fennakadnak(symbol, ar, forgalom, atr_pct):
    ok, _ = jel.megfelel(m(symbol, ar, forgalom, atr_pct))
    assert not ok, f"{symbol} (ATR {atr_pct}%, ${forgalom/1e6:.1f}M) átengedve"


def test_a_teljes_napi_lista_hibatlanul_valik_szet():
    """A 30 termék egyben — nulla téves besorolás mindkét irányban."""
    at, el = jel.szures([m(*x) for x in KERESKEDHETO + PROBLEMAS])
    assert set(at) == {x[0] for x in KERESKEDHETO}
    assert {s for s, _ in el} == {x[0] for x in PROBLEMAS}
    assert len(at) == 18 and len(el) == 12


def test_a_kuszobok_a_mert_resbe_esnek():
    """A határok nem önkényesek: a mért két csoport KÖZÉ kell esniük.
    Ha valaki elállítja őket, ez a teszt mondja meg, mit ront el."""
    jo_max_atr = max(x[3] for x in KERESKEDHETO)          # 2.37
    rossz_min_atr = min(x[3] for x in PROBLEMAS)          # 5.41
    assert jo_max_atr < jel.MAX_ATR_PCT < rossz_min_atr

    jo_min_forg = min(x[2] for x in KERESKEDHETO)         # 33.4M
    rossz_max_forg = max(x[2] for x in PROBLEMAS)         # 7.9M
    assert rossz_max_forg < jel.MIN_BAR_FORGALOM < jo_min_forg


# ======================================================================
# Az egyes okok külön-külön
# ======================================================================
def test_inlf_a_konkret_eset():
    """INLF: 8 jelzés, 8 LLM-hívás, 0 kötés. Ezt kell megelőzni."""
    ok, indok = jel.megfelel(m("INLF", 4.54, 16.8e6, 13.59))
    assert not ok
    assert "volatilis" in indok or "illikvid" in indok or "olcsó" in indok


def test_nem_kereskedheto_eszkoz():
    ok, indok = jel.megfelel(m("XYZ", 100.0, 500e6, 1.0, tradable=False))
    assert not ok and "nem kereskedhető" in indok


def test_short_iranynal_a_shortolhatosag_szamit():
    """SPCX: 6 jelzés ment el arra, hogy nem shortolható."""
    metr = m("SPCX", 116.61, 392.4e6, 0.99, shortable=False)
    assert jel.megfelel(metr, irany="VÉTEL")[0], "long irányban mehetne"
    ok, indok = jel.megfelel(metr, irany="ELADÁS")
    assert not ok and "shortolható" in indok


def test_tul_draga_papir():
    ok, indok = jel.megfelel(m("BRK.A", 700_000.0, 900e6, 0.5))
    assert not ok and "drága" in indok


# ======================================================================
# Hiányzó adat — nem utasítunk el vaktában
# ======================================================================
def test_hianyzo_atr_nem_utasit_el():
    metr = jel.metrikak("AAPL", 324.44, volumen=658_000, atr=None)
    assert metr.atr_pct is None
    assert jel.megfelel(metr)[0], "ATR nélkül is átengedhető"


def test_hianyzo_forgalom_alapban_elutasit():
    """Forgalom-adat nélkül nem tudjuk, likvid-e — részvényen ez elutasítás."""
    metr = jel.metrikak("XYZ", 50.0, volumen=None, atr=1.0)
    assert not jel.megfelel(metr)[0]


def test_nan_ertekek_nem_dobnak_hibat():
    metr = jel.metrikak("XYZ", float("nan"), volumen=float("nan"), atr=float("nan"))
    ok, indok = jel.megfelel(metr)
    assert isinstance(ok, bool) and isinstance(indok, str)


# ======================================================================
# Kriptó: más szabályok
# ======================================================================
@pytest.mark.parametrize("symbol,ar,atr_pct", [
    ("BTC/USD", 65606.61, 0.27), ("ETH/USD", 1919.00, 0.22),
    ("ADA/USD", 0.17, 0.29), ("LDO/USD", 0.39, 0.49),
])
def test_kripto_atmegy_ar_es_forgalom_korlat_nelkul(symbol, ar, atr_pct):
    """Kriptón az ár bármi lehet (tört mennyiség), és a bar-volumen gyakran 0."""
    metr = jel.metrikak(symbol, ar, volumen=0, atr=ar * atr_pct / 100)
    assert jel.megfelel(metr, jel.kripto_kuszobok())[0], symbol


def test_kripton_is_szamit_a_volatilitas():
    """Egy 20%-os ATR-ű token ugyanúgy kereskedhetetlen."""
    metr = jel.metrikak("JUNK/USD", 0.004, volumen=0, atr=0.0008)   # 20%
    assert not jel.megfelel(metr, jel.kripto_kuszobok())[0]


def test_kripto_kuszob_nem_kotelezi_a_forgalmat():
    k = jel.kripto_kuszobok()
    assert k.forgalom_kotelezo is False and k.min_ar == 0.0


# ======================================================================
# összefoglaló
# ======================================================================
def test_osszefoglalo_csoportosit():
    _at, el = jel.szures([m(*x) for x in PROBLEMAS])
    o = jel.osszefoglalo(el)
    assert sum(o.values()) == len(PROBLEMAS)
    assert all(isinstance(k, str) and v > 0 for k, v in o.items())
