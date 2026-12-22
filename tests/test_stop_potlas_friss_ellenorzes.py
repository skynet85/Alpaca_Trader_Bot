# tests/test_stop_potlas_friss_ellenorzes.py
"""A stop-pótlás FRISS pozíció-ellenőrzésének tesztjei.

A VALÓS HIBA (2026-08-18, éles futás):
    21:39:03  a PLTR short bracket lábai törölve
    21:39:05  fill buy 147 @ 172,03  -> a pozíció LEZÁRULT
    21:39:10  ÚJ buy stop megbízás 175,18-ra  <- NINCS mögötte pozíció

Ok: a `karbantart_stopokat` a ciklus elején lekért pozíciólistával dolgozik. Ha egy
pozíció ugyanabban a ciklusban zárul (profit-védő, napvégi zárás, kézi zárás), a lista
elavul, és a stop-pótló őr egy már nem létező pozícióra küld stopot.

Miért veszélyes: egy pozíció nélküli stop megbízás nem VÉD, hanem NYIT. Ha az ár eléri
a szintet, védtelen — stop és cél nélküli — pozíció keletkezik. 2026-08-18-án a DAY
érvényesség miatt a megbízás a tőzsdezárással lejárt, de napközben valós kitettség lett volna.

ELV: kétség esetén NE küldjünk megbízást. A hiányzó stopot a következő ciklus úgyis
észleli és pótolja (önjavító); egy téves megbízás viszont pénzbe kerül.
"""

import pytest


class FakePoz:
    def __init__(self, qty, ar=100.0, qty_available=None):
        self.qty = qty
        self.current_price = ar
        # Alpaca: hány darab NEM lefoglalt élő megbízáshoz. None = nem tudjuk.
        self.qty_available = abs(qty) if qty_available is None else qty_available


class FakeTrading:
    """A bróker: `get_open_position` kivételt dob, ha nincs pozíció (mint az Alpaca)."""
    def __init__(self, poziciok=None, dobjon=None):
        self._p = poziciok or {}
        self._dobjon = dobjon
        self.bekuldott = []

    def get_open_position(self, symbol):
        if self._dobjon:
            raise RuntimeError(self._dobjon)
        if symbol not in self._p:
            raise RuntimeError(f"position does not exist: {symbol}")
        return self._p[symbol]

    def submit_order(self, req):
        self.bekuldott.append(req)
        return True


NEM_VEDTELEN_ELOTAG = "[NEM-VÉDTELEN]"


def stop_potlas(trading, symbol, poz, stop_ar, is_crypto=False):
    """Az app.py stop_potlas logikájának reprodukciója (bróker-objektum nélkül)."""
    try:
        friss = trading.get_open_position(symbol.replace("/", "") if is_crypto else symbol)
        friss_qty = float(getattr(friss, "qty", 0) or 0)
    except Exception as e:
        szoveg = str(e)
        if "does not exist" in szoveg or "40410000" in szoveg or "404" in szoveg:
            return False, (f"{NEM_VEDTELEN_ELOTAG} a pozíció már nincs nyitva "
                           f"(a bróker szerint nem létezik) — nincs teendő")
        return False, (f"a pozíció állapota NEM ELLENŐRIZHETŐ ({szoveg[:60]}) — "
                       f"nem küldünk stopot, a következő ciklus újrapróbálja")
    if friss_qty == 0:
        return False, f"{NEM_VEDTELEN_ELOTAG} a pozíció időközben lezárult — nincs teendő"
    szabad = getattr(friss, "qty_available", None)
    if szabad is not None:
        try:
            if float(szabad) == 0:
                return False, (f"{NEM_VEDTELEN_ELOTAG} zárás van folyamatban "
                               f"(minden darab lefoglalva) — nincs teendő")
        except (TypeError, ValueError):
            pass
    # a valódi kódban itt jön a stop_ellenorzes + submit_order
    trading.submit_order({"symbol": symbol, "qty": abs(friss_qty), "stop": stop_ar})
    return True, f"stop pótolva {stop_ar} szinten ({abs(friss_qty):g} db)"


# ══════════════════════════════════════════ a valós eset
def test_lezart_pozicióra_NEM_kuld_stopot():
    """A 2026-08-18-i PLTR eset: a pozíció már zárva -> nincs megbízás."""
    trading = FakeTrading(poziciok={})                    # üres: minden zárva
    ok, indok = stop_potlas(trading, "PLTR", FakePoz(-147), 175.18)
    assert ok is False
    assert NEM_VEDTELEN_ELOTAG in indok, "a bróker szerint nincs pozíció -> nem védtelenség"
    assert trading.bekuldott == [], "pozíció nélkül SEMMILYEN megbízás nem mehet ki"


def test_nyitott_pozíciora_kimegy_a_stop():
    """A védelem ATTÓL MÉG működik, ha tényleg van pozíció."""
    trading = FakeTrading(poziciok={"PLTR": FakePoz(-147)})
    ok, indok = stop_potlas(trading, "PLTR", FakePoz(-147), 175.18)
    assert ok is True and "stop pótolva" in indok
    assert len(trading.bekuldott) == 1
    assert trading.bekuldott[0]["qty"] == 147


def test_reszlegesen_zart_pozicionál_a_FRISS_darabszam_szamit():
    """Ha időközben részlegesen zárult, a régi (nagyobb) darabszám túl sok lenne —
    a felesleg új, ellentétes pozíciót nyitna."""
    trading = FakeTrading(poziciok={"INTC": FakePoz(-60)})   # a brókernél már csak 60
    ok, _ = stop_potlas(trading, "INTC", FakePoz(-263), 97.78)   # a stale lista 263-at mutat
    assert ok is True
    assert trading.bekuldott[0]["qty"] == 60, "a FRISS mennyiséggel kell dolgozni"


def test_nulla_mennyisegu_pozicio_is_zartnak_szamit():
    trading = FakeTrading(poziciok={"PLTR": FakePoz(0)})
    ok, indok = stop_potlas(trading, "PLTR", FakePoz(-147), 175.18)
    assert ok is False and "lezárult" in indok
    assert NEM_VEDTELEN_ELOTAG in indok
    assert trading.bekuldott == []


def test_lekerdezesi_hiba_eseten_INKABB_nem_kuldunk():
    """Hálózati/API hiba: nem tudjuk, van-e pozíció -> nem kockáztatunk.
    A következő ciklus úgyis újra megpróbálja (önjavító)."""
    trading = FakeTrading(dobjon="connection timeout")
    ok, indok = stop_potlas(trading, "PLTR", FakePoz(-147), 175.18)
    assert ok is False and "NEM ELLENŐRIZHETŐ" in indok
    assert trading.bekuldott == []


def test_halozati_hiba_NEM_kap_nem_vedtelen_jelolest():
    """KRITIKUS KÜLÖNBSÉGTÉTEL: a hálózati hiba NEM ártalmatlan. Nem tudjuk, van-e
    nyitott pozíció — ilyenkor a riasztásnak MEG KELL maradnia. Csak azt az esetet
    minősítjük ártalmatlannak, amikor a bróker EGYÉRTELMŰEN nemleges választ adott."""
    trading = FakeTrading(dobjon="connection timeout")
    _, indok = stop_potlas(trading, "PLTR", FakePoz(-147), 175.18)
    assert NEM_VEDTELEN_ELOTAG not in indok


def test_zaras_folyamatban_nem_hamis_riaszt():
    """VALÓS ESET (2026-08-20, DRAM): a záró market megbízás már beküldve, minden
    darab lefoglalva (qty_available = 0). A pozíció formailag létezik, de nem védtelen —
    épp záródik. Ilyenkor NEM próbálunk stopot tenni (a bróker úgyis elutasítaná),
    és NEM írunk 'VÉDTELEN POZÍCIÓ' riasztást."""
    trading = FakeTrading(poziciok={"DRAM": FakePoz(300, qty_available=0)})
    ok, indok = stop_potlas(trading, "DRAM", FakePoz(300), 55.99)
    assert ok is False
    assert "zárás van folyamatban" in indok
    assert trading.bekuldott == []


def test_szabad_darab_eseten_TOVABBRA_IS_kimegy_a_stop():
    """A hamis-riasztás szűrő nem kapcsolhatja ki a valódi védelmet."""
    trading = FakeTrading(poziciok={"DRAM": FakePoz(300, qty_available=300)})
    ok, _ = stop_potlas(trading, "DRAM", FakePoz(300), 55.99)
    assert ok is True and len(trading.bekuldott) == 1


def test_reszben_lefoglalt_pozicion_meg_vedunk():
    """Ha csak egy része van lefoglalva, a maradékra még van értelme stopot tenni."""
    trading = FakeTrading(poziciok={"DRAM": FakePoz(300, qty_available=120)})
    ok, _ = stop_potlas(trading, "DRAM", FakePoz(300), 55.99)
    assert ok is True


def test_kripto_symbol_atalakitas():
    """A pozíció-lekérdezéshez a kriptó szimbólumból el kell hagyni a '/'-t."""
    trading = FakeTrading(poziciok={"BTCUSD": FakePoz(0.5)})
    ok, _ = stop_potlas(trading, "BTC/USD", FakePoz(0.5), 60000.0, is_crypto=True)
    assert ok is True and len(trading.bekuldott) == 1
