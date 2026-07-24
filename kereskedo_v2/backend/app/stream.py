"""
stream.py — valós idejű megbízás-stream (a v1 trade_stream.py megfelelője).

ÉLESBEN: az Alpaca TradingStream (`trade_updates`) WebSocketjére csatlakozik egy
háttérszálon, és minden fill/részleges fill/elutasítás eseményt továbbít a
hubra (WS 'napló'), így a felület a bróker VALÓDI visszaigazolásait látja.

MOCKBAN: nincs mit streamelni — a fill-ek szinkronok (a MockBroker azonnal
könyvel), és a motor már közzéteszi az 'ügylet'/'jelzés' eseményeket. Ezért a
mock-stream egy no-op, informatív állapottal.

A szálból a hubra biztonságosan az esemény-loopon keresztül teszünk közzé
(run_coroutine_threadsafe), hogy ne ütközzön az aszinkron kóddal.
"""

import asyncio
import threading


class TradeStream:
    def indit(self, loop) -> None: ...
    def leallit(self) -> None: ...
    def allapot(self) -> str: return "—"


class MockStream(TradeStream):
    def allapot(self) -> str:
        return "mock — a fill-ek szinkronok, külön stream nem szükséges"


class AlpacaTradeStream(TradeStream):
    def __init__(self, api_key: str, secret_key: str, paper: bool, hub) -> None:
        self._api_key, self._secret_key, self._paper = api_key, secret_key, paper
        self._hub = hub
        self._stream = None
        self._szal: threading.Thread | None = None
        self._loop = None
        self._fut = False

    def indit(self, loop) -> None:
        if self._fut:
            return
        self._loop = loop
        self._fut = True
        self._szal = threading.Thread(target=self._fut_futtat, daemon=True)
        self._szal.start()

    def _fut_futtat(self) -> None:
        try:
            from alpaca.trading.stream import TradingStream
            self._stream = TradingStream(self._api_key, self._secret_key, paper=self._paper)

            async def kezel(adat):
                esemeny = getattr(adat, "event", "")
                rendeles = getattr(adat, "order", None)
                symbol = getattr(rendeles, "symbol", "?")
                self._push("info", f"📡 {symbol}: {esemeny}")

            self._stream.subscribe_trade_updates(kezel)
            self._stream.run()             # blokkol a szálon a leállításig
        except Exception as e:
            self._push("warn", f"trade-stream nem elérhető: {e}")

    def _push(self, szint: str, szoveg: str) -> None:
        if not self._loop:
            return
        try:
            asyncio.run_coroutine_threadsafe(
                self._hub.kozzetesz("napló", {"szint": szint, "szoveg": szoveg}),
                self._loop)
        except Exception:
            pass

    def leallit(self) -> None:
        self._fut = False
        try:
            if self._stream:
                self._stream.stop()
        except Exception:
            pass

    def allapot(self) -> str:
        return "él" if self._fut else "áll"


def stream_gyar(settings, hub) -> TradeStream:
    mod = getattr(settings, "trading_mode", "mock")
    if mod in ("paper", "live") and settings.alpaca_api_key and settings.alpaca_secret_key:
        return AlpacaTradeStream(settings.alpaca_api_key, settings.alpaca_secret_key,
                                 paper=(mod == "paper"), hub=hub)
    return MockStream()
