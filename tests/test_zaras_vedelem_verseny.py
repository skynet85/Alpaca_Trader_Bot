# tests/test_zaras_vedelem_verseny.py
"""A ZÁRÓ RUTIN és a VÉDELMI ŐR versenyhelyzete.

A VALÓS ESET (2026-09-04, éles futás — a bróker esemény-naplójából, másodpercre):

    17:18:04  a záró rutin TÖRÖLTE mind a 6 bracket-lábat (AMD, DRAM, MRVL)
              — kötelező lépés: a stop lefoglalja a darabokat, nélküle nem lehet zárni
    17:18:05  a védelmi őr: "az AMD-nek nincs stopja!"  -> ÚJ STOP beküldve
    17:18:06  ugyanez DRAM-ra
    17:18:07  ugyanez MRVL-re
    17:18:23  a záró rutin ezt a három új stopot is törölte, majd piaci zárás
    17:18:24  DRAM: "VÉDTELEN POZÍCIÓ" hibariasztás — HAMIS

Tizenkilenc másodpercen át a rendszer két komponense egymás ellen dolgozott.
MINDKETTŐ HELYESEN MŰKÖDÖTT — csak nem tudtak egymásról. Ezért nem fogja meg ezt
egyik komponens saját tesztje sem: külön-külön mindkettő átmegy.

MIÉRT VESZÉLYES, hiába sikerült most a zárás: ha a zárás elakad (elutasítás,
hálózati hiba, zárt piac), a visszatett stopok POZÍCIÓ NÉLKÜL maradnak a brókernél.
A pozíció nélküli stop nem véd, hanem NYIT — ha az ár eléri a szintet, keletkezik
egy vadonatúj, védtelen pozíció, amiről a rendszer nem is tud (2026-08-18, PLTR).

A JAVÍTÁS: a záró rutin a stop-törlés ELŐTT megjelöli a szimbólumot; az őr a jelölt
szimbólumokat kihagyja — se stop-pótlás, se riasztás. A jelölés LEJÁR, hogy egy
beragadt zárás ne tudja tartósan kikapcsolni a védelmet.
"""

import pytest

import position_state as pstate


@pytest.fixture(autouse=True)
def tiszta():
    pstate._zarodo.clear()
    yield
    pstate._zarodo.clear()


def or_dontes(symbol, van_stop, van_allapot):
    """A `karbantart_stopokat` elágazásának reprodukciója.
    Visszaad: 'kihagy' | 'stop_potlas' | 'riasztas' | 'trailing'."""
    if pstate.zarodik(symbol):
        return "kihagy"
    if not van_allapot:
        return "riasztas" if not van_stop else "kihagy"
    if not van_stop:
        return "stop_potlas"
    return "trailing"


# ══════════════════════════════════════════ a 2026-09-04-i idővonal
def test_17_18_04_zaras_indul():
    for s in ("AMD", "DRAM", "MRVL"):
        pstate.zaras_indul(s)
    assert all(pstate.zarodik(s) for s in ("AMD", "DRAM", "MRVL"))


def test_17_18_05_az_or_NEM_tesz_vissza_stopot():
    """A LÉNYEG: a törölt stop miatt az őr korábban új stopot küldött be."""
    pstate.zaras_indul("AMD")
    assert or_dontes("AMD", van_stop=False, van_allapot=True) == "kihagy"


def test_17_18_24_NINCS_hamis_vedtelen_riasztas():
    """A DRAM esete: az állapot már törölve, stop nincs -> korábban riasztás volt."""
    pstate.zaras_indul("DRAM")
    assert or_dontes("DRAM", van_stop=False, van_allapot=False) == "kihagy"


def test_mind_a_harom_pozicio_vedve_van_a_versenytol():
    for s in ("AMD", "DRAM", "MRVL"):
        pstate.zaras_indul(s)
    assert all(or_dontes(s, False, False) == "kihagy" for s in ("AMD", "DRAM", "MRVL"))


# ══════════════════════════════════════════ a védelem NEM gyengülhet
def test_NEM_zarodo_pozicion_a_stop_potlas_MUKODIK():
    """KRITIKUS: a javítás nem kapcsolhatja ki a valódi védelmet."""
    pstate.zaras_indul("AMD")                       # csak az AMD zárul
    assert or_dontes("NVDA", van_stop=False, van_allapot=True) == "stop_potlas"


def test_NEM_zarodo_pozicion_a_VALODI_riasztas_megmarad():
    pstate.zaras_indul("AMD")
    assert or_dontes("NVDA", van_stop=False, van_allapot=False) == "riasztas"


def test_zaras_utan_a_vedelem_AZONNAL_visszaall():
    pstate.zaras_indul("AMD")
    pstate.zaras_vege("AMD")
    assert or_dontes("AMD", van_stop=False, van_allapot=True) == "stop_potlas"


def test_sikertelen_zaras_utan_is_visszaall():
    """A `finally` miatt a feloldás sikertelen zárásnál is megtörténik — ha a pozíció
    mégis nyitva maradt, attól a pillanattól újra kell rá a stop."""
    pstate.zaras_indul("AMD")
    try:
        raise RuntimeError("a pozíció nem zárható")
    except RuntimeError:
        pass
    finally:
        pstate.zaras_vege("AMD")
    assert pstate.zarodik("AMD") is False


# ══════════════════════════════════════════ FAIL-SAFE: a jelölés lejár
def test_beragadt_jeloles_ELEVUL():
    """A LEGFONTOSABB BIZTOSÍTÉK. Egy beragadt jelölés tartósan kikapcsolná a
    stop-védelmet — vagyis pont a legfontosabb őrt. Inkább legyen egy fölösleges
    stop-pótlás, mint egy csendben védtelenül maradt pozíció."""
    pstate.zaras_indul("AMD")
    assert pstate.zarodik("AMD") is True
    assert pstate.zarodik("AMD", max_kor_mp=-1) is False        # "lejárt"
    assert "AMD" not in pstate._zarodo, "a lejárt jelölést takarítani kell"


def test_elevules_utan_a_stop_potlas_ujra_fut():
    pstate.zaras_indul("AMD")
    pstate.zarodik("AMD", max_kor_mp=-1)                        # elévül
    assert or_dontes("AMD", van_stop=False, van_allapot=True) == "stop_potlas"


def test_a_lejarat_ertelmes_nagysagrendu():
    """Elég hosszú a leglassabb záráshoz (5 próba x 0,7 mp + hálózat), de elég rövid,
    hogy egy beragadás ne tartson sokáig védtelenül."""
    assert 30 <= pstate.ZARAS_JELOLES_MP <= 300


# ══════════════════════════════════════════ apróságok
def test_jeloletlen_szimbolum_nem_zarodik():
    assert pstate.zarodik("SOHASEM") is False


def test_ketszeres_feloldas_nem_hibazik():
    pstate.zaras_indul("AMD")
    assert pstate.zaras_vege("AMD") is True
    assert pstate.zaras_vege("AMD") is False


def test_zarodo_szimbolumok_listaja():
    pstate.zaras_indul("AMD"); pstate.zaras_indul("DRAM")
    assert pstate.zarodo_szimbolumok() == ["AMD", "DRAM"]
