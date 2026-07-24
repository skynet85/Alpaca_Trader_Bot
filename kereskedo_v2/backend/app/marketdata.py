"""
marketdata.py — a gyertyaadat (OHLCV) forrása a motor számára.

A core.strategy.add_indicators bemenete egy 'timestamp, open, high, low,
close, volume' DataFrame; a kimenet ugyanez + az indikátorok. Az SMA200 miatt
legalább ~200 lezárt gyertya kell, plusz bemelegítés — ezért 300-at adunk.

Két megvalósítás:
  MockData   : determinisztikus, de élethű véletlen-bolyongás. Így a motor a
               VALÓDI indikátor- és pipeline-logikát futtatja szintetikus
               adaton — a teljes lánc tesztelhető Alpaca nélkül.
  AlpacaData : valódi historikus gyertyák (az alpaca csomagot lustán importálja).
"""

import math
import random
from datetime import datetime, timedelta, timezone

import pandas as pd


GYERTYA_DB = 300                 # elég az SMA200-hoz + bemelegítés


class MarketData:
    def bars(self, symbol: str, gyertya_perc: int = 60) -> pd.DataFrame:
        raise NotImplementedError


# ===========================================================================
# MOCK — szintetikus OHLCV
# ===========================================================================
class MockData(MarketData):
    """
    Két, SZÁNDÉKOSAN szétválasztott dolog:

      - Történeti gyertyák (bars): papíronként determinisztikus, enyhén trendelő
        véletlen-bolyongás az indikátorokhoz és a jelöltszűréshez. A nonce a
        vég felé kissé formálja a szériát, hogy legyen jel-változatosság.
      - Élő ár (utolso_ar): egy KÜLÖN, simán léptetett ár papíronként. A lep()
        hívásra kis lépést tesz — így a nyitott pozíciók ciklusról ciklusra
        REÁLISAN értékelődnek, nem ugranak 10-20%-ot (ami a korábbi, ciklusonként
        újrageneráló változat hibája volt: −$14 000 hamis napi P/L).
    """

    _alap_ar = {
        "QQQ": 705.0, "NVDA": 213.0, "AMD": 558.0, "SMCI": 31.0,
        "TSLA": 375.0, "AAPL": 324.0, "MSFT": 389.0, "SPY": 640.0,
        "INLF": 4.5, "ZCMD": 3.9,
        "BTC/USD": 65600.0, "ETH/USD": 1919.0, "SOL/USD": 77.0, "ADA/USD": 0.17,
    }

    def __init__(self) -> None:
        self._elo: dict[str, float] = {}
        self._lepteto = random.Random(1234)

    def lep(self) -> None:
        """Az élő árakat egy kis lépéssel előremozdítja (ciklusonként egyszer)."""
        for s, ar in list(self._elo.items()):
            self._elo[s] = max(0.0001, ar * (1 + self._lepteto.gauss(0, 1) * 0.004))

    def utolso_ar(self, symbol: str, nonce: int = 0) -> float:
        if symbol not in self._elo:
            self._elo[symbol] = self._alap_ar.get(symbol, 100.0)
        return self._elo[symbol]

    def bars(self, symbol: str, gyertya_perc: int = 60, nonce: int = 0) -> pd.DataFrame:
        # A nonce (ciklusszám) folytán ciklusonként kissé más a széria, így a
        # dashboard IDŐBEN is él, és más-más papír ad jelzést. nonce=0 -> tesztben
        # determinisztikus.
        rng = random.Random((hash(symbol) & 0xFFFFFFFF) ^ (nonce * 2654435761 & 0xFFFFFFFF))
        ar = self._alap_ar.get(symbol, 100.0)
        trend = rng.choice([-1, 1]) * rng.uniform(0.0002, 0.0009)
        vol = rng.uniform(0.006, 0.014)
        kripto = "/" in symbol

        most = datetime.now(timezone.utc)
        sorok = []
        p = ar * (1 - trend * GYERTYA_DB)
        # Közelmúltbeli, HATÁROZOTT trendforduló az utolsó ~18 gyertyán, csökkentett
        # zajjal: ettől a MACD megbízhatóan kereszteződik a széria vége felé, így a
        # VALÓDI score_entry kiváltódik. A döntést a pipeline hozza — ez csak
        # életszerűvé formálja a bemenetet, nem hamisítja a jelzést.
        fordulo = GYERTYA_DB - rng.randint(12, 20)
        uj_trend = -1 if trend > 0 else 1
        for i in range(GYERTYA_DB):
            if i < fordulo:
                drift = trend + rng.gauss(0, 1) * vol
            else:
                drift = uj_trend * rng.uniform(0.003, 0.006) + rng.gauss(0, 1) * vol * 0.4
            nyit = p
            zar = max(0.0001, p * (1 + drift))
            magas = max(nyit, zar) * (1 + abs(rng.gauss(0, 1)) * vol * 0.4)
            alacsony = min(nyit, zar) * (1 - abs(rng.gauss(0, 1)) * vol * 0.4)
            alap_volumen = 5_000_000 if not kripto else 800
            volumen = alap_volumen * rng.uniform(0.6, 1.6)
            ts = most - timedelta(minutes=gyertya_perc * (GYERTYA_DB - i))
            sorok.append({"timestamp": ts, "open": nyit, "high": magas,
                          "low": alacsony, "close": zar, "volume": round(volumen, 2)})
            p = zar
        df = pd.DataFrame(sorok)
        # A történeti széria utolsó záróárát az ÉLŐ árra horgonyozzuk (konstans
        # szorzóval, ami a százalékos alakot — ATR%, SMA-arányok — megőrzi). Így a
        # belépési ár (élő) és a bar-záróárból számolt stop/cél egy szinten van.
        elo = self.utolso_ar(symbol, nonce=nonce)
        faktor = elo / df.iloc[-1]["close"] if df.iloc[-1]["close"] else 1.0
        for oszlop in ("open", "high", "low", "close"):
            df[oszlop] = (df[oszlop] * faktor).round(6)
        return df


# ===========================================================================
# ALPACA — valódi gyertyák
# ===========================================================================
class AlpacaData(MarketData):
    def __init__(self, api_key: str, secret_key: str) -> None:
        self._api_key, self._secret_key = api_key, secret_key

    def bars(self, symbol: str, gyertya_perc: int = 60) -> pd.DataFrame:
        from alpaca.data.timeframe import TimeFrame, TimeFrameUnit
        napok = max(30, math.ceil(GYERTYA_DB * gyertya_perc / (60 * 6.5)) + 10)
        start = datetime.now(timezone.utc) - timedelta(days=napok)
        tf = (TimeFrame.Hour if gyertya_perc == 60
              else TimeFrame(gyertya_perc, TimeFrameUnit.Minute))
        if "/" in symbol:
            from alpaca.data.historical.crypto import CryptoHistoricalDataClient
            from alpaca.data.requests import CryptoBarsRequest
            k = CryptoHistoricalDataClient(api_key=self._api_key, secret_key=self._secret_key)
            df = k.get_crypto_bars(CryptoBarsRequest(
                symbol_or_symbols=symbol, timeframe=tf, start=start)).df
        else:
            from alpaca.data.historical import StockHistoricalDataClient
            from alpaca.data.requests import StockBarsRequest
            k = StockHistoricalDataClient(api_key=self._api_key, secret_key=self._secret_key)
            df = k.get_stock_bars(StockBarsRequest(
                symbol_or_symbols=symbol, timeframe=tf, start=start)).df
        if df is None or df.empty:
            return pd.DataFrame()
        return df.reset_index().rename(columns={"timestamp": "timestamp"})[
            ["timestamp", "open", "high", "low", "close", "volume"]]


def data_gyar(settings) -> MarketData:
    mod = getattr(settings, "trading_mode", "mock")
    if mod in ("paper", "live") and settings.alpaca_api_key and settings.alpaca_secret_key:
        try:
            return AlpacaData(settings.alpaca_api_key, settings.alpaca_secret_key)
        except Exception:
            pass
    return MockData()
