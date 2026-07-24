# tests/test_tick_meret_vegpontok.py
"""VÉGPONT-TESZTEK: minden ár, ami a BRÓKERHEZ kimegy, érvényes tick-en van-e?

MIÉRT KÜLÖN FÁJL: a tick-hibát kétszer is elkövettük (előbb kriptóra rossz fix
2 tizedes, majd a javítás után részvényre rossz 4 tizedes). Az ok mindkétszer az
volt, hogy a kerekítés TÖBB helyen, egymástól függetlenül történt:

    pipeline.atr_bracket      -> stop / take_profit a belépéskor
    execution.limit_ar        -> limit ár a belépéskor
    crypto.submit_crypto_stop -> a kriptó stop-megbízás ára
    strategy.uj_trailing_stop -> a stop MÓDOSÍTÁSA a pozíció futása közben

Egy helyen javítani nem elég. Ezek a tesztek MINDEGYIK végpontot lefedik,
és a bróker valódi szabályát ellenőrzik, nem az implementációt:

    RÉSZVÉNY >= $1  -> egész cent (SEC Rule 612, sub-penny tilalom)
    RÉSZVÉNY <  $1  -> legfeljebb 4 tizedes
    KRIPTÓ          -> nincs sub-penny korlát
"""

import pytest

import crypto as cr
import execution as ex
import pipeline as pl
from strategy import uj_trailing_stop


def sub_penny(ar):
    """Megsérti-e a részvényekre vonatkozó tick-szabályt?"""
    if ar is None:
        return False
    tizedes = 2 if abs(ar) >= 1.0 else 4
    return round(ar, tizedes) != ar


# valós árszintek a naplóból + szélsőértékek
RESZVENY_ESETEK = [
    ("SMCI", 31.27, 0.62519), ("TSLA", 517.59, 7.35), ("IWM", 231.44, 1.82),
    ("GLD", 312.08, 2.04), ("MU", 187.3, 4.11), ("SOXL", 28.44, 1.9),
    ("SXTC", 1.05, 0.09), ("ZCMD", 0.8734, 0.041), ("INM", 3.17, 0.28),
]


# ---------------------------------------- 0. a tick a SZINT árából következik
def test_dollar_hatart_atlepo_cel():
    """VALÓS ÉL (a teszt találta): ZCMD $0,8734 -> a cél $1,0374 lenne.

    A belépés $1 ALATT van (ott 4 tizedes engedett), a CÉL viszont $1 FELETT —
    ott már egész cent kötelező. Ha a belépési ár alapján kerekítenénk, a bróker
    a take-profit lábat elutasítaná.
    """
    jel = pl.Jel(symbol="ZCMD", ervenyes=True, dontes="VÉTEL", pont=6, max_pont=6,
                 ar=0.8734, elo_ar=0.8734, atr=0.041, is_crypto=False)
    d = pl.vegleges_dontes(jel, 100_000, pl.Parameterek(min_score=1))
    assert d.tp > 1.0, "a teszt előfeltétele: a cél a $1 határ fölé esik"
    assert d.tp == round(d.tp, 2), f"sub-penny cél a $1 határ felett: {d.tp}"
    assert d.stop == round(d.stop, 4), f"$1 alatt max 4 tizedes: {d.stop}"


def test_dollar_hatart_atlepo_stop_short_eseten():
    """Tükörkép: short belépés $1 alatt, a STOP a $1 határ fölé kerül."""
    jel = pl.Jel(symbol="ZCMD", ervenyes=True, dontes="ELADÁS", pont=6, max_pont=6,
                 ar=0.9312, elo_ar=0.9312, atr=0.055, is_crypto=False)
    d = pl.vegleges_dontes(jel, 100_000, pl.Parameterek(min_score=1))
    assert d.stop > 1.0
    assert d.stop == round(d.stop, 2), f"sub-penny stop a $1 határ felett: {d.stop}"


# ------------------------------------------------- 1. belépési stop / take-profit
@pytest.mark.parametrize("sym,ar,atr", RESZVENY_ESETEK)
def test_belepesi_szintek_reszvenyre(sym, ar, atr):
    for irany in ("VÉTEL", "ELADÁS"):
        jel = pl.Jel(symbol=sym, ervenyes=True, dontes=irany, pont=6, max_pont=6,
                     ar=ar, elo_ar=ar, atr=atr, is_crypto=False)
        d = pl.vegleges_dontes(jel, 100_000, pl.Parameterek(min_score=1))
        assert not sub_penny(d.stop), f"{sym} {irany}: sub-penny stop {d.stop}"
        assert not sub_penny(d.tp), f"{sym} {irany}: sub-penny cél {d.tp}"


# --------------------------------------------------------------- 2. limit belépés
@pytest.mark.parametrize("sym,ar,atr", RESZVENY_ESETEK)
def test_limit_ar_reszvenyre(sym, ar, atr):
    spread = max(ar * 0.0003, 0.0001)
    q = {"elerheto": True, "bid": ar - spread / 2, "ask": ar + spread / 2,
         "mid": ar, "spread": spread, "spread_pct": spread / ar * 100}
    for mod in (ex.MOD_MID, ex.MOD_PASSZIV, ex.MOD_AGRESSZIV):
        for irany in ("VÉTEL", "ELADÁS"):
            limit = ex.limit_ar(q, irany, mod, symbol=sym)
            assert not sub_penny(limit), f"{sym} {irany} {mod}: sub-penny limit {limit}"


# ------------------------------------------------------ 3. trailing stop módosítás
@pytest.mark.parametrize("sym,ar,atr", RESZVENY_ESETEK)
def test_trailing_stop_reszvenyre(sym, ar, atr):
    """A stop MÓDOSÍTÁSA is a brókerhez megy — arra is áll a tick-szabály."""
    for oldal, extremum, stop in (("long", ar * 1.05, ar - 2 * atr),
                                  ("short", ar * 0.95, ar + 2 * atr)):
        uj = uj_trailing_stop(oldal, ar, atr, extremum, stop,
                              trail_atr=3.0, breakeven=True, sl_atr=2.0, crypto=False)
        assert not sub_penny(uj), f"{sym} {oldal}: sub-penny trailing stop {uj}"


def test_trailing_stop_kriptoval_tud_mozdulni():
    """Olcsó kriptón a fix 1 centes minimum lépés befagyasztaná a stopot."""
    ar, atr = 0.41, 0.0012
    stop = ar - 2 * atr                        # 0.4076
    extremum = ar + 3 * atr                    # jelentős elmozdulás felfelé
    uj = uj_trailing_stop("long", ar, atr, extremum, stop,
                          trail_atr=1.0, breakeven=True, sl_atr=2.0, crypto=True)
    assert uj is not None, "a kriptó trailing stop nem mozdult — túl durva a lépésköz"
    assert uj > stop


def test_trailing_stop_reszvenyen_nem_zajong():
    """Részvényen a centnél kisebb javulás NEM indíthat API-hívást."""
    ar, atr = 100.0, 2.0
    stop = 96.0
    uj = uj_trailing_stop("long", ar, atr, 100.001, stop,
                          trail_atr=2.0, breakeven=False, sl_atr=2.0, crypto=False)
    assert uj is None or uj >= stop + 0.01


# --------------------------------------------------- 4. kriptó stop-megbízás ára
def test_kripto_stop_megbizas_megorzi_a_felbontast():
    """A submit_crypto_stop korábban fixen 2 tizedesre kerekített: a gondosan
    kiszámolt 0,4076-os stop 0,41-re — a BELÉPÉSI árra — ugrott volna vissza."""
    rogzitett = {}

    class HamisKliens:
        def submit_order(self, req):
            rogzitett["stop"] = float(req.stop_price)

    ok = cr.submit_crypto_stop(HamisKliens(), "ADA/USD", 1000.0, 0.40760)
    assert ok is True
    assert rogzitett["stop"] == pytest.approx(0.4076, abs=1e-6), \
        f"a stop visszakerekedett: {rogzitett['stop']}"
    assert rogzitett["stop"] < 0.41, "a stop a belépési árra esett — nincs védelem"


def test_kripto_stop_nagyon_olcso_tokenre():
    rogzitett = {}

    class HamisKliens:
        def submit_order(self, req):
            rogzitett["stop"] = float(req.stop_price)

    cr.submit_crypto_stop(HamisKliens(), "SHIB/USD", 1e6, 0.00002312)
    assert rogzitett["stop"] > 0, "a stop 0-ra kerekedett"


# ------------------------------------------------------------ 5. kriptó megmarad
@pytest.mark.parametrize("sym,ar,atr", [
    ("BTC/USD", 66000.0, 1200.0), ("ETH/USD", 2138.93, 60.4),
    ("ADA/USD", 0.41, 0.0012), ("LDO/USD", 0.39, 0.003),
])
def test_kripto_szintek_kozrefogjak_a_belepest(sym, ar, atr):
    jel = pl.Jel(symbol=sym, ervenyes=True, dontes="VÉTEL", pont=6, max_pont=6,
                 ar=ar, elo_ar=ar, atr=atr, is_crypto=True)
    d = pl.vegleges_dontes(jel, 100_000, pl.Parameterek(min_score=1))
    assert d.dontes == "VÉTEL"
    assert d.stop < ar < d.tp, f"{sym}: stop={d.stop} ar={ar} tp={d.tp}"
