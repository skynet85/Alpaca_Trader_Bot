"""
test_szint3.py — a 3. szintű funkciók bekötésének tesztje: EOD zárás, napi $ stop,
eszközosztály-váltó, LLM A/B (graceful), screener, elemző eszközök, értesítés.

Futtatás (a backend/ mappából):  python tests/test_szint3.py
"""

import asyncio
import os
import sys
import pathlib
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
os.environ.setdefault("KERESKEDO_DB", os.path.join(tempfile.gettempdir(), "kv2_szint3.db"))
if os.path.exists(os.environ["KERESKEDO_DB"]):
    os.remove(os.environ["KERESKEDO_DB"])


class Cfg:
    trading_mode = "mock"; ciklus_masodperc = 2; min_score = 4; kockazat_pct = 1.0
    max_parhuzamos_pozicio = 3; alpaca_api_key = ""; alpaca_secret_key = ""


def _motor():
    from app.engine import Motor
    return Motor(Cfg())


def test_eszkozosztaly_szures():
    m = _motor()
    m.params.auto_kripto = False
    m.params.eszkozosztaly = "kripto"
    assert all("/" in s for s in m._aktiv_watchlist())
    m.params.eszkozosztaly = "reszveny"
    assert all("/" not in s for s in m._aktiv_watchlist())
    m.params.eszkozosztaly = "mind"
    assert len(m._aktiv_watchlist()) == len(m.watchlist)
    print("  ✔ eszközosztály-szűrés (mind/részvény/kriptó)")


def test_napi_dollar_stop():
    import datetime as dt
    m = _motor()
    m.params.napi_max_veszteseg_usd = 200
    m._nap = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    m._napi_realizalt = -250
    m._napi_ellenoriz()
    assert m._nap_leallt is True
    assert asyncio.run(m._belepeseket_keres()) is False
    print("  ✔ napi $ stop: -250 vs -200 limit → leáll")


def test_llm_graceful_offline():
    import app.llm as llm
    assert llm.elerheto() is False, "offline az LLM nem lehet elérhető"
    assert llm.b_ag_dontes("QQQ", "", {"rsi": 55}, "VÉTEL", 100000) is None
    # a motor llm_szuro=True mellett is fut
    m = _motor(); m.params.llm_szuro = True
    asyncio.run(m.egy_ciklus())
    print("  ✔ LLM offline graceful: b_ag None, a motor fut tovább")


def test_llm_veto_hat():
    import core.pipeline as pl
    jel = pl.Jel(symbol="X", ervenyes=True, dontes="VÉTEL", pont=3, max_pont=6,
                 ar=100, elo_ar=100, atr=1, is_crypto=False)
    d = pl.vegleges_dontes(jel, 100000, pl.Parameterek(min_score=1), b_dontes="KIVÁRÁS")
    assert d.dontes == "KIVÁRÁS", "a B ág vétójának hatnia kell alacsony pontnál"
    print("  ✔ LLM A/B vétó: VÉTEL(3) + B:KIVÁRÁS → KIVÁRÁS")


def test_screener_szur():
    m = _motor()
    reszletek = m.screener_futtat(hozzaad=False)
    at = [r["symbol"] for r in reszletek if r["atengedve"]]
    ki = [r["symbol"] for r in reszletek if not r["atengedve"]]
    assert "NVDA" in at and "INLF" in ki and "ZCMD" in ki
    print(f"  ✔ screener: {len(at)} átengedve, {len(ki)} kiszűrve (INLF/ZCMD kiesik)")


def test_backtest_es_attribution():
    import core.backtest as bt
    from app.marketdata import MockData
    df = MockData().bars("QQQ")
    r = bt.backtest(df, min_score=3)
    assert r is not None and "metrics" in r and "equity" in r
    assert len(r["equity"]) > 100
    # attribution sweep: 1..6 mind lefut
    hozamok = []
    for ms in range(1, 7):
        rr = bt.backtest(df, min_score=ms)
        assert rr is not None
        hozamok.append(rr["metrics"]["teljes_hozam_pct"])
    assert len(hozamok) == 6
    print(f"  ✔ backtest + attribution: {r['metrics']['trade_szam']} trade, "
          f"6 pontszám-küszöb kiértékelve")


def test_ertesites_rogzul():
    import app.notifications as notif
    notif.belepes("QQQ", "VÉTEL", 10, 705, 700, 715)
    u = notif.utolso()
    assert u and u[0]["cim"].startswith("Belépés")
    print("  ✔ értesítés: belépés rögzül a pufferbe")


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
