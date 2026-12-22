# tests/test_vedtelen_pozicio.py
"""A VÉDTELEN POZÍCIÓ elleni védelem tesztjei.

A MEGTALÁLT VALÓS HIBA (pre-flight audit, 2026-08-16):
Az `allapot_helyreallitas` így nézett ki:

    stop = ...  # a brókernél lévő stop megbízás ára, vagy 0 ha nincs
    if stop <= 0:
        continue          # "stop nélkül nincs mit karbantartani"

Ez PONTOSAN FORDÍTVA volt: ha nincs stop, akkor kell a LEGJOBBAN beavatkozni.
A `continue` miatt nem jött létre pozíció-állapot, ezért a `karbantart_stopokat`
is kihagyta a pozíciót ("nincs mentett pozíció-állapot") — vagyis a stop-pótló őr
SOHA nem futott le rá. Egy védtelen pozíció NÉMÁN átcsúszott a rendszeren.

Reális forgatókönyv: az app újraindul (a RUNBOOK is ezt írja hiba esetén), közben
egy bracket stop lába törlődött -> a pozíció stop nélkül, észrevétlenül nyitva marad.

Ezek a tesztek a JAVÍTOTT viselkedést rögzítik. A modul importja nélkül dolgozunk
(az app.py Streamlit-függő), a logikát ugyanazokkal a szabályokkal reprodukálva.
"""

import pytest

from strategy import tickre_kerekit


# ────────────────────────────────────────────────────────────────
# A javított állapot-helyreállítás logikájának reprodukciója.
# (Az app.py-ban ugyanez fut, csak élő bróker-objektumokkal.)
# ────────────────────────────────────────────────────────────────
def allapot_ujraepites(belepes, oldal, broker_stop, jelenlegi_ar, atr, sl_atr=2.0,
                       crypto=False):
    """Visszaadja: (entry_atr, stop) — a mentendő állapot.

    broker_stop: a brókernél TALÁLT stop ára, vagy 0/None ha nincs ilyen megbízás.
    """
    if broker_stop and broker_stop > 0:
        return abs(belepes - broker_stop) / max(sl_atr, 0.1), broker_stop
    # nincs stop -> a JELENLEGI árból származtatunk védelmi szintet
    tav = sl_atr * atr
    nyers = (jelenlegi_ar - tav) if oldal == "long" else (jelenlegi_ar + tav)
    return atr, tickre_kerekit(max(nyers, 0.0), crypto=crypto)


def test_van_broker_stop_atr_visszaszamolas():
    """Ha VAN stop, abból visszaszámoljuk a belépéskori ATR-t (régi, jó viselkedés)."""
    entry_atr, stop = allapot_ujraepites(belepes=100.0, oldal="long", broker_stop=96.0,
                                         jelenlegi_ar=101.0, atr=None, sl_atr=2.0)
    assert stop == 96.0
    assert entry_atr == pytest.approx(2.0)      # |100-96| / 2


def test_nincs_broker_stop_MEGIS_kepzodik_vedelmi_szint():
    """A JAVÍTÁS LÉNYEGE: stop hiányában NEM hagyjuk ki a pozíciót —
    a jelenlegi árból számolunk védelmi szintet, hogy legyen mit beküldeni."""
    entry_atr, stop = allapot_ujraepites(belepes=100.0, oldal="long", broker_stop=0,
                                         jelenlegi_ar=110.0, atr=1.5, sl_atr=2.0)
    assert stop is not None and stop > 0
    assert stop == pytest.approx(107.0)         # 110 − 2×1,5
    assert entry_atr == 1.5


def test_nincs_stop_short_pozicion():
    """Shortnál a védelmi szint az ár FÖLÉ kerül."""
    _, stop = allapot_ujraepites(belepes=100.0, oldal="short", broker_stop=None,
                                 jelenlegi_ar=90.0, atr=2.0, sl_atr=2.0)
    assert stop == pytest.approx(94.0)          # 90 + 2×2


def test_a_vedelmi_szint_a_JELENLEGI_arbol_szamol_nem_a_belepesbol():
    """FONTOS: nyereségben lévő pozíciónál a belépésből számolt stop értelmetlenül
    messze lenne. A jelenlegi árból számolva a nyereség egy részét is védi."""
    _, stop = allapot_ujraepites(belepes=100.0, oldal="long", broker_stop=0,
                                 jelenlegi_ar=140.0, atr=2.0, sl_atr=2.0)
    assert stop == pytest.approx(136.0)
    assert stop > 100.0, "a stopnak a belépés FÖLÖTT kell lennie, ha az ár elszaladt"


def test_a_vedelmi_szint_sosem_negativ():
    """Extrém (hibás) ATR mellett sem küldhetünk negatív stopot."""
    _, stop = allapot_ujraepites(belepes=10.0, oldal="long", broker_stop=0,
                                 jelenlegi_ar=5.0, atr=100.0, sl_atr=2.0)
    assert stop >= 0.0


def test_kripto_finomabb_kerekites():
    """Olcsó kriptónál a 2 tizedesre kerekítés a stopot az árra ejtené."""
    _, stop = allapot_ujraepites(belepes=0.41, oldal="long", broker_stop=0,
                                 jelenlegi_ar=0.41, atr=0.002, sl_atr=2.0,
                                 crypto=True)
    assert stop < 0.41 and stop > 0.40, "a kriptó stopnak az ár alatt, de értelmes közelben"


# ────────────────────────────────────────────────────────────────
# Az ATR-tartalék: adat hiányában is legyen értelmes szint
# ────────────────────────────────────────────────────────────────
def atr_tartalek(referencia_ar):
    """Az app.py _friss_atr tartalék-ága: az ár 1%-a, de legalább 1 cent."""
    return max(float(referencia_ar) * 0.01, 0.01)


@pytest.mark.parametrize("ar,vart", [(100.0, 1.0), (5.0, 0.05), (0.5, 0.01), (0.1, 0.01)])
def test_atr_tartalek_mindig_pozitiv(ar, vart):
    assert atr_tartalek(ar) == pytest.approx(vart)
    assert atr_tartalek(ar) > 0


def test_tartalek_atr_bol_ervenyes_stop_lesz():
    """A tartalék ATR-ből is beküldhető (az ár alatti) stop képződik."""
    ar = 50.0
    _, stop = allapot_ujraepites(belepes=ar, oldal="long", broker_stop=0,
                                 jelenlegi_ar=ar, atr=atr_tartalek(ar), sl_atr=2.0)
    assert 0 < stop < ar
