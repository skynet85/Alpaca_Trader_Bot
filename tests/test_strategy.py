# tests/test_strategy.py
"""A kereskedési logika tesztjei: indikátorok, pontozás, trailing stop,
kereskedési idő-ablak, esemény-blackout, tőke-kalkulátor."""

import pandas as pd
import pytest

from strategy import (MAX_SCORE, add_indicators, atr_bracket, blackout_aktiv,
                      risk_based_qty, score_entry, session_ok, toke_szukseglet,
                      uj_trailing_stop)

ATR, SL, TRAIL, E = 2.0, 2.0, 3.0, 100.0
INIT_LONG, INIT_SHORT = 96.0, 104.0


# ----------------------------------------------------------------- indikátorok
def test_add_indicators_minden_oszlop(ohlcv):
    df = add_indicators(ohlcv)
    for oszlop in ["sma20", "sma50", "sma200", "rsi", "macd", "signal",
                   "atr", "adx", "vol_sma20", "atr_pct"]:
        assert oszlop in df.columns
        assert pd.notna(df[oszlop].iloc[-1]), f"{oszlop} NaN az utolsó soron"


def test_rsi_ertektartomany(ohlcv):
    rsi = add_indicators(ohlcv)["rsi"].dropna()
    assert rsi.between(0, 100).all()


def test_rsi_nem_oszt_nullaval():
    """Csak emelkedő ár -> nincs veszteség -> a nullával osztás nem dobhat hibát."""
    n = 60
    ar = pd.Series(range(100, 100 + n), dtype=float)
    df = pd.DataFrame({"timestamp": pd.date_range("2026-01-01", periods=n, freq="h", tz="UTC"),
                       "open": ar, "high": ar + 1, "low": ar - 1, "close": ar, "volume": 1000.0})
    assert add_indicators(df)["rsi"].notna().all()


# -------------------------------------------------------------------- pontozás
def test_score_entry_trigger_nelkul_kivaras(ohlcv):
    df = add_indicators(ohlcv).dropna().reset_index(drop=True)
    # két egymást követő sor MACD-kereszteződés nélkül
    for i in range(1, len(df)):
        elozo, most = df.iloc[i - 1], df.iloc[i]
        kereszt = ((elozo["macd"] < elozo["signal"]) != (most["macd"] < most["signal"]))
        if not kereszt:
            d, pont, mx, _ = score_entry(elozo, most)
            assert d == "KIVÁRÁS" and pont == 0 and mx == MAX_SCORE
            return
    pytest.skip("nem volt kereszteződés-mentes gyertyapár")


def test_score_entry_kuszob_monoton(ohlcv):
    """Magasabb küszöb sosem adhat TÖBB belépést."""
    df = add_indicators(ohlcv).dropna().reset_index(drop=True)
    szamok = []
    for kuszob in range(1, MAX_SCORE + 1):
        db = sum(score_entry(df.iloc[i - 1], df.iloc[i], min_score=kuszob)[0] != "KIVÁRÁS"
                 for i in range(1, len(df)))
        szamok.append(db)
    assert szamok == sorted(szamok, reverse=True)


def test_score_entry_short_tiltas(ohlcv):
    df = add_indicators(ohlcv).dropna().reset_index(drop=True)
    for i in range(1, len(df)):
        d, *_ = score_entry(df.iloc[i - 1], df.iloc[i], allow_short=False, min_score=1)
        assert d != "ELADÁS"


# ------------------------------------------------------------ bracket / méret
@pytest.mark.parametrize("dontes,vart_stop,vart_tp", [
    ("VÉTEL", 96.0, 108.0), ("ELADÁS", 104.0, 92.0), ("KIVÁRÁS", None, None)])
def test_atr_bracket(dontes, vart_stop, vart_tp):
    assert atr_bracket(100.0, ATR, dontes, SL, 4.0) == (vart_stop, vart_tp)


def test_risk_based_qty_kockazat_aranyos():
    """1% kockázat 100k tőkén, 4 USD stop-táv -> 250 db."""
    assert risk_based_qty(100_000, 100.0, ATR, risk_pct=1.0, sl_atr=SL) == 250


def test_risk_based_qty_tokekorlat():
    """Kevés készpénz esetén a darabszám nem lépheti túl a tőkét."""
    assert risk_based_qty(500, 100.0, ATR, risk_pct=100.0, sl_atr=SL) == 5


@pytest.mark.parametrize("atr", [0, None, -1])
def test_risk_based_qty_ervenytelen_atr(atr):
    assert risk_based_qty(100_000, 100.0, atr) == 0


# --------------------------------------------------------------- trailing stop
@pytest.mark.parametrize("extremum,stop,vart", [
    (100.0, INIT_LONG, None),    # 100-6=94 < 96 -> nincs javulás
    (103.0, INIT_LONG, 97.0),    # trailing 1R alatt is követ
    (104.0, INIT_LONG, 100.0),   # +1R -> breakeven
    (110.0, INIT_LONG, 104.0),   # max(BE 100, 110-6=104)
    (110.0, 104.0, None),        # már ott van
    (102.0, 99.0, None),         # 102-6=96 < 99
])
def test_trailing_long(extremum, stop, vart):
    assert uj_trailing_stop("long", E, ATR, extremum, stop, TRAIL, True, SL) == vart


@pytest.mark.parametrize("extremum,stop,vart", [
    (100.0, INIT_SHORT, None),
    (97.0, INIT_SHORT, 103.0),
    (96.0, INIT_SHORT, 100.0),
    (90.0, INIT_SHORT, 96.0),
    (90.0, 96.0, None),
])
def test_trailing_short(extremum, stop, vart):
    assert uj_trailing_stop("short", E, ATR, extremum, stop, TRAIL, True, SL) == vart


@pytest.mark.parametrize("args", [
    ("long", E, 0, 110, 96), ("long", E, None, 110, 96), ("long", E, ATR, 110, None)])
def test_trailing_ervenytelen_bemenet(args):
    assert uj_trailing_stop(*args) is None


def test_trailing_mikro_javulas_nem_mozdit():
    """Kerekítés UTÁN kell javulnia — különben felesleges megbízás-módosítás."""
    assert uj_trailing_stop("long", E, ATR, 102.004, 96.0, TRAIL, False, SL) is None
    assert uj_trailing_stop("long", E, ATR, 102.02, 96.0, TRAIL, False, SL) == 96.02


@pytest.mark.parametrize("oldal", ["long", "short"])
def test_trailing_monoton(oldal):
    """A stop SOHA nem mozdulhat a kockázat irányába."""
    import random
    random.seed(1)
    stop = INIT_LONG if oldal == "long" else INIT_SHORT
    extremum = E
    for _ in range(300):
        if oldal == "long":
            extremum = max(extremum, E + random.uniform(-2, 8))
        else:
            extremum = min(extremum, E - random.uniform(-2, 8))
        uj = uj_trailing_stop(oldal, E, ATR, extremum, stop, TRAIL, True, SL)
        if uj is not None:
            assert (uj > stop) if oldal == "long" else (uj < stop)
            stop = uj


# ------------------------------------------------------- kereskedési idő-ablak
@pytest.mark.parametrize("ido,vart", [
    ("2026-07-20 14:00", True),    # 10:00 NY (nyári idő)
    ("2026-07-20 13:59", False),   # 9:59 NY — még túl korai
    ("2026-07-20 18:00", True),    # 14:00 NY — utolsó perc
    ("2026-07-20 18:01", False),   # 14:01 NY — már késő (2026-12-19 óta)
    ("2026-07-20 19:30", False),   # 15:30 NY — a régi ablakvég, már nincs belépés
    ("2026-07-18 15:00", False),   # szombat
    ("2026-01-20 15:00", True),    # téli idő: 10:00 NY
    ("2026-01-20 14:59", False),
])
def test_session_ok(ido, vart):
    assert session_ok(pd.Timestamp(ido, tz="UTC")) is vart


def test_session_ok_naiv_timestamp_utc_kent():
    assert session_ok(pd.Timestamp("2026-07-20 14:00")) is True


# ------------------------------------------------------------ esemény-blackout
def test_blackout_ablak():
    ev = [pd.Timestamp("2026-07-22 00:00")]
    ny = "America/New_York"
    assert blackout_aktiv(pd.Timestamp("2026-07-21 12:00", tz=ny), ev, 24)[0] is True
    assert blackout_aktiv(pd.Timestamp("2026-07-20 12:00", tz=ny), ev, 24)[0] is False
    assert blackout_aktiv(pd.Timestamp("2026-07-22 06:00", tz=ny), ev, 24)[0] is True
    assert blackout_aktiv(pd.Timestamp("2026-07-23 06:00", tz=ny), ev, 24)[0] is False


def test_blackout_ures_lista_nem_tilt():
    assert blackout_aktiv(pd.Timestamp("2026-07-21 12:00", tz="UTC"), [], 24) == (False, "")


def test_blackout_indok_tartalmazza_a_datumot():
    ev = [pd.Timestamp("2026-07-22 00:00")]
    tiltva, indok = blackout_aktiv(pd.Timestamp("2026-07-21 12:00"), ev, 24)
    assert tiltva and "2026-07-22" in indok


# ------------------------------------------------------------ tőke-kalkulátor
def test_toke_szukseglet_aranyos():
    k10, k100 = toke_szukseglet(10), toke_szukseglet(100)
    assert k10["elmeleti_minimum"] * 10 == pytest.approx(k100["elmeleti_minimum"])
    assert k10["ajanlott_toke"] > k10["elmeleti_minimum"]
    # A FINRA 2026-06-04-én visszavonta a PDT $25 000-es minimumát;
    # margin-számlán már a $2 000-es általános minimum érvényes.
    assert k10["pdt_minimum"] == 2_000


def test_toke_szukseglet_negativ_edge_eseten_none():
    """Negatív várható értékű szabályra nincs értelmes tőkeigény."""
    assert toke_szukseglet(50, win_rate=0.2, rr=1.0) is None
