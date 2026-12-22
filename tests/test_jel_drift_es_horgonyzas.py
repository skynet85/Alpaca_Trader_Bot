# tests/test_jel_drift_es_horgonyzas.py
"""A JEL-ELAVULÁS és a STOP-HORGONY hibája — a 2026-09-01-i mérésből.

A MÉRÉS (51 élő belépés naplója, 2026-07-22 – 08-31):
    A döntés a GYERTYAZÁRÓ árból születik. A gyertya lezárultáig (~15 perc) a jel
    minden ciklusban újraértékelődik — 9 966 gyertyánál fordult elő többszöri
    értékelés, és a döntési ár egyszer sem mozdult közben (0 / 9 966).
    Közben az ÉLŐ ár mozog: két gyertya között MEDIÁN 35%-nyi ATR, a 90.
    percentilisen 109%-nyi ATR.

    A stop és a pozícióméret viszont a JEL-ÁRHOZ van kötve. Ha a fill máshol
    történik, a TÉNYLEGES stop-távolság elcsúszik, és vele a valós kockázat:
        51 belépésből 18-nál >25% eltérés, szórás 39%, szélsők −97% és +130%.

KÉT VALÓS SZÉLSŐÉRTÉK, KÉT ELLENTÉTES IRÁNYÚ KÁR:
    NVDA 2026-08-03  long: jel 202,26 -> fill 205,24, a stop maradt 199,97
        tervezett távolság 2,29 -> tényleges 5,27 = a KOCKÁZAT 2,3-SZOROSA.
        Egy 1%-os kockázatú trade-ből 2,3%-os lett, észrevétlenül.
    SOXS 2026-08-07  long: jel 44,83 -> fill 42,92, a stop 42,86
        tényleges távolság 0,058 = a pozíció gyakorlatilag AZONNAL kistoppolódik.
        Nem is trade volt, csak egy jutalékfizetés.

A KÉT VÉDELEM KÜLÖNBÖZŐ HIBÁT FOG EL — ezért kell mindkettő:
    1. DRIFT-KAPU (belépés előtt): ha a világ továbbment, a jel már nem érvényes.
       Nem korrigálunk egy rossz belépést — meg sem lépjük.
    2. ÚJRAHORGONYZÁS (fill után): a megmaradó kis eltérésre. A stopot a TÉNYLEGES
       fill-árhoz igazítjuk, ami matematikailag pontosan visszaállítja a tervet:
           darabszám  = kockázat / (sl_atr * ATR)      <- a jel-árból
           új távolság = sl_atr * ATR                   <- a fill-ártól
           szorzatuk   = kockázat                       <- független a fill helyétől
"""

import pytest

import execution as ex


def quote(bid, ask, meret=5000):
    return {"elerheto": True, "bid": bid, "ask": ask, "mid": (bid + ask) / 2,
            "spread": ask - bid, "spread_pct": (ask - bid) / ((bid + ask) / 2) * 100,
            "bid_size": meret, "ask_size": meret, "feed": "iex"}


# ══════════════════════════════════════════════ 1. a drift mérése
def test_drift_nulla_ha_az_ar_nem_mozdult():
    d, kul = ex.jel_drift(quote(99.99, 100.01), 100.0, 1.0)
    assert d == pytest.approx(0.0, abs=1e-9)
    assert kul == pytest.approx(0.0, abs=1e-9)


def test_drift_az_ATR_szazalekaban_szamol():
    """Fél ATR elmozdulás = 50%."""
    d, _ = ex.jel_drift(quote(100.49, 100.51), 100.0, 1.0)
    assert d == pytest.approx(50.0, abs=0.5)


def test_drift_elojele_mutatja_az_iranyt():
    _, fel = ex.jel_drift(quote(101.0, 101.0), 100.0, 1.0)
    _, le = ex.jel_drift(quote(99.0, 99.0), 100.0, 1.0)
    assert fel > 0 and le < 0


def test_nulla_ATR_nem_oszt_nullaval():
    assert ex.jel_drift(quote(100.0, 100.0), 100.0, 0.0) == (None, None)


def test_nincs_quote_nem_merheto():
    assert ex.jel_drift({"elerheto": False}, 100.0, 1.0) == (None, None)


# ══════════════════════════════════════════════ 2. a kapu a valós eseteken
def test_NVDA_20260803_elavult_jelet_kiszurja():
    """A +130%-os kockázati túllövés esete: az ár 2,6 ATR-t ment a jel óta."""
    ok, indok = ex.drift_ok(quote(205.20, 205.28), 202.26, 1.145)
    assert ok is False
    assert "elavult jel" in indok and "felfelé" in indok


def test_SOXS_20260807_elavult_jelet_kiszurja():
    """A −97%-os eset: a stop a fill-ár mellé került volna."""
    ok, indok = ex.drift_ok(quote(42.90, 42.94), 44.83, 0.985)
    assert ok is False
    assert "elavult jel" in indok and "lefelé" in indok


def test_INTC_20260831_normal_belepest_ATENGED():
    """KRITIKUS: a kapu nem foghatja meg a normál belépéseket. A 08-31-i INTC
    short jel-ára 89,49, a fill 89,40 — 14%-nyi ATR, bőven a küszöb alatt."""
    ok, indok = ex.drift_ok(quote(89.38, 89.42), 89.49, 0.665)
    assert ok is True and indok == ""


def test_kuszob_alatt_atenged_felette_blokkol():
    assert ex.drift_ok(quote(100.48, 100.50), 100.0, 1.0)[0] is True    # ~49%
    assert ex.drift_ok(quote(100.60, 100.62), 100.0, 1.0)[0] is False   # ~61%


def test_kuszob_allithato():
    q = quote(100.60, 100.62)
    assert ex.drift_ok(q, 100.0, 1.0, max_drift_atr_pct=100.0)[0] is True
    assert ex.drift_ok(q, 100.0, 1.0, max_drift_atr_pct=10.0)[0] is False


# ══════════════════════════════════════════════ 3. nem mérhető -> nem blokkolunk
def test_nincs_quote_eseten_NEM_blokkol():
    """UGYANAZ AZ ELV, MINT A SPREAD-SZŰRŐNÉL: egy hiányzó mérés miatt kihagyni
    egy jó belépést ugyanúgy hiba, mint beleugrani egy rosszba."""
    assert ex.drift_ok({"elerheto": False}, 100.0, 1.0) == (True, "")


def test_nulla_ATR_eseten_NEM_blokkol():
    assert ex.drift_ok(quote(150.0, 150.0), 100.0, 0.0)[0] is True


# ══════════════════════════════════════════════ 4. az újrahorgonyzás matematikája
def test_ujrahorgonyzott_stop_long():
    assert ex.ujrahorgonyzott_stop(205.24, "long", 1.145, sl_atr=2.0) == pytest.approx(202.95)


def test_ujrahorgonyzott_stop_short():
    assert ex.ujrahorgonyzott_stop(89.40, "short", 0.665, sl_atr=2.0) == pytest.approx(90.73)


def test_a_kockazat_PONTOSAN_visszaall():
    """A JAVÍTÁS LÉNYEGE. A darabszám a JEL-árból számolódik, de az új stop-távolság
    a FILL-ártól mérve ugyanaz a sl_atr*ATR — így a szorzatuk (a valós kockázat)
    független attól, hol történt a fill."""
    kockazat, atr, sl_atr = 1000.0, 1.145, 2.0
    jel_ar = 202.26
    terv_tav = sl_atr * atr
    qty = kockazat / terv_tav                      # a méret a jel-árból

    for fill in (198.0, 202.26, 205.24, 211.0):    # bárhol lehet a fill
        uj_stop = ex.ujrahorgonyzott_stop(fill, "long", atr, sl_atr=sl_atr)
        valos_kockazat = qty * abs(fill - uj_stop)
        assert valos_kockazat == pytest.approx(kockazat, rel=1e-9)


def test_a_REGI_viselkedes_tenyleg_elrontotta_a_kockazatot():
    """Kontroll: a régi (jel-árhoz horgonyzott) stoppal a valós kockázat TÉNYLEG
    elcsúszik — ez igazolja, hogy a javítás valódi problémát old meg."""
    kockazat, atr, sl_atr = 1000.0, 1.145, 2.0
    jel_ar, fill = 202.26, 205.24
    regi_stop = jel_ar - sl_atr * atr              # 199.97 — a jel-árhoz kötve
    qty = kockazat / (sl_atr * atr)
    regi_valos = qty * abs(fill - regi_stop)
    assert 2.25 < regi_valos / kockazat < 2.35, (
        f"a naplóból mért ~2,3-szoros kockázat helyett {regi_valos / kockazat:.2f}x")


def test_rossz_bemenetre_None_nem_kivetel():
    assert ex.ujrahorgonyzott_stop(None, "long", 1.0) is None
    assert ex.ujrahorgonyzott_stop(100.0, "long", 0) is None
    assert ex.ujrahorgonyzott_stop(100.0, "long", "x") is None


def test_stop_a_helyes_OLDALRA_kerul():
    """Long stop a belépés ALATT, short stop FELETT — különben azonnal teljesülne."""
    assert ex.ujrahorgonyzott_stop(100.0, "long", 1.0) < 100.0
    assert ex.ujrahorgonyzott_stop(100.0, "short", 1.0) > 100.0
