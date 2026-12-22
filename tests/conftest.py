# tests/conftest.py
# Közös teszt-beállítás: a projekt gyökere legyen importálható, és az alpaca/config
# függőségeket helyettesítsük, hogy a tesztek hálózat és API-kulcs nélkül fussanak.

import os
import sys
import types

import numpy as np
import pandas as pd
import pytest

GYOKER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if GYOKER not in sys.path:
    sys.path.insert(0, GYOKER)
# A kutatási modulok (backtest-változatok, szimulátor, compare...) külön mappában vannak
KUTATAS = os.path.join(GYOKER, "kutatas")
if KUTATAS not in sys.path:
    sys.path.insert(1, KUTATAS)
# A tesztek közös segédfüggvényei egymásból is importálhatók
TESZTEK = os.path.dirname(os.path.abspath(__file__))
if TESZTEK not in sys.path:
    sys.path.append(TESZTEK)


def _stubok():
    """Alpaca SDK és config helyettesítése, hogy a modulok importálhatók legyenek."""
    for mod in ["alpaca", "alpaca.data", "alpaca.data.historical",
                "alpaca.data.requests", "alpaca.data.timeframe",
                "alpaca.trading", "alpaca.trading.client",
                "alpaca.trading.requests", "alpaca.trading.enums"]:
        sys.modules.setdefault(mod, types.ModuleType(mod))
    sys.modules["alpaca.data.historical"].StockHistoricalDataClient = object
    sys.modules["alpaca.data.requests"].StockBarsRequest = object

    # trading oldal — a broker_info a GetCalendarRequest-et FUTÁSIDŐBEN importálja
    class _Kerés:
        def __init__(self, *a, **k):
            self.__dict__.update(k)

    for nev in ["MarketOrderRequest", "TakeProfitRequest", "StopLossRequest",
                "GetOrdersRequest", "ReplaceOrderRequest", "TrailingStopOrderRequest",
                "GetCalendarRequest"]:
        setattr(sys.modules["alpaca.trading.requests"], nev, _Kerés)
    sys.modules["alpaca.trading.client"].TradingClient = object
    for nev in ["OrderSide", "TimeInForce", "OrderClass", "QueryOrderStatus"]:
        setattr(sys.modules["alpaca.trading.enums"], nev,
                types.SimpleNamespace(BUY="buy", SELL="sell", DAY="day",
                                      BRACKET="bracket", OPEN="open", ALL="all",
                                      CLOSED="closed"))

    class TimeFrame:
        Day, Hour, Minute = "d", "h", "m"
        def __init__(self, *a, **k): pass

    sys.modules["alpaca.data.timeframe"].TimeFrame = TimeFrame
    sys.modules["alpaca.data.timeframe"].TimeFrameUnit = types.SimpleNamespace(Minute="Min")

    if "config" not in sys.modules:
        cfg = types.ModuleType("config")
        cfg.ALPACA_API_KEY = "teszt"
        cfg.ALPACA_SECRET_KEY = "teszt"
        cfg.FRED_API_KEY = ""
        cfg.FINNHUB_API_KEY = ""
        cfg.MAX_POSITION_PCT = 10.0
        cfg.STOP_LOSS_PCT = 2.0
        cfg.TAKE_PROFIT_PCT = 4.0
        cfg.LM_STUDIO_BASE_URL = "http://localhost:1234/v1"
        cfg.LM_STUDIO_API_KEY = "teszt"
        cfg.AGENTS = {}
        cfg.TELEGRAM_BOT_TOKEN = ""
        cfg.TELEGRAM_CHAT_ID = ""
        cfg.SMTP_HOST = ""
        cfg.SMTP_PORT = "587"
        cfg.SMTP_USER = ""
        cfg.SMTP_PASS = ""
        cfg.SMTP_TO = ""
        sys.modules["config"] = cfg


_stubok()


@pytest.fixture
def ohlcv():
    """Determinisztikus, emelkedő trendű OHLCV minta (elég hosszú az SMA200-hoz)."""
    rng = np.random.default_rng(7)
    n = 1500
    close = np.linspace(100, 160, n) + np.cumsum(rng.standard_normal(n)) * 0.8
    return pd.DataFrame({
        "timestamp": pd.date_range("2026-01-05 14:00", periods=n, freq="h", tz="UTC"),
        "open": close,
        "high": close + np.abs(rng.standard_normal(n)) * 0.5,
        "low": close - np.abs(rng.standard_normal(n)) * 0.5,
        "close": close,
        "volume": rng.integers(1000, 5000, n).astype(float),
    })


@pytest.fixture
def ideiglenes_logdir(tmp_path, monkeypatch):
    """A naplózó ideiglenes mappába írjon, ne a valós logs/-ba."""
    import trade_logger
    monkeypatch.setattr(trade_logger, "LOG_DIR", str(tmp_path))
    return tmp_path
