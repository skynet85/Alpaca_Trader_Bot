# tests/test_veto.py
"""Az LLM-vétó és a pontszám-alapú vétó-mentesség tesztjei.

HÁTTÉR: az első éles napon a bot 0 tranzakciót adott, mert az LLM a nap
mindkét trigger-jelzését megvétózta — köztük egy hibátlan 6/6 pontosat.
Ezért kapott a vétó pontszám-küszöböt: nagy meggyőződésnél az LLM puszta
óvatoskodása (KIVÁRÁS) nem blokkol, csak a konkrét ellentétes irány.
"""

import pytest

MAX_PONT = 6


def veto_dontes(a_dontes, a_pont, b_dontes, veto_bypass_kuszob=5,
                veto_ellentmondas_blokkol=True, a_max_pont=MAX_PONT):
    """Az app.py vétó-logikája, izoláltan tesztelve."""
    a_vegleges, a_megjegyzes = a_dontes, ""
    if a_dontes in ("VÉTEL", "ELADÁS"):
        nagy_meggyozodes = a_pont >= veto_bypass_kuszob
        ellentmond = b_dontes in ("VÉTEL", "ELADÁS") and b_dontes != a_dontes

        if nagy_meggyozodes and not (ellentmond and veto_ellentmondas_blokkol):
            a_megjegyzes = f"vétó-mentes ({a_pont}/{a_max_pont} pont)"
        elif ellentmond:
            a_vegleges = "KIVÁRÁS"
            a_megjegyzes = f"LLM vétó (ellentmond: {b_dontes})"
        elif b_dontes == "KIVÁRÁS":
            a_vegleges = "KIVÁRÁS"
            a_megjegyzes = f"LLM vétó (KIVÁRÁS, {a_pont}/{a_max_pont} pont)"
    return a_vegleges, a_megjegyzes


# --------------------------------------- a valódi eset, ami a változást kiváltotta
@pytest.mark.parametrize("pont", [5, 6])
def test_magas_pontszam_atlepi_a_kivaras_vetot(pont):
    """A 2026-07-20-i IWM (6/6) és DIA (5/6) mostantól ÁTMENNE."""
    dontes, megj = veto_dontes("VÉTEL", pont, "KIVÁRÁS")
    assert dontes == "VÉTEL"
    assert "vétó-mentes" in megj


@pytest.mark.parametrize("pont", [3, 4])
def test_alacsony_pontszamnal_a_veto_blokkol(pont):
    dontes, megj = veto_dontes("VÉTEL", pont, "KIVÁRÁS")
    assert dontes == "KIVÁRÁS"
    assert "LLM vétó (KIVÁRÁS" in megj


# ------------------------------------------------------- ellentétes irányú döntés
def test_ellentmondas_magas_pontszamnal_is_blokkol_ha_kertuk():
    dontes, megj = veto_dontes("VÉTEL", 6, "ELADÁS", veto_ellentmondas_blokkol=True)
    assert dontes == "KIVÁRÁS" and "ellentmond" in megj


def test_ellentmondas_atengedheto_ha_kikapcsoljuk():
    dontes, megj = veto_dontes("VÉTEL", 6, "ELADÁS", veto_ellentmondas_blokkol=False)
    assert dontes == "VÉTEL" and "vétó-mentes" in megj


def test_ellentmondas_alacsony_pontszamnal_mindig_blokkol():
    dontes, megj = veto_dontes("VÉTEL", 3, "ELADÁS", veto_ellentmondas_blokkol=False)
    assert dontes == "KIVÁRÁS" and "ellentmond" in megj


# ------------------------------------------------------------------- egyetértés
@pytest.mark.parametrize("pont", [1, 3, 5, 6])
def test_egyetertes_mindig_atmegy(pont):
    assert veto_dontes("VÉTEL", pont, "VÉTEL")[0] == "VÉTEL"


def test_short_irany_is_mukodik():
    assert veto_dontes("ELADÁS", 6, "KIVÁRÁS")[0] == "ELADÁS"
    assert veto_dontes("ELADÁS", 6, "VÉTEL")[0] == "KIVÁRÁS"


# ------------------------------------------------------------- küszöb-viselkedés
def test_kuszob_kikapcsolva_a_veto_mindig_ervenyes():
    """A küszöb MAX+1 -> a mentesség sosem lép életbe (régi viselkedés)."""
    assert veto_dontes("VÉTEL", 6, "KIVÁRÁS", veto_bypass_kuszob=MAX_PONT + 1)[0] == "KIVÁRÁS"


def test_kuszob_1_eseten_a_veto_soha_nem_blokkol_kivarasnal():
    assert veto_dontes("VÉTEL", 1, "KIVÁRÁS", veto_bypass_kuszob=1)[0] == "VÉTEL"


def test_kivaras_jelzes_erintetlen():
    """Ha az A ág eleve KIVÁRÁST mond, a vétó nem csinál semmit."""
    assert veto_dontes("KIVÁRÁS", 2, "VÉTEL") == ("KIVÁRÁS", "")


def test_kuszob_hatareset():
    """Pontosan a küszöbön már mentes."""
    assert veto_dontes("VÉTEL", 5, "KIVÁRÁS", veto_bypass_kuszob=5)[0] == "VÉTEL"
    assert veto_dontes("VÉTEL", 4, "KIVÁRÁS", veto_bypass_kuszob=5)[0] == "KIVÁRÁS"
