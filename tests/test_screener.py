# tests/test_screener.py
"""A screener (legaktívabbak / mozgatók) tesztjei.

A nyers "most actives" lista tele lehet olyan papírral, amit a bot nem tud
kereskedni: nem kereskedhető, nem shortolható. A szűrés teszi használhatóvá.
"""

import sys
import types

import pytest

import broker_info as binfo


class FakeAktiv:
    def __init__(self, symbol, volume=1e6, trade_count=5e4):
        self.symbol, self.volume, self.trade_count = symbol, volume, trade_count


class FakeValasz:
    def __init__(self, lista):
        self.most_actives = lista


class FakeScreener:
    def __init__(self, lista=None, dob=False):
        self._lista, self._dob = lista, dob
        self.hivasok = 0

    def get_most_actives(self, keres):
        self.hivasok += 1
        if self._dob:
            raise RuntimeError("screener hiba")
        return FakeValasz(self._lista or [])


class FakeAsset:
    def __init__(self, tradable=True, shortable=True, easy_to_borrow=True):
        self.tradable, self.shortable, self.easy_to_borrow = tradable, shortable, easy_to_borrow
        self.fractionable = self.marginable = True


class FakeTrading:
    def __init__(self, terkep=None):
        self._terkep = terkep or {}

    def get_asset(self, symbol):
        return self._terkep.get(symbol, FakeAsset())


@pytest.fixture(autouse=True)
def tiszta(monkeypatch):
    binfo._cache.clear()
    yield
    binfo._cache.clear()


def _screener_stub(monkeypatch, screener):
    monkeypatch.setattr(binfo, "_screener_client", lambda a, b: screener)
    # a MostActivesRequest import futásidőben történik
    modul = sys.modules.setdefault("alpaca.data.requests", types.ModuleType("alpaca.data.requests"))
    if not hasattr(modul, "MostActivesRequest"):
        modul.MostActivesRequest = lambda **k: types.SimpleNamespace(**k)


# ------------------------------------------------------------ legaktívabbak
def test_legaktivabbak_lekerdezes(monkeypatch):
    sc = FakeScreener([FakeAktiv("AAPL"), FakeAktiv("TSLA")])
    _screener_stub(monkeypatch, sc)
    lista = binfo.legaktivabbak("k", "s", top=2)
    assert [a["symbol"] for a in lista] == ["AAPL", "TSLA"]
    assert lista[0]["trade_count"] == 5e4


def test_legaktivabbak_cache(monkeypatch):
    sc = FakeScreener([FakeAktiv("AAPL")])
    _screener_stub(monkeypatch, sc)
    binfo.legaktivabbak("k", "s", top=5)
    binfo.legaktivabbak("k", "s", top=5)
    assert sc.hivasok == 1


def test_legaktivabbak_hiba_eseten_ures(monkeypatch):
    _screener_stub(monkeypatch, FakeScreener(dob=True))
    assert binfo.legaktivabbak("k", "s") == []


# ------------------------------------------------------------- szűrt jelöltek
def test_nem_kereskedheto_kiszurve(monkeypatch):
    _screener_stub(monkeypatch, FakeScreener([FakeAktiv("JO"), FakeAktiv("ROSSZ")]))
    trading = FakeTrading({"ROSSZ": FakeAsset(tradable=False)})
    symbols, _, _el = binfo.screener_jeloltek("k", "s", trading, top=5)
    assert symbols == ["JO"]


def test_csak_shortolhato_szuro(monkeypatch):
    _screener_stub(monkeypatch, FakeScreener([FakeAktiv("SHORTOS"), FakeAktiv("NEMSHORT")]))
    trading = FakeTrading({"NEMSHORT": FakeAsset(shortable=False)})
    symbols, _, _el = binfo.screener_jeloltek("k", "s", trading, top=5, csak_shortolhato=True)
    assert symbols == ["SHORTOS"]


def test_hard_to_borrow_kiszurve_short_modban(monkeypatch):
    _screener_stub(monkeypatch, FakeScreener([FakeAktiv("A"), FakeAktiv("B")]))
    trading = FakeTrading({"B": FakeAsset(shortable=True, easy_to_borrow=False)})
    symbols, _, _el = binfo.screener_jeloltek("k", "s", trading, top=5, csak_shortolhato=True)
    assert symbols == ["A"]


def test_kizart_szimbolumok(monkeypatch):
    _screener_stub(monkeypatch, FakeScreener([FakeAktiv("QQQ"), FakeAktiv("AAPL")]))
    symbols, _, _el = binfo.screener_jeloltek("k", "s", FakeTrading(), top=5, kizart=["QQQ"])
    assert symbols == ["AAPL"]


def test_top_korlat_betartva(monkeypatch):
    _screener_stub(monkeypatch, FakeScreener([FakeAktiv(f"S{i}") for i in range(20)]))
    symbols, _, _el = binfo.screener_jeloltek("k", "s", FakeTrading(), top=3)
    assert len(symbols) == 3


def test_trading_client_nelkul_is_mukodik(monkeypatch):
    """Ha nincs bróker-kliens, ne szűrjön — csak adja vissza a listát."""
    _screener_stub(monkeypatch, FakeScreener([FakeAktiv("X"), FakeAktiv("Y")]))
    symbols, _, _el = binfo.screener_jeloltek("k", "s", None, top=5)
    assert symbols == ["X", "Y"]


def test_ures_screener_ures_eredmeny(monkeypatch):
    _screener_stub(monkeypatch, FakeScreener([]))
    symbols, reszlet, _el = binfo.screener_jeloltek("k", "s", FakeTrading(), top=5)
    assert symbols == [] and reszlet == []


def test_reszletek_tartalmazzak_a_shortolhatosagot(monkeypatch):
    _screener_stub(monkeypatch, FakeScreener([FakeAktiv("A"), FakeAktiv("B")]))
    trading = FakeTrading({"B": FakeAsset(shortable=False)})
    _symbols, reszlet, _el = binfo.screener_jeloltek("k", "s", trading, top=5)
    terkep = {r["symbol"]: r["shortolhato"] for r in reszlet}
    assert terkep["A"] is True and terkep["B"] is False
