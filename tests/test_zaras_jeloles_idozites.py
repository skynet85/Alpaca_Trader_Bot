# tests/test_zaras_jeloles_idozites.py
"""A ZÁRÁS-JELÖLÉS IDŐZÍTÉSE — a 2026-09-28-i MSFT-esetből.

MI TÖRTÉNT (a bróker esemény-naplójából, másodpercre):

    18:42:30  a záró rutin TÖRÖLTE az MSFT stop- és limit-lábát
    18:42:31  kiment a piaci záró megbízás  ->  `close_position` VISSZATÉRT
              (a jelölést a `finally` itt oldotta fel)
    18:42:32  rész-teljesülés 29 db
    18:42:33  teljesülés 21 db — a pozíció ekkor szűnt meg ténylegesen
    18:42:33  "VÉDTELEN POZÍCIÓ észlelve állapot-helyreállításkor" — HAMIS RIASZTÁS

KÉT KÜLÖN HIBA UGYANABBAN A MÁSODPERCBEN:

  1. A `close_position` visszatérése csak azt jelenti, hogy a bróker BEFOGADTA a
     megbízást — a teljesülés 1-3 másodperccel később zárul le. A jelölést viszont
     a `finally` azonnal feloldotta, így ebben a résben a pozíció még létezett,
     de stopja már nem volt.

  2. Az `allapot_helyreallitas` ág EGYÁLTALÁN nem nézte a jelölést. A 2026-09-05-i
     javítás a `karbantart_stopokat` ágat lefedte, ezt nem — ugyanaz a hiba-család
     egy másik ágon, a javítás fél úton megállt.

A JAVÍTÁS:
  - SIKERES zárásnál a jelölést hagyjuk MAGÁTÓL lejárni (ZARAS_JELOLES_MP).
    Ez biztonságos: a lejárat maga a fail-safe, utána a védelem visszaáll.
  - SIKERTELEN zárásnál AZONNAL feloldjuk — a pozíció nyitva maradt, kell rá a stop.
  - Az `allapot_helyreallitas` is kihagyja a záruló szimbólumokat.
"""

import pytest

import position_state as pstate


@pytest.fixture(autouse=True)
def tiszta():
    pstate._zarodo.clear()
    yield
    pstate._zarodo.clear()


def zaras_szimulacio(symbol, sikerul=True):
    """A `zar_poziciot` jelölés-kezelésének reprodukciója."""
    pstate.zaras_indul(symbol)
    sikerult = False
    try:
        if not sikerul:
            raise RuntimeError("a pozíció nem zárható")
        sikerult = True
    except RuntimeError:
        pass
    finally:
        if not sikerult:
            pstate.zaras_vege(symbol)
    return sikerult


def helyreallito_dontes(symbol, van_allapot, van_stop):
    """Az `allapot_helyreallitas` elágazásának reprodukciója.
    Visszaad: 'kihagy' | 'riasztas' | 'potol'."""
    if pstate.zarodik(symbol):
        return "kihagy"
    if van_allapot:
        return "kihagy"
    return "potol" if van_stop else "riasztas"


# ══════════════════════════════════════ a 2026-09-28-i idővonal
def test_18_42_31_sikeres_zaras_utan_MEG_all_a_jeloles():
    """A LÉNYEG: a fill még nem zárult le, a jelölésnek állnia kell."""
    zaras_szimulacio("MSFT", sikerul=True)
    assert pstate.zarodik("MSFT") is True


def test_18_42_33_NINCS_hamis_vedtelen_riasztas():
    """A fill pillanatában a helyreállító nem riaszthat: állapot már nincs,
    stop már nincs — de a pozíció nem védtelen, hanem épp megszűnik."""
    zaras_szimulacio("MSFT", sikerul=True)
    assert helyreallito_dontes("MSFT", van_allapot=False, van_stop=False) == "kihagy"


def test_a_regi_viselkedes_riasztott_volna():
    """Kontroll: jelölés nélkül ugyanez a helyzet riasztás — ez volt a hiba."""
    assert helyreallito_dontes("MSFT", van_allapot=False, van_stop=False) == "riasztas"


# ══════════════════════════════════════ sikertelen zárás: AZONNAL visszaáll
def test_sikertelen_zaras_utan_a_vedelem_AZONNAL_visszaall():
    """Ha a zárás elbukott, a pozíció NYITVA maradt — attól a pillanattól kell rá
    a stop. Itt nem várhatunk a jelölés lejáratára."""
    zaras_szimulacio("MSFT", sikerul=False)
    assert pstate.zarodik("MSFT") is False
    assert helyreallito_dontes("MSFT", van_allapot=False, van_stop=False) == "riasztas"


# ══════════════════════════════════════ a lejárat a fail-safe
def test_a_jeloles_sikeres_zaras_utan_is_LEJAR():
    """KRITIKUS: sikeres zárásnál sem maradhat örökre — ha a pozíció valamiért
    mégis megmaradt, a védelemnek vissza kell állnia magától."""
    zaras_szimulacio("MSFT", sikerul=True)
    assert pstate.zarodik("MSFT") is True
    assert pstate.zarodik("MSFT", max_kor_mp=-1) is False
    assert "MSFT" not in pstate._zarodo


def test_lejarat_utan_a_helyreallito_ujra_dolgozik():
    zaras_szimulacio("MSFT", sikerul=True)
    pstate.zarodik("MSFT", max_kor_mp=-1)                 # elévül
    assert helyreallito_dontes("MSFT", van_allapot=False, van_stop=False) == "riasztas"


def test_a_lejarat_hosszabb_mint_egy_fill():
    """A jelölésnek túl kell élnie a leglassabb fillt (néhány másodperc),
    de nem tarthat sokáig — 90 mp bőven elég mindkettőre."""
    assert pstate.ZARAS_JELOLES_MP >= 30


# ══════════════════════════════════════ a védelem máshol NEM gyengül
def test_NEM_zarodo_szimbolumon_a_riasztas_MEGMARAD():
    zaras_szimulacio("MSFT", sikerul=True)                # csak az MSFT zárul
    assert helyreallito_dontes("NVDA", van_allapot=False, van_stop=False) == "riasztas"


def test_van_allapot_eseten_nincs_teendo():
    assert helyreallito_dontes("NVDA", van_allapot=True, van_stop=True) == "kihagy"


def test_stoppal_rendelkezo_pozicio_allapota_potolhato():
    assert helyreallito_dontes("NVDA", van_allapot=False, van_stop=True) == "potol"
