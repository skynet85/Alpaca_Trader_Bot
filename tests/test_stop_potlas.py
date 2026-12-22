# tests/test_stop_potlas.py
"""A stop-védelem tesztjei (orders.py).

HÁTTÉR (2026-07-22, QQQ): a pozíció elérte a +1,00R-t, a breakeven-szabálynak
be kellett volna húznia a stopot a belépési árra. Nem történt semmi, és a
naplóban NULLA stop-módosítás volt — soha, egyetlen futásban sem.

KÉT HIBA ÁLLT ÖSSZE:

1. A megbízás-keresés az ELSŐ találatnál kilépett (`if talalt: break`).
   Az OPEN lekérdezés visszaadta a take-profit LIMIT lábat, ezért a "held"
   státuszú STOP lábat kereső második lekérdezés soha nem futott le.
   A több próbálkozás pont azért készült, hogy a stopot megtalálja — a break
   hatástalanította.

2. A stop-karbantartás némán lépett ki, ha nem találta a stopot. Így a felület
   a MENTETT állapotból mutatott egy stop szintet, ami a brókernél nem
   létezett — hamis biztonságérzet nyitott piacon.

MIÉRT ITT: ez a logika korábban az app.py-ban ült, amit teszt nem tud
importálni (Streamlit-script). Ezért maradhatott sokáig észrevétlen.
"""

import pytest

import orders as ordr


class Megbizas:
    def __init__(self, oid, tipus, allapot, stop=None, limit=None,
                 oldal="sell", legs=None):
        self.id, self.status = oid, allapot
        self.order_type, self.side = tipus, oldal
        self.stop_price, self.limit_price = stop, limit
        self.legs = legs


class Kliens:
    """Hamis bróker: lekérdezésenként más választ ad."""

    def __init__(self, valaszok):
        self.valaszok, self.hivasok = valaszok, 0

    def get_orders(self, keres):
        self.hivasok += 1
        return self.valaszok[min(self.hivasok - 1, len(self.valaszok) - 1)]


# ==========================================================================
# 1. A VALÓS HIBA: a "held" stop láb nem tűnhet el
# ==========================================================================
def test_held_statuszu_stop_lab_megkerul():
    """OPEN lekérdezés: csak a limit láb. ALL lekérdezés: a stop is.
    Mindkettőnek le kell futnia."""
    limit_lab = Megbizas("1", "limit", "new", limit=712.0)
    stop_lab = Megbizas("2", "stop", "held", stop=700.40)

    k = Kliens([[limit_lab], [limit_lab, stop_lab]])
    talalt = ordr.elo_megbizasok(k, ["proba1", "proba2"])

    assert k.hivasok == 2, "az első találat után kilépett (korai break?)"
    assert {o.id for o in talalt} == {"1", "2"}
    assert ordr.valassz_stop(talalt) is stop_lab


def test_beagyazott_bracket_labak_is_megkerulnek():
    """A bracket lábak a szülő `legs` mezőjében is érkezhetnek."""
    stop_lab = Megbizas("s", "stop", "held", stop=700.40)
    szulo = Megbizas("p", "limit", "filled", legs=[stop_lab])
    talalt = ordr.elo_megbizasok(Kliens([[szulo]]), ["p"])
    assert ordr.valassz_stop(talalt) is stop_lab, "a beágyazott stop láb kimaradt"


def test_lezart_megbizasok_kiszurese():
    k = Kliens([[Megbizas("3", "stop", "canceled", stop=700.4),
                 Megbizas("4", "stop", "filled", stop=700.4)]])
    assert ordr.valassz_stop(ordr.elo_megbizasok(k, ["p"])) is None, \
        "lezárt stopot élőnek vett"


def test_nincs_stop_lab_eseten_None():
    k = Kliens([[Megbizas("1", "limit", "new", limit=712.0)]])
    assert ordr.valassz_stop(ordr.elo_megbizasok(k, ["p"])) is None


def test_hibas_lekerdezes_nem_all_meg():
    class Robban:
        def get_orders(self, keres):
            raise RuntimeError("API hiba")

    assert ordr.elo_megbizasok(Robban(), ["p1", "p2"]) == []


def test_enum_szeru_tipus_es_statusz():
    """Az alpaca enumot ad vissza: 'OrderType.STOP', 'OrderStatus.HELD'."""
    stop_lab = Megbizas("1", "OrderType.STOP", "OrderStatus.HELD", stop=700.4)
    assert ordr.valassz_stop(ordr.elo_megbizasok(Kliens([[stop_lab]]), ["p"])) is stop_lab


# ==========================================================================
# 2. A pótolt stop a HELYES oldalon legyen
# ==========================================================================
@pytest.mark.parametrize("qty,ar,stop,var_ok", [
    (35, 709.25, 704.96, True),     # long, stop az ár alatt -> rendben
    (35, 709.25, 715.00, False),    # long, stop az ár FELETT -> azonnal kiütne
    (-35, 700.00, 705.00, True),    # short, stop az ár felett -> rendben
    (-35, 700.00, 695.00, False),   # short, stop az ár ALATT -> azonnal kiütne
    (35, 709.25, 0, False),         # nincs érvényes szint
    (0, 709.25, 704.96, False),     # nincs pozíció
    (35, 0, 704.96, False),         # nincs érvényes ár
])
def test_stop_oldal_ellenorzes(qty, ar, stop, var_ok):
    """Rossz oldalra tett stop azonnal kiütné a pozíciót — a 'védelem' maga
    zárná be a trade-et piaci áron. Ezt meg kell fogni."""
    ok, indok = ordr.stop_ellenorzes(qty, ar, stop)
    assert ok is var_ok, f"qty={qty} ar={ar} stop={stop}: {indok}"
    if not var_ok:
        assert indok, "elutasításnál kell indoklás"


def test_stop_ellenorzes_ervenytelen_bemenet():
    assert ordr.stop_ellenorzes("x", 100, 95)[0] is False
    assert ordr.stop_ellenorzes(35, 100, None)[0] is False


# ==========================================================================
# 3. A pótló megbízás paraméterei
# ==========================================================================
def test_long_pozicio_stopja_SELL_es_GTC():
    """MEGVÁLTOZOTT VISELKEDÉS (2026-08-26): részvényre is GTC, nem DAY.

    A TSLA short éjszakára nyitva maradt, mert az app a napvégi zárás előtt állt
    le — és a DAY stop a tőzsdezárással LEJÁRT, a pozíció reggelig védtelen volt.
    A pótolt stop célja a VÉDELEM: annak túl kell élnie az éjszakát is."""
    p = ordr.stop_parameterek("QQQ", 35, 704.96, crypto=False)
    assert p["oldal"] == "sell" and p["qty"] == 35
    assert p["time_in_force"] == "gtc"
    assert p["stop_price"] == 704.96


def test_short_pozicio_stopja_BUY():
    p = ordr.stop_parameterek("TSLA", -20, 385.50, crypto=False)
    assert p["oldal"] == "buy" and p["qty"] == 20


def test_kripto_stop_GTC_es_finom_felbontas():
    """Kriptón nincs DAY, és a tick finomabb: $0,01–$1 között 6 tizedes.
    Ez a felbontás létfontosságú — 2 tizedessel a stop RÁESNE a belépési árra."""
    p = ordr.stop_parameterek("ADA/USD", 1000, 0.40761, crypto=True)
    assert p["time_in_force"] == "gtc"
    assert p["stop_price"] == pytest.approx(0.40761, abs=1e-7)

    # ugyanez részvényként 2 tizedesre esne — és elveszne a védelem
    reszveny = ordr.stop_parameterek("XYZ", 1000, 0.40761, crypto=False)
    assert reszveny["stop_price"] == pytest.approx(0.4076, abs=1e-7)


def test_potolt_stop_egesz_centre_kerekit():
    """A pótolt stopra is áll a sub-penny szabály."""
    p = ordr.stop_parameterek("QQQ", 35, 704.9637, crypto=False)
    assert p["stop_price"] == round(p["stop_price"], 2)


# ==========================================================================
# 4. diagnosztika
# ==========================================================================
def test_megbizas_leiras_olvashato():
    s = ordr.megbizas_leiras(Megbizas("1", "OrderType.STOP", "OrderStatus.HELD",
                                      stop=700.4, oldal="OrderSide.SELL"))
    assert "stop" in s and "held" in s and "sell" in s and "700.4" in s
