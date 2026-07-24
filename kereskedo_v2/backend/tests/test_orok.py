"""
test_orok.py — a 8 kockázati/időzítési őr BEKÖTÉSÉNEK tesztje.

Nem az őrök belső logikáját teszteli (azt a v1 508 tesztje fedi), hanem hogy a
motor TÉNYLEGESEN meghívja őket, és a hatásuk érvényesül. A v2 első változatában
ezek a függvények a core-ban ott voltak, de a motor nem hívta őket — ez a teszt
őrködik, hogy ne csússzanak vissza inaktívba.

Futtatás (a backend/ mappából):  python tests/test_orok.py
"""

import asyncio
import ast
import os
import sys
import pathlib
import tempfile
import datetime as dt

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
os.environ.setdefault("KERESKEDO_DB", os.path.join(tempfile.gettempdir(), "kv2_orok_test.db"))
if os.path.exists(os.environ["KERESKEDO_DB"]):
    os.remove(os.environ["KERESKEDO_DB"])

import core.strategy as strat
import core.assets as assets


class Cfg:
    trading_mode = "mock"; ciklus_masodperc = 2; min_score = 4; kockazat_pct = 1.0
    max_parhuzamos_pozicio = 3; alpaca_api_key = ""; alpaca_secret_key = ""


OROK = [
    ("session_szuro", "strat.session_ok"),
    ("korrelacio_szuro", "strat.korrelacios_konfliktus"),
    ("earnings_blackout", "strat.blackout_aktiv"),
    ("ido_kilepes", "strat.ido_alapu_kilepes_sim"),
    ("napi_limit", "strat.napi_limitek"),
    ("makro_rezsim", "ds.macro_rezsim"),
    ("spread_szuro", "ex.spread_ok"),
    ("limit_ar", "ex.belepesi_limit_ar"),
]


def test_mind_a_8_or_hivva_van_a_motorban():
    """AST-ellenőrzés: az engine.py forrásában szerepel mind a 8 hívás."""
    forras = (pathlib.Path(__file__).resolve().parent.parent / "app" / "engine.py").read_text(encoding="utf-8")
    hianyzik = [nev for nev, hivas in OROK if hivas not in forras]
    assert not hianyzik, f"nincs bekötve: {hianyzik}"
    print("  ✔ mind a 8 őr hívása szerepel az engine.py-ban")


def test_session_or_hatasa():
    ejjel = dt.datetime(2026, 7, 23, 3, 0, tzinfo=dt.timezone.utc)     # NY 03:00
    assert strat.session_ok(ejjel) is False, "éjszaka a részvény nem léphet be"
    print("  ✔ session-szűrő: éjszaka blokkol")


def test_korrelacio_or_hatasa():
    konf, _ = strat.korrelacios_konfliktus("QQQ", {"SPY"}, assets.KORRELACIOS_CSOPORTOK)
    assert konf is True, "QQQ és SPY egy korrelációs csoport"
    print("  ✔ korreláció-szűrő: QQQ↔SPY ütközés")


def test_napi_limit_leallitja_a_belepest():
    """A motor leáll a mai belépésekkel, ha a napi veszteséglimit kimerült."""
    from app.engine import Motor
    m = Motor(Cfg())
    m._nap = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    m._napi_realizalt = -999_999.0
    m._napi_ellenoriz()
    assert m._nap_leallt is True
    tortent = asyncio.run(m._belepeseket_keres())
    assert tortent is False, "napi limit után is belépett"
    print("  ✔ napi limit: kimerülés után nincs új belépés")


def test_makro_panik_tiltja_a_belepest():
    from app.engine import Motor
    m = Motor(Cfg())
    m._rezsim = {"rezsim": "PÁNIK", "kockazat_szorzo": 0.0}
    tortent = asyncio.run(m._belepeseket_keres())
    assert tortent is False, "pánikban (szorzó 0) nem szabad belépni"
    print("  ✔ makró pánik: 0 szorzónál nincs belépés")


def test_ido_alapu_kilepes_zar():
    """Ha a pozíció túllépi az idő-limitet, a motor zárja."""
    from app.engine import Motor
    m = Motor(Cfg())
    m.params.ido_kilepes_perc = 1
    asyncio.run(m.egy_ciklus())          # nyílik pozíció + belépés-idő rögzül
    for s in list(m._belepes_ido.keys()):
        m._belepes_ido[s] = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=5)
    nyitva_elotte = len(m._poz_biztos())
    asyncio.run(m._poziciokat_kezel())
    nyitva_utana = len(m._poz_biztos())
    assert nyitva_elotte >= 1 and nyitva_utana < nyitva_elotte, \
        f"az időalapú kilépés nem zárt (előtte {nyitva_elotte}, utána {nyitva_utana})"
    print(f"  ✔ időalapú kilépés: {nyitva_elotte} → {nyitva_utana} pozíció")


if __name__ == "__main__":
    hibak = 0
    for nev, fn in list(globals().items()):
        if nev.startswith("test_") and callable(fn):
            try:
                fn()
            except AssertionError as e:
                print(f"  ✘ {nev}: {e}"); hibak += 1
            except Exception as e:
                import traceback; traceback.print_exc()
                print(f"  ✘ {nev}: {type(e).__name__}: {e}"); hibak += 1
    print("\n" + ("MIND ZÖLD" if not hibak else f"{hibak} BUKOTT"))
    sys.exit(1 if hibak else 0)
