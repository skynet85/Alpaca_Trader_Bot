# tests/test_rekonciliacio.py
# A REST-alapú megbízás-rekonciliáció (a trade-stream biztonsági hálója) tesztjei.
# A 2026-07-28-i esetet modellezi: a stream lehalt a belépés után, a stop-kilépés
# kimaradt a naplóból. A rekonciláció REST-ből pótolja, értesít, és újracsatlakoztat.

import pytest

import trade_stream as tstream
import rekonciliacio as rekon
import position_state as pstate
import notifications as notif


class _Order:
    """Minimál Alpaca-order utánzat a get_orders válaszához."""
    def __init__(self, id, symbol, side, status, order_type="stop",
                 filled_qty="10", filled_avg_price="196.0", legs=None):
        self.id = id
        self.symbol = symbol
        self.side = side
        self.status = status
        self.order_type = order_type
        self.filled_qty = filled_qty
        self.filled_avg_price = filled_avg_price
        self.legs = legs or []


class _Trading:
    def __init__(self, orders):
        self._orders = orders
    def get_orders(self, filter=None):
        return self._orders


@pytest.fixture(autouse=True)
def izolal(monkeypatch, ideiglenes_logdir):
    """Minden teszt tiszta lappal indul, valós hálózati/stream mellékhatás nélkül."""
    rekon._utolso_mono = 0.0
    rekon._seed_kesz = True                      # ne olvassa a valós CSV-t
    with tstream._lock:
        tstream._kezelt.clear()

    hivasok = {"zaras": [], "hiba": [], "ujraindit": 0}
    monkeypatch.setattr(notif, "zaras",
                        lambda s, ok, pnl=None: hivasok["zaras"].append((s, ok)))
    monkeypatch.setattr(notif, "hiba",
                        lambda s, r: hivasok["hiba"].append((s, r)))

    def _ujra(paper=True):
        hivasok["ujraindit"] += 1
        return True
    monkeypatch.setattr(tstream, "ujraindit", _ujra)
    monkeypatch.setattr(pstate, "torol", lambda s: True)
    return hivasok


def test_kihagyott_kilepes_potlasa(izolal):
    """A stream által kihagyott stop-kilépés: napló + zárás-értesítés + újracsatlakozás."""
    trading = _Trading([_Order("o1", "NVDA", "buy", "filled", "stop")])
    potolt = rekon.ellenoriz(trading, nyitott={}, min_kozott_mp=0)
    assert potolt == 1
    assert ("NVDA", ) == tuple(s for s, _ in izolal["zaras"])   # zárásról értesített
    assert izolal["ujraindit"] == 1                             # stream újraindítva
    assert tstream.mar_kezelt("o1")                             # ne rögzítsük újra


def test_dedup_amit_a_stream_mar_rogzitett(izolal):
    """Ha a stream már lezártként megjelölte a megbízást, a rekonciláció NEM duplikál."""
    tstream.megjelol_kezelt("o1")                # mintha a stream már naplózta volna
    trading = _Trading([_Order("o1", "NVDA", "buy", "filled")])
    potolt = rekon.ellenoriz(trading, nyitott={}, min_kozott_mp=0)
    assert potolt == 0
    assert izolal["zaras"] == []
    assert izolal["ujraindit"] == 0              # nincs kihagyás -> nincs újraindítás


def test_throttle_nem_fut_tul_gyakran(izolal):
    """A throttle miatt közvetlenül egymás után nem kérdez le kétszer."""
    trading = _Trading([])
    assert rekon.ellenoriz(trading, {}, min_kozott_mp=45) == 0   # lefut (üres), időbélyeg beáll
    # közvetlen újrahívás -> throttle-olva
    trading2 = _Trading([_Order("x1", "AMD", "buy", "filled")])
    assert rekon.ellenoriz(trading2, {}, min_kozott_mp=45) == 0
    assert izolal["ujraindit"] == 0


def test_nyitott_pozicio_nem_szamit_zarasnak(izolal):
    """Ha a szimbólum MÉG nyitva van, a fill nem zárás — logol, de nem küld zárás-értesítést."""
    trading = _Trading([_Order("o2", "TSLA", "sell", "filled")])
    potolt = rekon.ellenoriz(trading, nyitott={"TSLA": object()}, min_kozott_mp=0)
    assert potolt == 1
    assert izolal["zaras"] == []                  # nyitott pozíció -> nincs zárás-üzenet


def test_elutasitott_megbizas_hiba_ertesites(izolal):
    """Elutasított (rejected) megbízásról hiba-értesítés megy."""
    trading = _Trading([_Order("o3", "MU", "buy", "rejected", "limit")])
    potolt = rekon.ellenoriz(trading, nyitott={}, min_kozott_mp=0)
    assert potolt == 1
    assert [s for s, _ in izolal["hiba"]] == ["MU"]


def test_bracket_labak_is_feldolgozasra_kerulnek(izolal):
    """A bracket gyerek-lábai (legs) is bejárásra kerülnek, nem csak a szülő."""
    szulo = _Order("p1", "NVDA", "sell", "filled", "market",
                   legs=[_Order("l1", "NVDA", "buy", "filled", "stop")])
    potolt = rekon.ellenoriz(_Trading([szulo]), nyitott={}, min_kozott_mp=0)
    assert potolt == 2
    assert tstream.mar_kezelt("p1") and tstream.mar_kezelt("l1")


def test_ismetelt_kor_nem_potol_ujra(izolal):
    """Második kör ugyanarra a megbízásra már nem pótol (a _kezelt megjegyezte)."""
    trading = _Trading([_Order("o9", "AAPL", "sell", "filled")])
    assert rekon.ellenoriz(trading, {}, min_kozott_mp=0) == 1
    assert rekon.ellenoriz(trading, {}, min_kozott_mp=0) == 0   # már kezelt
    assert izolal["ujraindit"] == 1                            # csak egyszer indult újra
