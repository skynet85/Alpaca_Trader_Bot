# tests/test_overnight.py
# Az OVERNIGHT / SWING tartási szabály (strategy.tarthato_overnight) tesztjei.
# Elv: CSAK erős nyerőt tartunk, earnings előtt SOHA (gap-kockázat), max N napig.

from strategy import tarthato_overnight


def test_eros_nyero_tarthato():
    tart, indok = tarthato_overnight(1.5, earnings_kozel=False, tartott_napok=0)
    assert tart is True and "nyerő" in indok


def test_vesztes_zar():
    tart, indok = tarthato_overnight(-0.5, earnings_kozel=False, tartott_napok=0)
    assert tart is False and "EOD" in indok


def test_gyenge_nyero_zar():
    # 0.5R < az alap 1.0R küszöb -> nem tartjuk
    assert tarthato_overnight(0.5, False, 0)[0] is False


def test_earnings_kozel_mindig_zar():
    # earnings közel: erős nyerő ELLENÉRE zárunk (gap-kockázat)
    tart, indok = tarthato_overnight(3.0, earnings_kozel=True, tartott_napok=0)
    assert tart is False and "earnings" in indok


def test_max_napok_zar():
    tart, indok = tarthato_overnight(2.0, earnings_kozel=False, tartott_napok=3)
    assert tart is False and "napot" in indok


def test_masodik_nap_meg_tart():
    assert tarthato_overnight(1.5, False, 2, max_napok=3)[0] is True


def test_earnings_elsobbseget_elvez():
    # earnings-ellenőrzés a max-nap ellenőrzés ELŐTT fut
    assert "earnings" in tarthato_overnight(2.0, True, 9)[1]


def test_kuszob_allithato():
    # magasabb min_r küszöbnél az 1.2R már nem elég
    assert tarthato_overnight(1.2, False, 0, min_nyereseg_r=1.5)[0] is False
    assert tarthato_overnight(1.6, False, 0, min_nyereseg_r=1.5)[0] is True
