# tests/test_crypto.py
"""A kriptó-kereskedés tesztjei.

A kriptó a részvényektől ELTÉRŐ szabályokkal működik: 24/7, csak long, tört
mennyiség, GTC, nincs bracket. A stratégia LOGIKÁJA ugyanaz, csak a keret más.
"""

import pytest

import crypto as cr
from strategy import session_ok


# ------------------------------------------------------- szimbólum-felismerés
@pytest.mark.parametrize("symbol,vart", [
    ("BTC/USD", True), ("ETH/USD", True), ("SOL/USD", True),
    ("QQQ", False), ("AAPL", False), ("SPY", False),
])
def test_is_crypto(symbol, vart):
    assert cr.is_crypto(symbol) is vart


def test_is_crypto_ervenytelen_bemenet():
    assert cr.is_crypto(None) is False
    assert cr.is_crypto(123) is False


def test_crypto_assets_mind_per_jeles():
    for s in cr.CRYPTO_ASSETS:
        assert "/" in s and cr.is_crypto(s)


# ---------------------------------------------------------------- 24/7 session
def test_crypto_session_mindig_nyitva():
    import pandas as pd
    # olyan időpont, ami részvényre ZÁRVA (hajnal, hétvége)
    hajnal = pd.Timestamp("2026-07-21 03:00", tz="UTC")
    szombat = pd.Timestamp("2026-07-18 12:00", tz="UTC")
    assert session_ok(hajnal, crypto=True) is True
    assert session_ok(szombat, crypto=True) is True
    # ugyanez részvényre zárva
    assert session_ok(hajnal, crypto=False) is False


# ------------------------------------------------------------- long-only
def test_crypto_csak_long():
    assert cr.crypto_belepes_engedelyezett("VÉTEL") == (True, "")
    ok, indok = cr.crypto_belepes_engedelyezett("ELADÁS")
    assert ok is False and "shortolható" in indok


# ------------------------------------------------------------ tört méretezés
def test_crypto_tort_mennyiseg():
    # $10k tőke, BTC $100k, ATR $2000, 1% kockázat, 2 ATR stop
    # kockázat: $100 / (2*2000=$4000) = 0.025 BTC
    # kitettség-limit: 25% * 10000 / 100000 = 0.025 BTC
    qty, vagta = cr.crypto_qty(10_000, 100_000, 2_000, risk_pct=1.0, sl_atr=2.0,
                               max_position_pct=25)
    assert 0 < qty < 1                    # tört, nem egész
    assert isinstance(qty, float)


def test_crypto_kockazat_es_limit_kozul_kisebbik():
    # kis ATR -> nagy kockázat-alapú méret -> a kitettség-limit vág
    qty, vagta = cr.crypto_qty(10_000, 50_000, 10, risk_pct=1.0, sl_atr=2.0,
                               max_position_pct=25)
    # limit: 25% * 10000 / 50000 = 0.05 ; kockázat: 100/20 = 5 -> a limit vág
    assert qty == pytest.approx(0.05, abs=1e-6) and vagta is True


def test_crypto_kitettseg_sosem_lepi_tul_a_limitet():
    for toke in (1000, 10_000, 100_000):
        for ar in (500.0, 50_000.0, 120_000.0):
            for atr in (5.0, 500.0, 3000.0):
                qty, _ = cr.crypto_qty(toke, ar, atr, risk_pct=1.0, sl_atr=2.0,
                                       max_position_pct=25)
                assert qty * ar <= toke * 0.25 + ar * 1e-6


def test_crypto_tul_kicsi_qty_nulla():
    # túl kicsi tőke -> a min_qty alatti méret 0
    qty, _ = cr.crypto_qty(10, 100_000, 2000, risk_pct=1.0, sl_atr=2.0, min_qty=0.0001)
    assert qty == 0.0


@pytest.mark.parametrize("atr", [0, None, -1])
def test_crypto_ervenytelen_atr(atr):
    qty, _ = cr.crypto_qty(10_000, 100_000, atr)
    assert qty == 0.0


# ------------------------------------------------- megbízás-paraméterek (mock)
class FakeTrading:
    def __init__(self, dob_stop=False):
        self.megbizasok = []
        self._dob_stop = dob_stop

    def submit_order(self, req):
        # a stop megbízásnak van stop_price-a
        if getattr(req, "stop_price", None) is not None and self._dob_stop:
            raise RuntimeError("stop hiba")
        self.megbizasok.append(req)


def test_crypto_market_gtc(monkeypatch):
    import sys
    import types
    # a MarketOrderRequest/enum-ok importja futásidőben történik
    reqs = sys.modules.setdefault("alpaca.trading.requests", types.ModuleType("alpaca.trading.requests"))
    reqs.MarketOrderRequest = lambda **k: types.SimpleNamespace(**k)
    reqs.StopOrderRequest = lambda **k: types.SimpleNamespace(**k)
    en = sys.modules.setdefault("alpaca.trading.enums", types.ModuleType("alpaca.trading.enums"))
    en.OrderSide = types.SimpleNamespace(BUY="buy", SELL="sell")
    en.TimeInForce = types.SimpleNamespace(GTC="gtc", IOC="ioc")

    t = FakeTrading()
    assert cr.submit_crypto_market(t, "BTC/USD", 0.0123) is True
    o = t.megbizasok[0]
    assert o.side == "buy" and o.time_in_force == "gtc" and o.qty == 0.0123


def test_crypto_stop_hiba_eseten_false(monkeypatch):
    import sys
    import types
    reqs = sys.modules.setdefault("alpaca.trading.requests", types.ModuleType("alpaca.trading.requests"))
    reqs.StopOrderRequest = lambda **k: types.SimpleNamespace(**k)
    en = sys.modules.setdefault("alpaca.trading.enums", types.ModuleType("alpaca.trading.enums"))
    en.OrderSide = types.SimpleNamespace(BUY="buy", SELL="sell")
    en.TimeInForce = types.SimpleNamespace(GTC="gtc")

    t = FakeTrading(dob_stop=True)
    assert cr.submit_crypto_stop(t, "BTC/USD", 0.01, 95000) is False
    t2 = FakeTrading(dob_stop=False)
    assert cr.submit_crypto_stop(t2, "BTC/USD", 0.01, 95000) is True
    assert t2.megbizasok[0].side == "sell"     # a védő stop ELADÁS
