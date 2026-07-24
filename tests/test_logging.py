# tests/test_logging.py
"""A naplózás és a pozíció-állapot tesztjei."""

import os

import pytest

import position_state as ps
import trade_logger as tl

INDIK = dict(rsi=55.2, adx=27.1, atr=1.85, atr_pct=0.44, macd=0.31,
             macd_signal=0.25, sma50=511.2, sma200=498.7, volumen=4200, vol_atlag=3100)


# ------------------------------------------------------------------- naplózás
def test_dontes_naplozas_indikatorokkal(ideiglenes_logdir):
    tl.log_decision("A", "QQQ", 512.34, "VÉTEL", 5, 505.1, 525.9, True, "", 5, 6, INDIK)
    df = tl.load_trades("A")
    assert len(df) == 1
    sor = df.iloc[0]
    assert sor["dontes"] == "VÉTEL" and sor["pont"] == 5
    assert sor["rsi"] == 55.2 and sor["adx"] == 27.1 and sor["atr_pct"] == 0.44


def test_hianyzo_indikator_ures_mezo(ideiglenes_logdir):
    tl.log_decision("A", "QQQ", 100.0, "KIVÁRÁS")
    df = tl.load_trades("A")
    assert len(df) == 1 and df.iloc[0]["dontes"] == "KIVÁRÁS"


def test_agak_kulon_fajlba(ideiglenes_logdir):
    tl.log_decision("A", "QQQ", 100.0, "VÉTEL", 1, 98, 104, indik=INDIK)
    tl.log_decision("B", "QQQ", 100.0, "ELADÁS", 1, 102, 96, indik=INDIK)
    assert len(tl.load_trades("A")) == 1 and len(tl.load_trades("B")) == 1
    assert tl.load_trades("B").iloc[0]["dontes"] == "ELADÁS"


def test_llm_naplo_tobbsoros_valasz(ideiglenes_logdir):
    tl.log_llm("QQQ", "Kockazat_Kezelo", "prompt szöveg", "DÖNTÉS: VÉTEL\ntöbbsoros\nválasz")
    df = tl.load_llm()
    assert len(df) == 1 and "többsoros" in df.iloc[0]["valasz"]


def test_equity_es_hiba_naplo(ideiglenes_logdir):
    tl.log_equity(100_000.0, 45_000.0)
    tl.log_equity(100_150.5, 44_800.0)
    tl.log_error("QQQ", "Teszthiba")
    assert len(tl.load_equity()) == 2
    assert tl.load_equity()["portfolio_ertek"].iloc[-1] == 100_150.5
    assert len(tl.load_errors()) == 1


def test_sema_valtas_forgatja_a_regi_fajlt(ideiglenes_logdir):
    """Régi fejlécű napló nem vész el, hanem átnevezve megmarad."""
    regi = os.path.join(str(ideiglenes_logdir), "trades_C.csv")
    with open(regi, "w", encoding="utf-8") as f:
        f.write("idopont,ag,symbol,regi_mezo\n2026-01-01,C,QQQ,x\n")
    tl.log_decision("C", "SPY", 430.0, "VÉTEL", 1, 428, 435)
    forgatott = [f for f in os.listdir(str(ideiglenes_logdir)) if "regi_" in f]
    assert len(forgatott) == 1
    assert len(tl.load_trades("C")) == 1


def test_hianyzo_naplo_ures_dataframe(monkeypatch, tmp_path):
    monkeypatch.setattr(tl, "LOG_DIR", str(tmp_path / "nincs_ilyen"))
    assert tl.load_trades("A").empty and tl.load_equity().empty and tl.load_llm().empty


# -------------------------------------------------------------- pozíció-állapot
@pytest.fixture
def allapot(tmp_path, monkeypatch):
    monkeypatch.setattr(ps, "ALLAPOT_FAJL", str(tmp_path / "pozicio_allapot.json"))
    return ps


def test_belepes_mentese(allapot):
    allapot.belepes_mentese("QQQ", "long", 500.0, 3.0, 494.0)
    a = allapot.betolt("QQQ")
    assert a["oldal"] == "long" and a["entry_atr"] == 3.0 and a["extremum"] == 500.0


def test_extremum_long_csak_nohet(allapot):
    allapot.belepes_mentese("QQQ", "long", 500.0, 3.0, 494.0)
    allapot.extremum_frissites("QQQ", 505.0)
    allapot.extremum_frissites("QQQ", 502.0)
    assert allapot.betolt("QQQ")["extremum"] == 505.0


def test_extremum_short_csak_csokkenhet(allapot):
    allapot.belepes_mentese("TSLA", "short", 200.0, 4.0, 208.0)
    allapot.extremum_frissites("TSLA", 195.0)
    allapot.extremum_frissites("TSLA", 198.0)
    assert allapot.betolt("TSLA")["extremum"] == 195.0


def test_lezart_pozicio_takaritasa(allapot):
    """A lezárt pozíció állapota takarítódik — de csak a türelmi idő után.
    (A türelmi idő védi a frissen beküldött megbízást a kitöltési késés alatt;
    lásd tests/test_allapot_megorzes.py.)"""
    allapot.belepes_mentese("QQQ", "long", 500.0, 3.0, 494.0)
    allapot.belepes_mentese("TSLA", "short", 200.0, 4.0, 208.0)
    assert allapot.tisztitas({"QQQ"}, turelmi_ido_mp=0) == ["TSLA"]
    assert allapot.betolt("TSLA") is None and allapot.betolt("QQQ") is not None


def test_ismeretlen_szimbolum_none(allapot):
    assert allapot.betolt("NINCS") is None
    assert allapot.extremum_frissites("NINCS", 100.0) is None


def test_allapot_perzisztal_lemezre(allapot):
    allapot.belepes_mentese("QQQ", "long", 500.0, 3.0, 494.0)
    allapot.stop_frissites("QQQ", 499.0)
    assert allapot.betolt("QQQ")["stop"] == 499.0  # újraolvasás fájlból
