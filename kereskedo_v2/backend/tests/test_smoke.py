"""
test_smoke.py — a backend füst-tesztje: a SZERVERRÉTEG teljes láncát futtatja
mock-módban, valódi core logikával. Nem a core-t teszteli (azt a v1 508
tesztje fedi), hanem hogy a döntés → végrehajtás → pozíciókezelés → perzisztencia
összeáll és értelmes eredményt ad.

Futtatás (a backend/ mappából):  python tests/test_smoke.py
"""

import asyncio
import os
import sys
import pathlib
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
# a teszt-DB legyen helyi lemezen (áthidalt fájlrendszeren a SQLite hibázhat)
os.environ.setdefault("KERESKEDO_DB", os.path.join(tempfile.gettempdir(), "kereskedo_smoke.db"))
if os.path.exists(os.environ["KERESKEDO_DB"]):
    os.remove(os.environ["KERESKEDO_DB"])


class Cfg:
    trading_mode = "mock"; ciklus_masodperc = 2; min_score = 4; kockazat_pct = 1.0
    max_parhuzamos_pozicio = 3; alpaca_api_key = ""; alpaca_secret_key = ""


def test_core_importalhato_alpaca_nelkul():
    import core.pipeline, core.jeloltek, core.strategy, core.orders  # noqa: F401
    print("  ✔ a core csomag importálható alpaca nélkül")


def test_adat_es_pipeline():
    from app.marketdata import MockData
    import core.strategy as strat, core.pipeline as pl
    md = MockData()
    df = strat.add_indicators(md.bars("QQQ"))
    assert len(df) >= 210 and "atr" in df and "sma200" in df
    jel = pl.szabaly_jel(df, "QQQ", pl.Parameterek(min_score=1))
    assert jel.ervenyes, "a pipeline nem futott le a szintetikus adaton"
    print(f"  ✔ a valódi pipeline fut a szintetikus adaton (QQQ: {jel.dontes})")


def test_teljes_ciklus_vegrehajtassal():
    """A motor több ciklust futtat: nyílnak pozíciók, mozdulnak a stopok,
    zárulnak ügyletek, és mindez a DB-be kerül — realisztikus P/L-lel."""
    from app.engine import Motor
    import app.store as store

    motor = Motor(Cfg())

    async def fut():
        for _ in range(15):
            await motor.egy_ciklus()

    asyncio.run(fut())
    st = motor.statusz_modell()
    assert st.ciklusok == 15 and st.mod == "mock"

    poz = motor._poz_modell()
    assert len(poz) >= 1, "egyetlen pozíció sem nyílt 15 ciklus alatt"
    for p in poz:
        assert p.stop_a_brokernel, f"{p.symbol} pozíción nincs stop"
        assert p.symbol and p.qty > 0

    # realisztikus portfólió (nem szökött el ±10 000-be a régi árugrás-hiba miatt)
    assert st.portfolio_ertek is not None and 90_000 < st.portfolio_ertek < 110_000, \
        f"irreális portfólió-érték: {st.portfolio_ertek}"

    jel = motor._jeloltek_modell()
    assert len(jel) >= 5
    stat = store.statisztika()
    print(f"  ✔ 15 ciklus: {len(poz)} nyitott pozíció, {stat['ugyletek']} lezárt ügylet, "
          f"portfólió ${st.portfolio_ertek:,.0f}")


def test_jeloltszuro_a_szerveren_at():
    import core.jeloltek as jlt
    assert jlt.megfelel(jlt.metrikak("INLF", 4.5, volumen=0.09e6, atr=0.6))[0] is False
    assert jlt.megfelel(jlt.metrikak("QQQ", 705, volumen=537e3, atr=1.5))[0] is True
    print("  ✔ a jelöltszűrő a szerveren át is helyesen dönt")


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
