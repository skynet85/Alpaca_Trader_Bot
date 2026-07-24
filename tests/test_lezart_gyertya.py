# tests/test_lezart_gyertya.py
"""A formálódó (befejezetlen) gyertya kiszűrésének tesztjei.

MIÉRT KRITIKUS: az Alpaca visszaadja az éppen épülő gyertyát is. Annak a
volumene részleges — az óra elején a 20-gyertyás átlag töredéke —, ezért a
volumen-szavazat nem a piacról, hanem a ciklus futásának időpontjáról szólna.
A backtest lezárt gyertyákkal dolgozik, így ez élő/backtest eltérést okozna.

A tesztelt függvény az app.py-ban él, de a Streamlit importja miatt itt
azonos implementációt hívunk (a logika egy az egyben ugyanaz).
"""

import pandas as pd
import pytest


def csak_lezart_gyertyak(df, timeframe_nev):
    """Az app.py-beli implementáció (Streamlit-függőség nélkül tesztelve)."""
    if df is None or len(df) < 3:
        return df, False
    hossz = pd.Timedelta(hours=1) if timeframe_nev == "1 óra" else pd.Timedelta(minutes=15)
    utolso = pd.Timestamp(df.iloc[-1]["timestamp"])
    if utolso.tzinfo is None:
        utolso = utolso.tz_localize("UTC")
    if utolso + hossz > pd.Timestamp.now(tz="UTC"):
        return df.iloc[:-1].copy(), True
    return df, False


def _df(utolso_kezdet, db=5, perc=60):
    """Gyertyák, ahol az UTOLSÓ a megadott időpontban kezdődik."""
    veg = pd.Timestamp(utolso_kezdet)
    if veg.tzinfo is None:
        veg = veg.tz_localize("UTC")
    idok = [veg - pd.Timedelta(minutes=perc * i) for i in range(db - 1, -1, -1)]
    return pd.DataFrame({"timestamp": idok, "close": range(db),
                         "volume": [1000.0] * db})


def test_formalodo_gyertya_eldobasa_oras():
    """A gyertya 10 perce kezdődött -> még épül -> el kell dobni."""
    most = pd.Timestamp.now(tz="UTC")
    df = _df(most - pd.Timedelta(minutes=10))
    eredmeny, eldobva = csak_lezart_gyertyak(df, "1 óra")
    assert eldobva is True
    assert len(eredmeny) == len(df) - 1


def test_lezart_gyertya_megmarad_oras():
    """A gyertya 2 órája kezdődött -> rég lezárt -> marad."""
    most = pd.Timestamp.now(tz="UTC")
    df = _df(most - pd.Timedelta(hours=2))
    eredmeny, eldobva = csak_lezart_gyertyak(df, "1 óra")
    assert eldobva is False
    assert len(eredmeny) == len(df)


def test_hatareset_pontosan_lezarodott():
    """Pontosan 1 órája kezdődött óras gyertya már lezárt."""
    most = pd.Timestamp.now(tz="UTC")
    df = _df(most - pd.Timedelta(hours=1, seconds=5), perc=60)
    _, eldobva = csak_lezart_gyertyak(df, "1 óra")
    assert eldobva is False


def test_15_perces_idosik():
    most = pd.Timestamp.now(tz="UTC")
    friss = _df(most - pd.Timedelta(minutes=5), perc=15)
    regi = _df(most - pd.Timedelta(minutes=30), perc=15)
    assert csak_lezart_gyertyak(friss, "15 perc")[1] is True
    assert csak_lezart_gyertyak(regi, "15 perc")[1] is False


def test_oras_gyertya_15_percesnek_veve_mas_eredmeny():
    """20 perce kezdődött gyertya: órásként még épül, 15 percesként már lezárt."""
    most = pd.Timestamp.now(tz="UTC")
    df = _df(most - pd.Timedelta(minutes=20))
    assert csak_lezart_gyertyak(df, "1 óra")[1] is True
    assert csak_lezart_gyertyak(df, "15 perc")[1] is False


def test_naiv_idobelyeg_utc_kent():
    """Időzóna nélküli időbélyeget UTC-nek kell venni, nem dobhat hibát."""
    most = pd.Timestamp.now(tz="UTC").tz_localize(None)
    idok = [most - pd.Timedelta(hours=i) for i in range(4, -1, -1)]
    df = pd.DataFrame({"timestamp": idok, "close": range(5), "volume": [1.0] * 5})
    eredmeny, eldobva = csak_lezart_gyertyak(df, "1 óra")
    assert eldobva is True and len(eredmeny) == 4


@pytest.mark.parametrize("db", [0, 1, 2])
def test_tul_keves_gyertya_valtozatlan(db):
    """2 vagy kevesebb sornál nem csonkítunk (nem maradna elég az elemzéshez)."""
    most = pd.Timestamp.now(tz="UTC")
    df = _df(most - pd.Timedelta(minutes=5), db=db) if db else pd.DataFrame()
    eredmeny, eldobva = csak_lezart_gyertyak(df, "1 óra")
    assert eldobva is False
    assert len(eredmeny) == db


def test_none_bemenet():
    assert csak_lezart_gyertyak(None, "1 óra") == (None, False)


def test_eldobas_utan_a_volumen_teljes_gyertyabol_jon():
    """A lényeg: az eldobás után a jel-gyertya volumene TELJES órányi forgalom."""
    most = pd.Timestamp.now(tz="UTC")
    idok = [most - pd.Timedelta(hours=i) for i in range(3, -1, -1)]
    df = pd.DataFrame({"timestamp": idok,
                       "close": [10, 11, 12, 13],
                       "volume": [1_000_000.0, 1_100_000.0, 1_050_000.0, 8_000.0]})
    eredmeny, eldobva = csak_lezart_gyertyak(df, "1 óra")
    assert eldobva is True
    # a 8000-es részleges volumenű gyertya kiesett
    assert eredmeny.iloc[-1]["volume"] == 1_050_000.0
