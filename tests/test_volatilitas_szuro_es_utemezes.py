# tests/test_volatilitas_szuro_es_utemezes.py
"""A 2026-11-14-i két fejlesztés regressziós tesztjei.

1) MINIMÁLIS VOLATILITÁS-SZŰRŐ (jeloltek.MIN_ATR_PCT)
   A teljes futási történetben (141 valós kötés) ahol a 15 perces ATR az ár
   0,45%-a alatt volt, a 45 kötés átlaga −0,28R (mindkét félévben), felette +0,08R.
   Ígéretes, nem bizonyított — ezért kapcsolható, és a kiszűrt jel a naplóba kerül.

2) ÜTEMEZETT, BÖNGÉSZŐ NÉLKÜLI FUTÁS (runner.py)
   73 kereskedési napból 29-en a bot 10:30 ET után indult. A runner eddig élesben
   sosem futott; felügyelet nélküli használathoz kellett:
     - egypéldányos éles-zár az app és a runner között (eles_zar.py),
     - fail-closed napvégi zárás a helyi órából (mint az appban),
     - kilépés a tőzsdezárás után, hogy másnap az ütemező újraindíthassa,
     - a sikertelen zárás ne látsszon zárásnak,
     - az appéval azonos napló-nyomok (a heti elemzés ugyanúgy olvassa),
     - a dry-run tényleg csak olvasson.
"""

import csv
import os
import pathlib
import sys
import types
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

import jeloltek as jlt
import orders as ordr
import eles_zar as elz

GYOKER = pathlib.Path(__file__).resolve().parent.parent


# ======================================================================
#  1. VOLATILITÁS-SZŰRŐ
# ======================================================================
def _m(ar, atr, vol=1_000_000):
    return jlt.metrikak("X", ar, volumen=vol, atr=atr)


def test_alapbol_ki_a_regi_viselkedes_valtozatlan():
    """A Kuszobok alapja 0 (KI): a tiszta modul régi hívói nem kapnak új elutasítást."""
    assert jlt.Kuszobok().min_atr_pct == 0.0
    ok, indok = jlt.megfelel(_m(770.0, 1.0))          # ATR 0,13% — a nyári mérés alsó széle
    assert ok is True and indok == ""


@pytest.mark.parametrize("ar, atr, atmegy", [
    (770.0, 2.00, False),    # SPY-jellegű: 0,26%
    (292.0, 1.00, False),    # GOOGL-jellegű: 0,34%
    (100.0, 0.449, False),   # épp a küszöb alatt
    (100.0, 0.45, True),     # pontosan a küszöbön: átmegy
    (21.46, 0.25, True),     # IREN-jellegű: 1,16%
    (59.36, 0.70, True),     # CRWV-jellegű: 1,18%
])
def test_min_atr_kuszob(ar, atr, atmegy):
    k = jlt.Kuszobok(min_atr_pct=jlt.MIN_ATR_PCT)
    ok, indok = jlt.megfelel(_m(ar, atr), k)
    assert ok is atmegy
    if not atmegy:
        assert "túl csendes" in indok and "0.45%" in indok


def test_kuszob_erteke_a_meresbol():
    assert 0.44 < jlt.MIN_ATR_PCT < 0.46


def test_hianyzo_atr_nem_utasit_el():
    k = jlt.Kuszobok(min_atr_pct=jlt.MIN_ATR_PCT)
    assert jlt.megfelel(jlt.metrikak("X", 100.0, volumen=1e6, atr=None), k)[0] is True


def test_kriptora_nem_vonatkozik():
    k = jlt.kripto_kuszobok()
    assert k.min_atr_pct == 0.0
    assert jlt.megfelel(jlt.metrikak("BTC/USD", 66000.0, volumen=0, atr=60.0), k)[0] is True


def test_a_likviditasi_ok_megelozi_a_csendes_okot():
    """Illikvid ÉS csendes papírnál a régi (likviditási) indok marad az első."""
    k = jlt.Kuszobok(min_atr_pct=jlt.MIN_ATR_PCT)
    ok, indok = jlt.megfelel(jlt.metrikak("X", 100.0, volumen=100, atr=0.1), k)
    assert ok is False and "illikvid" in indok


def test_szabaly_jel_megjegyzes():
    assert jlt.szabaly_jel_megjegyzes("VÉTEL", 3.0, 3) == "; szabály-jel: VÉTEL 3/3"
    assert jlt.szabaly_jel_megjegyzes("ELADÁS", 2, 3) == "; szabály-jel: ELADÁS 2/3"
    assert jlt.szabaly_jel_megjegyzes("KIVÁRÁS", 0, 3) == ""
    assert jlt.szabaly_jel_megjegyzes("VÉTEL", None, None) == "; szabály-jel: VÉTEL"


# ======================================================================
#  2. EGYPÉLDÁNYOS ÉLES-ZÁR
# ======================================================================
@pytest.fixture
def zar_fajl(tmp_path, monkeypatch):
    f = tmp_path / "eles_bot.lock"
    monkeypatch.setattr(elz, "_FILE", f)
    return f


def test_sajat_zar_nem_masik(zar_fajl):
    assert elz.masik_eles_bot() is None                 # nincs fájl
    assert elz.frissit("runner", sajat_pid=111) is True
    assert elz.masik_eles_bot(sajat_pid=111) is None    # a saját zár nem "másik"
    m = elz.masik_eles_bot(sajat_pid=222)
    assert m is not None and m["forras"] == "runner" and m["pid"] == 111


def test_idegen_friss_zarat_nem_irja_felul(zar_fajl):
    assert elz.frissit("runner", sajat_pid=111) is True
    assert elz.frissit("app", sajat_pid=222) is False   # a runner él -> az app nem kereskedhet
    assert elz.masik_eles_bot(sajat_pid=222)["forras"] == "runner"


def test_elavult_zar_atveheto(zar_fajl):
    regen = datetime.now(timezone.utc) - timedelta(seconds=elz.MAX_KOR_MP + 30)
    assert elz.frissit("runner", sajat_pid=111, most=regen) is True
    assert elz.masik_eles_bot(sajat_pid=222) is None    # a halott folyamat nem zár ki
    assert elz.frissit("app", sajat_pid=222) is True
    assert elz.masik_eles_bot(sajat_pid=111)["forras"] == "app"


def test_felold_csak_a_sajatot(zar_fajl):
    elz.frissit("runner", sajat_pid=111)
    elz.felold(sajat_pid=222)
    assert zar_fajl.exists()
    elz.felold(sajat_pid=111)
    assert not zar_fajl.exists()


def test_serult_fajl_nem_zar_ki(zar_fajl):
    zar_fajl.write_text("{nem json", encoding="utf-8")
    assert elz.masik_eles_bot(sajat_pid=1) is None
    assert elz.frissit("app", sajat_pid=1) is True


# ======================================================================
#  3. RUNNER — tiszta függvények
# ======================================================================
def _runner():
    """A runner importja hálózat és API-kulcs nélkül (a conftest stubjait egészíti ki)."""
    if "runner" in sys.modules:
        return sys.modules["runner"]
    kliens_modul = sys.modules.get("alpaca.trading.client")
    regi = getattr(kliens_modul, "TradingClient", None)
    req = sys.modules.get("alpaca.trading.requests")

    class _Keres:
        def __init__(self, *a, **k):
            self.__dict__.update(k)

    class _Kliens:
        def __init__(self, *a, **k):
            pass

    if req is not None and not hasattr(req, "LimitOrderRequest"):
        req.LimitOrderRequest = _Keres
    csere = regi is object
    if csere:
        kliens_modul.TradingClient = _Kliens
    try:
        import runner
    finally:
        if csere:
            kliens_modul.TradingClient = regi
    return runner


def test_napvegi_ablak_naptarbol():
    r = _runner()
    most = pd.Timestamp("2026-11-10 20:30", tz="UTC")
    zar = pd.Timestamp("2026-11-10 21:00", tz="UTC")
    assert r.napvegi_ablak(True, zar, 25, most=most)[0] is False          # 30 perc: még korai
    esed, hatra, forras = r.napvegi_ablak(True, zar, 25, most=most + pd.Timedelta(minutes=10))
    assert esed is True and forras == "naptar" and 19.9 < hatra < 20.1
    assert r.napvegi_ablak(False, zar, 25, most=most) == (False, None, "zarva")


def test_napvegi_ablak_fail_closed_helyi_orabol():
    """A bróker órája nem elérhető (zaras_ts None) -> a New York-i órából becsül.
    2026-10-28: az EU már téli időben, az USA még nyáriban — 20:40 CET = 15:40 ET."""
    r = _runner()
    most = pd.Timestamp("2026-10-28 20:40", tz="Europe/Budapest")
    esed, hatra, forras = r.napvegi_ablak(False, None, 25, most=most)
    assert esed is True and forras == "helyi_ora" and 19.9 < hatra < 20.1
    # ugyanez a nap délben (helyi 18:00 = 13:00 ET): van idő, de a forrás jelzi a tartalékot
    esed, hatra, forras = r.napvegi_ablak(False, None, 25,
                                          most=pd.Timestamp("2026-10-28 18:00", tz="Europe/Budapest"))
    assert esed is False and forras == "helyi_ora" and 179 < hatra < 181
    # hétvégén / zárás után nincs teendő
    assert r.napvegi_ablak(False, None, 25,
                           most=pd.Timestamp("2026-10-31 18:00", tz="Europe/Budapest"))[2] == "nincs"
    assert r.napvegi_ablak(False, None, 25,
                           most=pd.Timestamp("2026-11-10 22:30", tz="Europe/Budapest"))[2] == "nincs"


def test_profit_aktivalasi_szint_mint_az_appban():
    r = _runner()
    a = types.SimpleNamespace(risk=1.0, profit_aktivalas_szorzo=1.0, profit_aktivalas=150.0)
    assert abs(r.profit_aktivalasi_szint(104721.36, a) - 1047.21) < 0.01     # 1R a tőkéből
    a.profit_aktivalas_szorzo = 0.0
    assert r.profit_aktivalasi_szint(104721.36, a) == 150.0                  # fix érték
    a.profit_aktivalas_szorzo = 1.0
    assert r.profit_aktivalasi_szint(0, a) == 150.0                          # ismeretlen tőke


# ======================================================================
#  4. RUNNER — az elemzési kör napló-nyomai és a dry-run
# ======================================================================
def _naplo(logdir):
    p = os.path.join(str(logdir), "trades_A.csv")
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


class _Jel:
    def __init__(self, dontes, ar, atr):
        self.ervenyes, self.dontes, self.pont, self.max_pont = True, dontes, 3, 3
        self.ar, self.atr, self.is_crypto, self.ok = ar, atr, False, ""
        self.latest = {"rsi": 55.0, "adx": 30.0, "atr": atr, "atr_pct": 0.5, "macd": 1.0,
                       "signal": 0.5, "sma50": ar, "sma200": ar, "volume": 5e6, "vol_sma20": 4e6}


def _beallit(monkeypatch, jelek, nyitott=(), session=True, max_pozicio=3):
    """A runner környezetének kiváltása hamis brókerrel. jelek: {symbol: (döntés, ár, ATR)}"""
    r = _runner()
    import pipeline as pl
    import execution as ex
    bekuldve = []
    df = pd.DataFrame({"timestamp": pd.date_range("2026-11-10 14:30", periods=60, freq="15min", tz="UTC"),
                       "close": np.linspace(100, 101, 60)})
    monkeypatch.setattr(r, "szamla", lambda: (100000.0, 400000.0, 100000.0))
    monkeypatch.setattr(r, "_eletjel", lambda *a, **k: None)     # a valós zárat/életjelet ne írja
    monkeypatch.setattr(r, "log_equity", lambda *a, **k: None)
    monkeypatch.setattr(r, "piac_nyitva", lambda: (True, pd.Timestamp.now(tz="UTC") + pd.Timedelta(hours=3)))
    monkeypatch.setattr(r, "session_ok", lambda ts: session)
    monkeypatch.setattr(r, "poziciok", lambda: ordr.PozicioTerkep(
        {s: types.SimpleNamespace(symbol=s) for s in nyitott}))
    monkeypatch.setattr(r, "fetch_data", lambda s, d, tf: df)
    monkeypatch.setattr(r, "add_indicators", lambda d: d)
    monkeypatch.setattr(ex, "fuggo_belepo_symbolok", lambda tc: set())
    monkeypatch.setattr(pl, "szabaly_jel", lambda d, s, p: _Jel(*jelek[s]))
    monkeypatch.setattr(pl, "vegleges_dontes", lambda jel, port, p, b: types.SimpleNamespace(
        dontes=jel.dontes, qty=10, stop=jel.ar - 2 * jel.atr, tp=jel.ar + 4 * jel.atr,
        megjegyzes="vétó-mentes (3/3 pont)"))
    monkeypatch.setattr(pl, "belepesre_kesz", lambda d: d.dontes in ("VÉTEL", "ELADÁS"))
    monkeypatch.setattr(r.binfo, "eszkoz_info", lambda tc, s: {"tradable": True, "shortable": True})
    monkeypatch.setattr(r.binfo, "belepes_engedelyezett", lambda tc, s, d: (True, ""))
    monkeypatch.setattr(r, "bracket_bekuld", lambda s, d, q, st, tp, lim=None: bekuldve.append(s))
    monkeypatch.setattr(r.pstate, "belepes_mentese", lambda *a, **k: None)
    monkeypatch.setattr(r.notif, "belepes", lambda *a, **k: None)
    args = types.SimpleNamespace(
        symbols=list(jelek), risk=1.0, veszt_szorzo=3.0, cel_szorzo=4.0, timeframe="15min",
        min_score=6, short=True, sl_atr=2.0, tp_atr=4.0, max_position_pct=25.0, veto_kuszob=5,
        no_kripto_trend=False, konfluencia_mod="kapu_2_3", irany_kuszob=3, rezsim_adx_kuszob=25.0,
        nincs_jeloltszuro=False, min_forgalom=20.0, max_atr_pct=4.0, min_atr_pct=jlt.MIN_ATR_PCT,
        min_ar=5.0, earnings_blackout=False, blackout_orak=24, llm=False, max_pozicio=max_pozicio,
        max_korrelacio=1.0, nincs_spread_szuro=True, nincs_limit=True, nincs_drift_szuro=True,
        live=True, eod_perc=25)
    return r, args, bekuldve


REZSIM = {"kockazat_szorzo": 1.0, "rezsim": "teszt"}


def test_csendes_papir_kiszurve_a_jel_megmarad_a_naploban(monkeypatch, ideiglenes_logdir):
    # AAA: ATR 0,30% (csendes) · BBB: ATR 1,2% (rendben)
    r, args, bekuldve = _beallit(monkeypatch, {"AAA": ("VÉTEL", 300.0, 0.9),
                                               "BBB": ("VÉTEL", 50.0, 0.6)})
    r.elemzesi_kor(args, REZSIM)
    assert bekuldve == ["BBB"]
    sorok = _naplo(ideiglenes_logdir)
    a = [s for s in sorok if s["symbol"] == "AAA"]
    assert len(a) == 1 and a[0]["dontes"] == "KIVÁRÁS"
    assert "JELÖLTSZŰRŐ: túl csendes" in a[0]["megjegyzes"]
    assert a[0]["megjegyzes"].endswith("; szabály-jel: VÉTEL 3/3")
    assert abs(float(a[0]["atr"]) - 0.9) < 1e-9          # az ATR megmarad -> utólag szimulálható
    b = [s for s in sorok if s["symbol"] == "BBB"]
    assert any(s["megjegyzes"].endswith("jelölt") for s in b)
    assert any(s["megjegyzes"].startswith("végrehajtva, rangsor 1/1") and s["vegrehajtva"] == "True"
               for s in b)
    assert any(s["dontes"] == "KIOSZTÁS-START" for s in sorok)


def test_szuro_kikapcsolhato(monkeypatch, ideiglenes_logdir):
    r, args, bekuldve = _beallit(monkeypatch, {"AAA": ("VÉTEL", 300.0, 0.9)})
    args.min_atr_pct = 0.0
    r.elemzesi_kor(args, REZSIM)
    assert bekuldve == ["AAA"]


def test_nyitott_pozicio_termeke_is_naplozodik(monkeypatch, ideiglenes_logdir):
    """A nyitott pozíció terméke nem kap új belépőt, de az árfolyam-sora kell a naplóba
    (ebből mérhető utólag a kilépés) — a runner ezt korábban egyszerűen átugrotta."""
    r, args, bekuldve = _beallit(monkeypatch, {"BBB": ("VÉTEL", 50.0, 0.6)}, nyitott=("BBB",))
    r.elemzesi_kor(args, REZSIM)
    assert bekuldve == []
    b = [s for s in _naplo(ideiglenes_logdir) if s["symbol"] == "BBB"]
    assert len(b) == 1 and "már van nyitott BBB pozíció" in b[0]["megjegyzes"]
    assert not b[0]["megjegyzes"].endswith("jelölt") and float(b[0]["ar"]) == 50.0


def test_session_ablakon_kivul_naploz_de_nem_kot(monkeypatch, ideiglenes_logdir):
    r, args, bekuldve = _beallit(monkeypatch, {"BBB": ("VÉTEL", 50.0, 0.6)}, session=False)
    r.elemzesi_kor(args, REZSIM)
    assert bekuldve == []
    b = [s for s in _naplo(ideiglenes_logdir) if s["symbol"] == "BBB"]
    assert len(b) == 1 and "session-ablakon kívül" in b[0]["megjegyzes"]


def test_pozicio_limit_elutasitas_naplozva(monkeypatch, ideiglenes_logdir):
    jelek = {s: ("VÉTEL", 50.0, 0.6) for s in ("B1", "B2", "B3")}
    r, args, bekuldve = _beallit(monkeypatch, jelek, max_pozicio=2)
    r.elemzesi_kor(args, REZSIM)
    assert len(bekuldve) == 2
    limit = [s for s in _naplo(ideiglenes_logdir) if "KIOSZTÁS: pozíció-limit betelt" in s["megjegyzes"]]
    assert len(limit) == 1 and limit[0]["symbol"] not in bekuldve


def test_dry_run_nem_kuld_megbizast(monkeypatch, ideiglenes_logdir):
    r, args, bekuldve = _beallit(monkeypatch, {"BBB": ("VÉTEL", 50.0, 0.6)})
    args.live = False
    r.elemzesi_kor(args, REZSIM)
    assert bekuldve == []
    sorok = _naplo(ideiglenes_logdir)
    assert any("KIOSZTÁS: DRY-RUN" in s["megjegyzes"] for s in sorok)
    assert not any(s["vegrehajtva"] == "True" for s in sorok)


def test_sikertelen_zaras_nem_latszik_zarasnak(monkeypatch, ideiglenes_logdir):
    """Ha a close_position ötször is hibát ad, a pozíció NYITVA maradt: nem lehet
    'ZÁRÁS' sor a naplóban, és a pozíció-állapot sem törölhető."""
    r = _runner()
    torolve, ertesitve = [], []

    class _Broker:
        def get_orders(self, *a, **k):
            return []

        def close_position(self, s):
            raise RuntimeError("insufficient qty available")

    monkeypatch.setattr(r, "trading", _Broker())
    monkeypatch.setattr(r.time, "sleep", lambda mp: None)
    monkeypatch.setattr(r.pstate, "zaras_indul", lambda s: None)
    monkeypatch.setattr(r.pstate, "zaras_vege", lambda s: None)
    monkeypatch.setattr(r.pstate, "torol", lambda s: torolve.append(s))
    monkeypatch.setattr(r.notif, "zaras", lambda s, ok: ertesitve.append(s))
    assert r.zaras("TSM", "napvégi zárás") is False
    assert torolve == [] and ertesitve == []
    assert not any(s["dontes"] == "ZÁRÁS" for s in _naplo(ideiglenes_logdir))
    hibak = os.path.join(str(ideiglenes_logdir), "hibak.csv")
    assert os.path.exists(hibak) and "SIKERTELEN" in open(hibak, encoding="utf-8").read()


# ======================================================================
#  5. FELÜGYELŐ — "nyitott piac, de a bot nem fut"
# ======================================================================
def test_nem_fut_riasztas():
    import felugyelo as fu
    leallt = {"statusz": "leáll"}
    fut = {"statusz": "fut"}
    assert fu.nem_fut_riasztas(leallt, True) is not None      # tegnap leállt, ma nyitva -> riaszt
    assert fu.nem_fut_riasztas(None, True) is not None        # életjel sincs
    assert fu.nem_fut_riasztas(fut, True) is None             # fut
    assert fu.nem_fut_riasztas(leallt, False) is None         # zárt piacon rendben van
    assert fu.nem_fut_riasztas(leallt, None) is None          # bizonytalan adatra nem riaszt


# ======================================================================
#  6. PARITÁS — a forrásban ott vannak a bekötések
# ======================================================================
def _forras(nev):
    return (GYOKER / nev).read_text(encoding="utf-8")


def test_bekotesek_az_appban_es_a_runnerben():
    app, runner = _forras("app.py"), _forras("runner.py")
    assert "min_atr_pct=jsz_min_atr_pct" in app and "jlt.MIN_ATR_PCT" in app
    assert "jlt.szabaly_jel_megjegyzes(" in app and "jlt.szabaly_jel_megjegyzes(" in runner
    assert "min_atr_pct=args.min_atr_pct" in runner
    assert "elz.masik_eles_bot()" in app and "elz.masik_eles_bot()" in runner
    assert 'elz.frissit("app")' in app and 'elz.frissit("runner")' in runner
    assert '"--leallas-zaras-utan"' in runner and '"--max-futas-ora"' in runner
    # a zárási ablak a runnerben is 25 perc (2026-09-16 tanulsága)
    assert '"--eod-perc", type=int, default=25' in runner


# ======================================================================
#  7. RUNNER — a fő ciklus: napvégi zárás, kilépés zárás után, éles-zár, dry-run
# ======================================================================
def _fo_ciklus(monkeypatch, tmp_path, argv, ora_lepesek, poziciok_kezdet=("TSM",),
               helyi_ora=None):
    """A runner.main() lefuttatása hamis brókerrel. ora_lepesek: a piac_nyitva()
    egymás utáni válaszai; ha elfogy, Ctrl+C-t szimulálunk."""
    r = _runner()
    import trade_logger
    import heartbeat
    monkeypatch.setattr(trade_logger, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(heartbeat, "_FILE", tmp_path / "heartbeat.json")
    monkeypatch.setattr(elz, "_FILE", tmp_path / "eles_bot.lock")
    monkeypatch.setattr(sys, "argv", ["runner.py"] + argv)
    allapot = {"poz": set(poziciok_kezdet), "zart": [], "trailing": 0, "torles": []}
    lepesek = iter(ora_lepesek)

    def _ora():
        allapot["ora_hivas"] = allapot.get("ora_hivas", 0) + 1
        try:
            return next(lepesek)
        except StopIteration:
            raise KeyboardInterrupt

    def _zaras(s, ok):
        allapot["zart"].append((s, ok))
        allapot["poz"].discard(s)
        return True

    monkeypatch.setattr(r, "piac_nyitva", _ora)
    monkeypatch.setattr(r, "poziciok", lambda: ordr.PozicioTerkep(
        {s: types.SimpleNamespace(symbol=s) for s in allapot["poz"]}))
    monkeypatch.setattr(r, "szamla", lambda: (100000.0, 400000.0, 100000.0))
    monkeypatch.setattr(r, "macro_rezsim", lambda: {"rezsim": "teszt", "kockazat_szorzo": 1.0})
    monkeypatch.setattr(r, "elemzesi_kor", lambda a, rz: None)
    monkeypatch.setattr(r, "zaras", _zaras)
    monkeypatch.setattr(r, "trailing_karbantartas",
                        lambda *a, **k: allapot.__setitem__("trailing", allapot["trailing"] + 1))
    monkeypatch.setattr(r.time, "sleep", lambda mp: None)
    monkeypatch.setattr(r.tstream, "indit", lambda paper=True: False)
    monkeypatch.setattr(r.tstream, "leallit", lambda: True)
    monkeypatch.setattr(r.tstream, "set_stop_modosito", lambda fn: None)
    monkeypatch.setattr(r.rekon, "ellenoriz", lambda *a, **k: 0)
    monkeypatch.setattr(r.pstate, "tisztitas", lambda s: [])
    monkeypatch.setattr(r.notif, "ertesit", lambda *a, **k: None)
    monkeypatch.setattr(r.notif, "hiba", lambda *a, **k: None)
    monkeypatch.setattr(r.ex, "elavult_belepok_torlese",
                        lambda tc, kor, **k: allapot["torles"].append(kor) or [])
    if helyi_ora is not None:
        monkeypatch.setattr(r, "_helyi_ora_zarasig", lambda most=None: helyi_ora())
    allapot["kod"] = r.main()
    allapot["heartbeat"] = heartbeat.olvas()
    return allapot


def _zar(perc):
    return pd.Timestamp.now(tz="UTC") + pd.Timedelta(minutes=perc)


ELES = ["--live", "--symbols", "QQQ", "--leallas-zaras-utan"]


def test_fo_ciklus_napvegi_zaras_majd_kilepes(monkeypatch, tmp_path):
    a = _fo_ciklus(monkeypatch, tmp_path, ELES, [
        (True, _zar(60)),       # nyitva, 60 perc a zárásig: nincs zárás
        (True, _zar(20)),       # 20 perc: a 25 perces ablakban -> napvégi zárás
        (False, _zar(1000)),    # bezárt -> kilépés
    ])
    assert a["zart"] == [("TSM", "napvégi zárás")]
    assert a["kod"] == 0
    assert a["heartbeat"]["statusz"] == "leáll"            # szándékos leállás: a felügyelő nem riaszt
    assert not (tmp_path / "eles_bot.lock").exists()       # a zár felszabadult
    assert 0 in a["torles"]                                # napvégi belépő-takarítás is lefutott
    assert a["trailing"] >= 1


def test_fo_ciklus_nyitas_elott_var_nem_lep_ki(monkeypatch, tmp_path):
    """14:15-kor indul, a piac még zárva: NEM léphet ki ('még nem látta nyitva')."""
    a = _fo_ciklus(monkeypatch, tmp_path, ELES, [
        (False, _zar(400)), (False, _zar(399)),             # nyitás előtt
        (True, _zar(300)),                                  # kinyitott
        (False, _zar(1000)),                                # bezárt -> kilép
    ], poziciok_kezdet=())
    assert a["kod"] == 0 and a["zart"] == []
    assert a["ora_hivas"] == 4                              # végigvárta a nyitást és a zárást
    assert a["heartbeat"]["statusz"] == "leáll"


def test_fo_ciklus_ora_nelkul_helyi_orabol_zar(monkeypatch, tmp_path):
    """A bróker órája nem elérhető: a zárás a helyi órából (fail-closed), riasztással."""
    a = _fo_ciklus(monkeypatch, tmp_path, ELES, [(False, None), (False, None)],
                   helyi_ora=lambda: 12.0)
    assert a["zart"] == [("TSM", "napvégi zárás")]
    hibak = (tmp_path / "hibak.csv").read_text(encoding="utf-8")
    assert "a bróker órája NEM elérhető" in hibak


def test_fo_ciklus_nem_indul_ha_masik_eles_bot_fut(monkeypatch, tmp_path):
    (tmp_path / "eles_bot.lock").write_text(
        '{"pid": -5, "forras": "app", "ido": "%s"}' % datetime.now(timezone.utc).isoformat(),
        encoding="utf-8")
    a = _fo_ciklus(monkeypatch, tmp_path, ELES, [(True, _zar(20))])
    assert a["kod"] == 3 and a["zart"] == []
    assert a["heartbeat"] is None                           # a szívdobbanáshoz hozzá sem nyúlt
    assert '"forras": "app"' in (tmp_path / "eles_bot.lock").read_text(encoding="utf-8")


def test_fo_ciklus_dry_run_csak_olvas(monkeypatch, tmp_path):
    a = _fo_ciklus(monkeypatch, tmp_path, ["--symbols", "QQQ", "--leallas-zaras-utan"], [
        (True, _zar(20)),       # a zárási ablakban, nyitott pozícióval
        (False, _zar(1000)),
    ])
    assert a["kod"] == 0
    assert a["zart"] == [] and a["trailing"] == 0 and a["torles"] == []
    assert a["heartbeat"] is None                           # nem írja felül az éles bot életjelét
    assert not (tmp_path / "eles_bot.lock").exists()
    import trade_logger
    assert trade_logger.LOG_DIR.endswith("dryrun")          # külön naplómappa


def test_fo_ciklus_futasi_korlat_unnepnapon(monkeypatch, tmp_path):
    """Ünnepnap: a piac ki sem nyit. A --max-futas-ora nélkül örökké futna, és
    másnap az ütemező egy második példányt indítana."""
    r = _runner()
    ido = {"t": 1_000_000.0}

    def _ido():
        ido["t"] += 3600.0       # minden hívás +1 óra
        return ido["t"]

    monkeypatch.setattr(r.time, "time", _ido)
    a = _fo_ciklus(monkeypatch, tmp_path, ELES + ["--max-futas-ora", "9"],
                   [(False, _zar(2000))] * 50, poziciok_kezdet=())
    assert a["kod"] == 0 and a["heartbeat"]["statusz"] == "leáll"


def test_eletjel_csak_eles_modban_ir(monkeypatch, tmp_path):
    """Hosszú elemzési kör alatt is frissül a zár és a szívdobbanás — de dry-runban nem."""
    r = _runner()
    import heartbeat
    monkeypatch.setattr(heartbeat, "_FILE", tmp_path / "heartbeat.json")
    monkeypatch.setattr(elz, "_FILE", tmp_path / "eles_bot.lock")
    r._eletjel(types.SimpleNamespace(live=False), portfolio_ertek=1.0)
    assert not (tmp_path / "heartbeat.json").exists() and not (tmp_path / "eles_bot.lock").exists()
    r._eletjel(types.SimpleNamespace(live=True), portfolio_ertek=1.0, broker_ok=True)
    assert heartbeat.olvas()["statusz"] == "fut"
    assert elz.masik_eles_bot(sajat_pid=-1)["forras"] == "runner"
