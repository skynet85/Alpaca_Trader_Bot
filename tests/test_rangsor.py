# tests/test_rangsor.py
"""A pozíció-helyek kiosztásának tesztjei.

HÁTTÉR: korábban a végrehajtás a szimbólum-hurokban, azonnal történt. Ezért a
termékek LISTA-SORRENDJE döntötte el, ki kapja a szabad pozíció-helyeket —
egy 4/6 pontos AAPL elvihette az utolsó helyet egy később sorra kerülő 6/6
pontos NVDA elől. Mostantól a ciklus végén, PONTSZÁM szerinti rangsorban
történik a kiosztás.
"""

import pytest


def kioszt(eredmenyek, max_pozicio, nyitott=None):
    """Az app.py kiosztási logikája, izoláltan.
    Visszaad: (végrehajtott szimbólumok sorrendben, kimaradtak)."""
    nyitott = dict(nyitott or {})
    jeloltek = [e for e in eredmenyek if e.get("jelolt")]
    jeloltek.sort(key=lambda e: (e["a_pont"], e["v_qty"] * e["ar"]), reverse=True)
    szabad = max(0, max_pozicio - len(nyitott))
    vegrehajtott, kimaradt = [], []
    for e in jeloltek:
        if e["symbol"] in nyitott:
            kimaradt.append(e["symbol"])
            continue
        if szabad <= 0:
            kimaradt.append(e["symbol"])
            continue
        vegrehajtott.append(e["symbol"])
        nyitott[e["symbol"]] = None
        szabad -= 1
    return vegrehajtott, kimaradt


def J(symbol, pont, jelolt=True, qty=10, ar=100.0):
    return {"symbol": symbol, "a_pont": pont, "jelolt": jelolt, "v_qty": qty, "ar": ar}


# ---------------------------------------------- a hiba, ami a változást kiváltotta
def test_a_jobb_pontszam_nyer_nem_a_lista_sorrend():
    """AAPL előrébb van a listában, de az NVDA pontszáma jobb -> NVDA nyer."""
    er = [J("AAPL", 4), J("MSFT", 3), J("NVDA", 6)]
    vh, ki = kioszt(er, max_pozicio=1)
    assert vh == ["NVDA"], f"a legjobb pontszámúnak kell nyernie, kapott: {vh}"
    assert set(ki) == {"AAPL", "MSFT"}


def test_tobb_hely_pontszam_sorrendben_telik():
    er = [J("AAPL", 4), J("MSFT", 3), J("NVDA", 6), J("QQQ", 5)]
    vh, _ = kioszt(er, max_pozicio=3)
    assert vh == ["NVDA", "QQQ", "AAPL"]


def test_azonos_pontszamnal_a_nagyobb_kitettseg_nyer():
    """Döntetlennél a nagyobb pozícióérték (erősebb meggyőződés) megy előre."""
    er = [J("A", 5, qty=5, ar=100.0), J("B", 5, qty=20, ar=100.0)]
    vh, _ = kioszt(er, max_pozicio=1)
    assert vh == ["B"]


# ----------------------------------------------------------------- korlátok
def test_meglevo_pozicio_foglalja_a_helyet():
    er = [J("NVDA", 6), J("AAPL", 5)]
    vh, ki = kioszt(er, max_pozicio=2, nyitott={"IWM": None})
    assert vh == ["NVDA"] and ki == ["AAPL"]


def test_mar_nyitott_termek_kimarad():
    er = [J("NVDA", 6), J("AAPL", 5)]
    vh, ki = kioszt(er, max_pozicio=3, nyitott={"NVDA": None})
    assert vh == ["AAPL"] and ki == ["NVDA"]


def test_betelt_limit_eseten_semmi():
    er = [J("NVDA", 6)]
    vh, ki = kioszt(er, max_pozicio=2, nyitott={"A": None, "B": None})
    assert vh == [] and ki == ["NVDA"]


def test_nem_jelolt_kimarad():
    """Guard által blokkolt termék nem kerül a rangsorba, hiába magas a pontja."""
    er = [J("NVDA", 6, jelolt=False), J("AAPL", 3)]
    vh, _ = kioszt(er, max_pozicio=3)
    assert vh == ["AAPL"]


def test_nincs_jelolt():
    assert kioszt([J("A", 5, jelolt=False)], max_pozicio=3) == ([], [])


def test_ures_lista():
    assert kioszt([], max_pozicio=3) == ([], [])


@pytest.mark.parametrize("limit", [1, 2, 3, 5, 10])
def test_sosem_lep_tul_a_limiten(limit):
    er = [J(f"S{i}", i % 7) for i in range(20)]
    vh, _ = kioszt(er, max_pozicio=limit)
    assert len(vh) <= limit


def test_egy_termek_egyszer_kap_helyet():
    er = [J("NVDA", 6), J("AAPL", 5), J("QQQ", 4)]
    vh, _ = kioszt(er, max_pozicio=5)
    assert len(vh) == len(set(vh))
