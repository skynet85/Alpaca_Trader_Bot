# tests/test_kodellenorzes_dec22.py
"""A 2026-12-22-i teljes kódellenőrzés javításai.

Közös gyökér: a "nem tudom" (hálózati hiba) ugyanúgy nézett ki, mint a "nincs" vagy a
"nulla". Az Alpaca-kapcsolat a napló szerint havonta többször megszakad, tehát ez valós eset.
"""

import json
import pathlib
import threading
import types

import pandas as pd
import pytest

import broker_info as binfo
import orders as ordr
import position_state as ps
from backtest import BARS_PER_YEAR, timeframe_bars_per_year
from strategy import profit_vedelem_stop, zaras_miatt_tiltott

GYOKER = pathlib.Path(__file__).resolve().parent.parent
ET = "America/New_York"


# ---------------------------------------------------------- 1. pozíciólista hibajelzése
class _Broker:
    def __init__(self, dob=False, poz=()):
        self.dob, self.poz = dob, poz

    def get_all_positions(self):
        if self.dob:
            raise ConnectionError("getaddrinfo failed")
        return [types.SimpleNamespace(symbol=s) for s in self.poz]


def test_ures_es_ismeretlen_megkulonboztetheto():
    ures, hiba = ordr.poziciok_lekerese(_Broker()), ordr.poziciok_lekerese(_Broker(dob=True))
    assert ures == {} and ures.hiba is False
    assert hiba == {} and hiba.hiba is True
    assert list(ordr.poziciok_lekerese(_Broker(poz=("AMD",)))) == ["AMD"]


def test_runner_nem_kot_ha_a_poziciok_ismeretlenek(monkeypatch, ideiglenes_logdir):
    from test_volatilitas_szuro_es_utemezes import REZSIM, _beallit, _naplo
    r, args, bekuldve = _beallit(monkeypatch, {"BBB": ("VÉTEL", 50.0, 0.6)})
    hibas = ordr.PozicioTerkep()
    hibas.hiba = True
    monkeypatch.setattr(r, "poziciok", lambda: hibas)
    r.elemzesi_kor(args, REZSIM)
    assert bekuldve == []
    assert "nem kérdezhetők le" in _naplo(ideiglenes_logdir)[0]["megjegyzes"]


def test_runner_nem_kot_ha_a_fuggo_megbizasok_ismeretlenek(monkeypatch, ideiglenes_logdir):
    from test_volatilitas_szuro_es_utemezes import REZSIM, _beallit
    r, args, bekuldve = _beallit(monkeypatch, {"BBB": ("VÉTEL", 50.0, 0.6)})

    def dob(tc):
        raise ConnectionError("timeout")
    monkeypatch.setattr(r.ex, "fuggo_belepo_symbolok", dob)
    r.elemzesi_kor(args, REZSIM)
    assert bekuldve == []


# ---------------------------------------------------------- 2. profit-védő és a számlahiba
def test_a_nulla_pnl_valoban_kioldana_a_profit_vedot():
    """Ezért kell a szamla_ok feltétel: a hibából eredő 0 mindent zárna."""
    assert profit_vedelem_stop(0.0, 800.0, 150.0, 50.0)[0] is True


def test_az_app_profit_vedoje_csak_ismert_szamlanal_fut():
    s = (GYOKER / "app.py").read_text(encoding="utf-8")
    assert "elif profit_vedelem_be and szamla_ok:" in s
    assert "szamla_ok = False" in s
    # ismeretlen pozíciólistánál nincs állapot-takarítás
    assert s.index("if aktualis_poziciok.hiba:") < s.index("pstate.tisztitas(")


# ---------------------------------------------------------- 3. rövidített kereskedési nap
@pytest.mark.parametrize("most,tilt", [
    ("2026-12-24 11:00", False), ("2026-12-24 12:19", False),
    ("2026-12-24 12:20", True),                          # 25 + 15 perc a 13:00-s zárásig
    ("2026-12-24 12:40", True), ("2026-12-24 13:01", True),   # az INTC-eset (2026-11-27)
])
def test_rovid_nap(most, tilt):
    zar = pd.Timestamp("2026-12-24 13:00", tz=ET)
    assert zaras_miatt_tiltott(True, zar, 25, most=pd.Timestamp(most, tz=ET))[0] is tilt


def test_rendes_napon_a_14_oras_ablakot_nem_szukiti():
    zar = pd.Timestamp("2026-12-22 16:00", tz=ET)
    assert zaras_miatt_tiltott(True, zar, 25, most=pd.Timestamp("2026-12-22 14:00", tz=ET)) == (False, "")


def test_ismeretlen_ora_vagy_zart_piac_tilt():
    assert zaras_miatt_tiltott(True, None, 25)[0] is True
    assert zaras_miatt_tiltott(False, pd.Timestamp.now(tz="UTC"), 25)[0] is True


def test_runner_nem_nyit_a_zaras_elott(monkeypatch, ideiglenes_logdir):
    from test_volatilitas_szuro_es_utemezes import REZSIM, _beallit
    r, args, bekuldve = _beallit(monkeypatch, {"BBB": ("VÉTEL", 50.0, 0.6)})
    monkeypatch.setattr(r, "piac_nyitva",
                        lambda: (True, pd.Timestamp.now(tz="UTC") + pd.Timedelta(minutes=30)))
    r.elemzesi_kor(args, REZSIM)
    assert bekuldve == []


def test_az_app_a_bekuldes_elott_ujra_ellenorzi_az_idot():
    s = (GYOKER / "app.py").read_text(encoding="utf-8")
    kiosztas = s[s.index("jeloltek.sort("):]
    assert kiosztas.index("trading_client.get_clock()") < kiosztas.index("submit_bracket_order(")


# ---------------------------------------------------------- 4. pozíció-állapot fájl
def test_parhuzamos_iras_nem_vesziti_el_a_poziciokat(tmp_path, monkeypatch):
    f = tmp_path / "allapot.json"
    monkeypatch.setattr(ps, "ALLAPOT_FAJL", str(f))
    for i in range(4):
        ps.belepes_mentese(f"S{i}", "long", 100.0, 1.0, 98.0)

    def dolgozik(i):
        for k in range(40):
            ps.extremum_frissites(f"S{i}", 100.0 + k)
    szalak = [threading.Thread(target=dolgozik, args=(i,)) for i in range(4)]
    [t.start() for t in szalak]
    [t.join() for t in szalak]
    adat = json.loads(f.read_text(encoding="utf-8"))
    assert sorted(adat) == ["S0", "S1", "S2", "S3"]
    assert all(v["extremum"] == 139.0 for v in adat.values())
    assert not list(tmp_path.glob("*.tmp"))


# ---------------------------------------------------------- 5. eszközinfó
def test_halozati_hiba_nem_teszi_shortolhatatlanna(monkeypatch):
    monkeypatch.setattr(binfo, "_cache", {})
    hivas = []

    class C:
        def get_asset(self, s):
            hivas.append(s)
            if len(hivas) == 1:
                raise ConnectionError("timeout")
            return types.SimpleNamespace(tradable=True, shortable=True, easy_to_borrow=True)
    elso = binfo.eszkoz_info(C(), "AMD")
    assert elso["elerheto"] is False and binfo.shortolhato(elso) is True
    assert binfo.eszkoz_info(C(), "AMD")["shortable"] is True      # a hiba nem ragadt be
    assert binfo.shortolhato({"elerheto": True, "shortable": False}) is False


# ---------------------------------------------------------- 6. backtest évesítés
@pytest.mark.parametrize("perc,kulcs", [(60, "hour"), (15, "15min"), (1, "minute")])
def test_evesites_ejszakai_szunettel(perc, kulcs):
    t = [pd.Timestamp(f"2026-11-{n:02d} 09:30") + pd.Timedelta(minutes=perc * i)
         for n in range(2, 7) for i in range(6 if perc == 60 else 26)]
    assert timeframe_bars_per_year(pd.DataFrame({"timestamp": t})) == BARS_PER_YEAR[kulcs]
