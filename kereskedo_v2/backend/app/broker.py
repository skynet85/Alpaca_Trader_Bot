"""
broker.py — az EGYETLEN hely az egész rendszerben, ahol az Alpaca API él.

Absztrakt bróker-felület (Broker), két megvalósítással:
  MockBroker  : teljes belső könyvelés — megbízás-beküldés (részvény bracket,
                kriptó market+stop), pozíció-nyitás, stop-csere, zárás, és a
                következő ciklusban a fill / stop-out / cél-elérés szimulációja.
                Így a motor teljes végrehajtási és pozíciókezelési lánca valósan
                fut Alpaca nélkül is.
  AlpacaBroker: valódi paper/live kapcsolat, a v1 execution/orders logikájával.

A motor csak ezeket a metódusokat hívja, és nem tudja, melyik van mögötte.
Az élesítéshez elég a trading_mode átállítása.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional


@dataclass
class Szamla:
    portfolio_ertek: float
    vasarloero: float
    napi_pl: float = 0.0


@dataclass
class BrokerPozicio:
    symbol: str
    qty: float                    # előjeles: + long, - short
    belepes_ar: float
    jelenlegi_ar: float
    is_crypto: bool = False


@dataclass
class Megbizas:
    symbol: str
    oldal: str                    # 'buy' / 'sell'
    qty: float
    tipus: str                    # 'market' / 'limit' / 'stop'
    limit_ar: Optional[float] = None
    stop_ar: Optional[float] = None
    cel_ar: Optional[float] = None
    is_crypto: bool = False


@dataclass
class Zaras:
    symbol: str
    qty: float
    belepes_ar: float
    kilepes_ar: float
    pl: float
    ok: str
    ido: datetime


class Broker:
    def elerheto(self) -> bool: raise NotImplementedError
    def szamla(self) -> Szamla: raise NotImplementedError
    def poziciok(self) -> list[BrokerPozicio]: raise NotImplementedError
    def van_stop(self, symbol: str) -> bool: raise NotImplementedError
    def van_pozicio(self, symbol: str) -> bool:
        return any(p.symbol == symbol for p in self.poziciok())
    def belepes(self, m: Megbizas) -> tuple[bool, str]: raise NotImplementedError
    def stop_csere(self, symbol: str, uj_stop: float) -> tuple[bool, str]: raise NotImplementedError
    def stop_potlas(self, symbol: str, stop_ar: float) -> tuple[bool, str]: raise NotImplementedError
    def zar(self, symbol: str, ok: str = "kézi") -> tuple[bool, str]: raise NotImplementedError


# ===========================================================================
# MOCK bróker — teljes belső könyvelés + fill-szimuláció
# ===========================================================================
class MockBroker(Broker):
    def __init__(self, market, kezdo_toke: float = 100_000.0) -> None:
        self._market = market
        self._kezdo_toke = kezdo_toke
        self._keszpenz = kezdo_toke
        self._poz: dict[str, BrokerPozicio] = {}
        self._stopok: dict[str, float] = {}
        self._kezdo_stop: dict[str, float] = {}   # a belépéskori stop — az R alapja
        self._celok: dict[str, float] = {}
        self._zarasok: list[Zaras] = []
        self._nonce = 0

    # a motor minden ciklus elején beállítja az aktuális magot (árakhoz)
    def nonce(self, n: int) -> None:
        self._nonce = n

    def _ar(self, symbol: str) -> float:
        p = self._poz.get(symbol)
        try:
            return self._market.utolso_ar(symbol, nonce=self._nonce)
        except Exception:
            return p.jelenlegi_ar if p else 0.0

    def elerheto(self) -> bool:
        return True

    def szamla(self) -> Szamla:
        lebego = sum((self._ar(s) - p.belepes_ar) * p.qty for s, p in self._poz.items())
        ertek = self._keszpenz + sum(abs(p.qty) * p.belepes_ar for p in self._poz.values()) + lebego
        return Szamla(portfolio_ertek=round(ertek, 2),
                      vasarloero=round(self._keszpenz * 3.7, 2),
                      napi_pl=round(ertek - self._kezdo_toke, 2))

    def poziciok(self) -> list[BrokerPozicio]:
        ki = []
        for s, p in self._poz.items():
            p.jelenlegi_ar = self._ar(s)
            ki.append(p)
        return ki

    def van_stop(self, symbol: str) -> bool:
        return symbol in self._stopok

    def belepes(self, m: Megbizas) -> tuple[bool, str]:
        if m.symbol in self._poz:
            return False, "már van nyitott pozíció"
        ar = m.limit_ar or self._ar(m.symbol) or 0.0
        if ar <= 0:
            return False, "nincs érvényes ár"
        elojel = 1 if m.oldal == "buy" else -1
        self._poz[m.symbol] = BrokerPozicio(
            symbol=m.symbol, qty=elojel * abs(m.qty),
            belepes_ar=ar, jelenlegi_ar=ar, is_crypto=m.is_crypto)
        self._keszpenz -= abs(m.qty) * ar
        if m.stop_ar:
            self._stopok[m.symbol] = m.stop_ar
            self._kezdo_stop[m.symbol] = m.stop_ar
        if m.cel_ar:
            self._celok[m.symbol] = m.cel_ar
        return True, f"betöltve {abs(m.qty):g} @ {ar:.4f}"

    def stop_csere(self, symbol: str, uj_stop: float) -> tuple[bool, str]:
        if symbol not in self._poz:
            return False, "nincs pozíció"
        self._stopok[symbol] = uj_stop
        return True, f"stop -> {uj_stop}"

    def stop_potlas(self, symbol: str, stop_ar: float) -> tuple[bool, str]:
        if symbol not in self._poz:
            return False, "nincs pozíció"
        self._stopok[symbol] = stop_ar
        return True, f"stop pótolva {stop_ar}"

    def zar(self, symbol: str, ok: str = "kézi") -> tuple[bool, str]:
        p = self._poz.pop(symbol, None)
        if p is None:
            return False, "nincs pozíció"
        ar = self._ar(symbol)
        pl = (ar - p.belepes_ar) * p.qty
        self._keszpenz += abs(p.qty) * p.belepes_ar + pl
        self._stopok.pop(symbol, None)
        self._kezdo_stop.pop(symbol, None)
        self._celok.pop(symbol, None)
        self._zarasok.append(Zaras(symbol, p.qty, p.belepes_ar, ar, round(pl, 2),
                                   ok, datetime.now(timezone.utc)))
        return True, f"zárva @ {ar:.4f} ({pl:+.2f})"

    # ---- a motor minden ciklusban meghívja: stop/cél kiütés szimulációja ----
    def kiertekel(self) -> list[Zaras]:
        """A nyitott pozíciók árát frissíti, és zárja azokat, amelyek elérték a
        stopot vagy a célt. Visszaadja az ebben a ciklusban zárt pozíciókat."""
        friss = []
        for symbol in list(self._poz.keys()):
            p = self._poz[symbol]
            ar = self._ar(symbol)
            stop, cel = self._stopok.get(symbol), self._celok.get(symbol)
            long = p.qty > 0
            if stop is not None and ((long and ar <= stop) or (not long and ar >= stop)):
                ok, _ = self.zar(symbol, ok="stop kiütés")
                friss.append(self._zarasok[-1])
            elif cel is not None and ((long and ar >= cel) or (not long and ar <= cel)):
                self.zar(symbol, ok="cél elérve")
                friss.append(self._zarasok[-1])
        return friss

    def uj_zarasok(self) -> list[Zaras]:
        return self._zarasok


# ===========================================================================
# ÉLŐ bróker — Alpaca (paper vagy live)
# ===========================================================================
class AlpacaBroker(Broker):
    def __init__(self, api_key: str, secret_key: str, paper: bool = True) -> None:
        from alpaca.trading.client import TradingClient
        self._client = TradingClient(api_key=api_key, secret_key=secret_key, paper=paper)
        self._api_key, self._secret_key = api_key, secret_key

    def elerheto(self) -> bool:
        try:
            self._client.get_account(); return True
        except Exception:
            return False

    def szamla(self) -> Szamla:
        a = self._client.get_account()
        return Szamla(float(a.portfolio_value), float(a.buying_power),
                      float(a.equity) - float(a.last_equity))

    def poziciok(self) -> list[BrokerPozicio]:
        ki = []
        for p in self._client.get_all_positions():
            ki.append(BrokerPozicio(p.symbol, float(p.qty), float(p.avg_entry_price),
                                    float(p.current_price), "/" in p.symbol))
        return ki

    def _elo_megbizasok(self, symbol: str):
        from alpaca.trading.requests import GetOrdersRequest
        from alpaca.trading.enums import QueryOrderStatus
        import core.orders as ordr
        probak = [GetOrdersRequest(status=QueryOrderStatus.OPEN, symbols=[symbol], nested=True),
                  GetOrdersRequest(status=QueryOrderStatus.ALL, symbols=[symbol], nested=True, limit=50)]
        return ordr.elo_megbizasok(self._client, probak)

    def van_stop(self, symbol: str) -> bool:
        import core.orders as ordr
        return ordr.valassz_stop(self._elo_megbizasok(symbol)) is not None

    def belepes(self, m: Megbizas) -> tuple[bool, str]:
        from alpaca.trading.requests import (MarketOrderRequest, LimitOrderRequest,
                                             StopOrderRequest, TakeProfitRequest, StopLossRequest)
        from alpaca.trading.enums import OrderSide, TimeInForce, OrderClass
        oldal = OrderSide.BUY if m.oldal == "buy" else OrderSide.SELL
        try:
            if m.is_crypto:
                self._client.submit_order(MarketOrderRequest(
                    symbol=m.symbol, qty=abs(m.qty), side=oldal, time_in_force=TimeInForce.GTC))
                if m.stop_ar:
                    self._client.submit_order(StopOrderRequest(
                        symbol=m.symbol, qty=abs(m.qty), side=OrderSide.SELL,
                        time_in_force=TimeInForce.GTC, stop_price=m.stop_ar))
            else:
                kozos = dict(symbol=m.symbol, qty=abs(m.qty), side=oldal,
                             time_in_force=TimeInForce.GTC, order_class=OrderClass.BRACKET,   # GTC: a stop éjszaka is éljen (2026-08-26, TSLA)
                             take_profit=TakeProfitRequest(limit_price=m.cel_ar) if m.cel_ar else None,
                             stop_loss=StopLossRequest(stop_price=m.stop_ar) if m.stop_ar else None)
                req = (LimitOrderRequest(limit_price=m.limit_ar, **kozos) if m.limit_ar
                       else MarketOrderRequest(**kozos))
                self._client.submit_order(req)
            return True, "beküldve"
        except Exception as e:
            return False, str(e)

    def stop_csere(self, symbol: str, uj_stop: float) -> tuple[bool, str]:
        from alpaca.trading.requests import ReplaceOrderRequest
        import core.orders as ordr
        s = ordr.valassz_stop(self._elo_megbizasok(symbol))
        if s is None:
            return False, "nincs stop megbízás"
        try:
            self._client.replace_order_by_id(s.id, ReplaceOrderRequest(stop_price=uj_stop))
            return True, f"stop -> {uj_stop}"
        except Exception as e:
            return False, str(e)

    def stop_potlas(self, symbol: str, stop_ar: float) -> tuple[bool, str]:
        from alpaca.trading.requests import StopOrderRequest
        from alpaca.trading.enums import OrderSide, TimeInForce
        import core.orders as ordr
        poz = next((p for p in self.poziciok() if p.symbol == symbol), None)
        if poz is None:
            # NEM védtelenség: nincs mit védeni. (Az app.py-val azonos szemantika —
            # ott a NEM_VEDTELEN_ELOTAG jelöli ugyanezt.)
            return False, "[NEM-VÉDTELEN] nincs pozíció — nincs teendő"
        ok, indok = ordr.stop_ellenorzes(poz.qty, poz.jelenlegi_ar, stop_ar)
        if not ok:
            return False, indok
        pp = ordr.stop_parameterek(symbol, poz.qty, stop_ar, crypto="/" in symbol)
        try:
            self._client.submit_order(StopOrderRequest(
                symbol=pp["symbol"], qty=pp["qty"],
                side=OrderSide.SELL if pp["oldal"] == "sell" else OrderSide.BUY,
                time_in_force=TimeInForce.GTC if pp["time_in_force"] == "gtc" else TimeInForce.DAY,
                stop_price=pp["stop_price"]))
            return True, f"stop pótolva {pp['stop_price']}"
        except Exception as e:
            return False, str(e)

    def zar(self, symbol: str, ok: str = "kézi") -> tuple[bool, str]:
        try:
            self._client.close_position(symbol)
            return True, "zárás beküldve"
        except Exception as e:
            return False, str(e)


def broker_gyar(settings, market) -> Broker:
    """A trading_mode alapján a megfelelő brókert adja vissza.
    paper/live esetén, ha az Alpaca nem elérhető, biztonságosan mockra esünk."""
    mod = getattr(settings, "trading_mode", "mock")
    if mod in ("paper", "live") and settings.alpaca_api_key and settings.alpaca_secret_key:
        try:
            b = AlpacaBroker(settings.alpaca_api_key, settings.alpaca_secret_key,
                             paper=(mod == "paper"))
            if b.elerheto():
                return b
        except Exception:
            pass
    return MockBroker(market)
