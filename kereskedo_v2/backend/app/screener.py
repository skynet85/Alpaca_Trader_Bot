"""
screener.py — a nap legaktívabb papírjai, MEGSZŰRVE (a v1 broker_info megfelelője).

A nyers „most actives" lista tele lehet olyan papírral, amit a bot nem tud
kereskedni (illikvid mikrocap, penny stock). A jelöltszűrőn (core.jeloltek)
áteresztve marad a használható rész.

Két megvalósítás:
  MockScreener  : szintetikus, de reális legaktívabb-lista (nagy forgalmú nevek
                  + pár kiszűrendő mikrocap), hogy a szűrő munkája látható legyen.
  AlpacaScreener: valódi ScreenerClient.get_most_actives (élesben).
"""

import core.jeloltek as jlt


# reális minta: nagy forgalmú nevek + két illikvid, amit a szűrőnek ki kell dobnia
_MOCK_ACTIVES = [
    {"symbol": "NVDA", "ar": 213.0, "volumen": 45_000_000, "atr_pct": 0.6},
    {"symbol": "TSLA", "ar": 375.0, "volumen": 38_000_000, "atr_pct": 0.9},
    {"symbol": "AAPL", "ar": 324.0, "volumen": 30_000_000, "atr_pct": 0.4},
    {"symbol": "AMD", "ar": 558.0, "volumen": 22_000_000, "atr_pct": 0.9},
    {"symbol": "SMCI", "ar": 31.0, "volumen": 18_000_000, "atr_pct": 2.0},
    {"symbol": "INTC", "ar": 104.0, "volumen": 25_000_000, "atr_pct": 0.5},
    {"symbol": "INLF", "ar": 4.5, "volumen": 3_700_000, "atr_pct": 13.6},   # kiesik
    {"symbol": "ZCMD", "ar": 3.9, "volumen": 11_000_000, "atr_pct": 33.4},  # kiesik
]


class Screener:
    def jeloltek(self, params) -> tuple[list[str], list[dict]]:
        raise NotImplementedError


class MockScreener(Screener):
    def jeloltek(self, params) -> tuple[list[str], list[dict]]:
        at, reszletek = [], []
        for a in _MOCK_ACTIVES:
            atr = a["ar"] * a["atr_pct"] / 100.0
            metr = jlt.metrikak(a["symbol"], a["ar"], volumen=a["volumen"], atr=atr)
            kuszob = jlt.Kuszobok(min_bar_forgalom=params.min_forgalom_m * 1e6,
                                  max_atr_pct=params.max_atr_pct, min_ar=params.min_ar)
            ok, indok = jlt.megfelel(metr, kuszob)
            reszletek.append({"symbol": a["symbol"], "ar": a["ar"],
                              "forgalom_m": round(a["ar"] * a["volumen"] / 1e6, 1),
                              "atengedve": ok, "indok": indok})
            if ok:
                at.append(a["symbol"])
        return at, reszletek


class AlpacaScreener(Screener):
    def __init__(self, api_key: str, secret_key: str) -> None:
        self._api_key, self._secret_key = api_key, secret_key

    def jeloltek(self, params) -> tuple[list[str], list[dict]]:
        try:
            from alpaca.data.historical.screener import ScreenerClient
            from alpaca.data.requests import MostActivesRequest
            kliens = ScreenerClient(api_key=self._api_key, secret_key=self._secret_key)
            valasz = kliens.get_most_actives(MostActivesRequest(by="trades", top=40))
            nyers = [{"symbol": a.symbol, "volumen": float(a.volume)}
                     for a in valasz.most_actives]
        except Exception:
            return [], []
        # ár + ATR nélkül itt csak durva szűrés; a részletes szűrés az elemzési
        # ciklusban történik (ott van bar és ATR). Itt a nevet adjuk vissza.
        at = [a["symbol"] for a in nyers][: max(1, int(params.max_parhuzamos_pozicio) * 4)]
        reszletek = [{"symbol": a["symbol"], "ar": None, "forgalom_m": None,
                      "atengedve": True, "indok": ""} for a in nyers]
        return at, reszletek


def screener_gyar(settings) -> Screener:
    mod = getattr(settings, "trading_mode", "mock")
    if mod in ("paper", "live") and settings.alpaca_api_key and settings.alpaca_secret_key:
        return AlpacaScreener(settings.alpaca_api_key, settings.alpaca_secret_key)
    return MockScreener()
