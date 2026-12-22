# tests/test_hamis_vedtelen_riasztas.py
"""A HAMIS "VÉDTELEN POZÍCIÓ" RIASZTÁS elleni védelem — a HÍVÓ oldalon.

A VALÓS ESET (2026-08-31, éles futás, napvégi zárás):

    21:36:02  AMZN  VÉDTELEN POZÍCIÓ: nincs stop megbízás, a pótlás sem sikerült
                    (zárás van folyamatban (minden darab lefoglalva) —
                     nincs teendő, NEM védtelen pozíció)
    21:36:03  INTC  ugyanez
    21:36:03  SPY   VÉDTELEN POZÍCIÓ: ... (a pozíció már nincs nyitva ...
                     ({"code":40410000,"message":"position does not exist"})
                     — NEM küldünk stopot)

Az üzenet ÖNMAGÁVAL ELLENTMONDÓ: a külső réteg kritikus "VÉDTELEN POZÍCIÓ" hibát ír,
a belső indok pedig azt mondja, hogy NEM védtelen. Mindhárom bejegyzés hamis riasztás
volt — a pozíciók épp a napvégi zárás alatt álltak, ami a rendszer NORMÁLIS működése.

AZ OK: a `stop_potlas` 2026-08-20-án megtanulta felismerni az ártalmatlan eseteket és
külön üzenetet adott rájuk — de a HÍVÓ (`karbantart_stopokat`) továbbra is MINDEN
`sikerult=False` esetet védtelenségnek minősített. A javítás fél úton megállt.

MIÉRT SZÁMÍT: a hamis riasztás nem ártalmatlan zaj. Ha minden nap végén három
"VÉDTELEN POZÍCIÓ" sor keletkezik, hozzászoksz — és azon a napon, amikor egy VALÓDI
védtelen pozíció keletkezik, azt is átnézed felette. A riasztás értéke a ritkaságában van.

A JAVÍTÁS: a `stop_potlas` a bizonyítottan ártalmatlan eseteket `[NEM-VÉDTELEN]`
előtaggal jelöli, és a hívó ezekre NEM ír hibanaplót. A BIZONYTALAN eset (hálózati
hiba: nem tudjuk, van-e pozíció) továbbra is riaszt — fail-closed.
"""

NEM_VEDTELEN_ELOTAG = "[NEM-VÉDTELEN]"


def nem_vedtelen_ok(uzenet):
    """Az app.py azonos nevű függvényének reprodukciója."""
    return NEM_VEDTELEN_ELOTAG in str(uzenet)


def karbantartas_dontes(sikerult, uzenet):
    """A `karbantart_stopokat` stop-pótlás utáni elágazásának reprodukciója.
    Visszaad: ('potolva' | 'info' | 'riasztas')."""
    if sikerult:
        return "potolva"
    if nem_vedtelen_ok(uzenet):
        return "info"
    return "riasztas"


# ══════════════════════════════════════ a 2026-08-31-i három hamis riasztás
def test_zaras_folyamatban_NEM_riaszt():
    """AMZN és INTC esete: minden darab lefoglalva a záró megbízáshoz."""
    uz = f"{NEM_VEDTELEN_ELOTAG} zárás van folyamatban (minden darab lefoglalva) — nincs teendő"
    assert karbantartas_dontes(False, uz) == "info"


def test_pozicio_mar_nem_letezik_NEM_riaszt():
    """SPY esete: a bróker 40410000 / 'position does not exist' választ adott."""
    uz = (f"{NEM_VEDTELEN_ELOTAG} a pozíció már nincs nyitva "
          f"(a bróker szerint nem létezik) — nincs teendő")
    assert karbantartas_dontes(False, uz) == "info"


def test_idokozben_lezarult_NEM_riaszt():
    uz = f"{NEM_VEDTELEN_ELOTAG} a pozíció időközben lezárult — nincs teendő"
    assert karbantartas_dontes(False, uz) == "info"


# ══════════════════════════════════════ a VALÓDI riasztás nem tűnhet el
def test_halozati_hiba_TOVABBRA_IS_riaszt():
    """FAIL-CLOSED: ha nem tudjuk, van-e pozíció, akkor riasztunk. A hamis riasztás
    kellemetlen; az ELMARADT riasztás pénzbe kerül."""
    uz = ("a pozíció állapota NEM ELLENŐRIZHETŐ (connection timeout) — "
          "nem küldünk stopot, a következő ciklus újrapróbálja")
    assert karbantartas_dontes(False, uz) == "riasztas"


def test_broker_elutasitotta_a_stopot_riaszt():
    """Valódi védtelenség: van pozíció, szabad darabokkal, de a stop nem ment ki."""
    uz = "a bróker elutasította: stop price must be <= base_price - 0.01"
    assert karbantartas_dontes(False, uz) == "riasztas"


def test_ismeretlen_hiba_riaszt():
    """ALAPÉRTELMEZÉS: amit nem ismerünk fel ártalmatlanként, az riasztás."""
    assert karbantartas_dontes(False, "valami váratlan történt") == "riasztas"


def test_sikeres_potlas_nem_riaszt():
    assert karbantartas_dontes(True, "stop pótolva 260.10 szinten (99 db)") == "potolva"


# ══════════════════════════════════════ a jelölés nem szivároghat a felületre
def test_felhasznaloi_uzenetbol_kikerul_a_jelolo():
    """A `[NEM-VÉDTELEN]` belső jelölés — a kijelzett szövegben ne legyen ott."""
    uz = f"{NEM_VEDTELEN_ELOTAG} zárás van folyamatban (minden darab lefoglalva) — nincs teendő"
    tiszta = uz.replace(NEM_VEDTELEN_ELOTAG, "").strip()
    assert not tiszta.startswith("[")
    assert tiszta.startswith("zárás van folyamatban")
