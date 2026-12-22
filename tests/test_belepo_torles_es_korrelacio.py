# tests/test_belepo_torles_es_korrelacio.py
"""Két, a 13-14. héten talált hiba regressziós tesztjei.

1) NEM TELJESÜLT BELÉPŐ (2026-10-21, MSTR)
   A limit-bracket belépő (GTC) nem teljesült azonnal, mert az ár elszaladt.
   Senki nem törölte: a napvégi zárás csak POZÍCIÓT zár, függő megbízást nem.
   Másnap nyitáskor, a bot leállása alatt teljesült — a bot nem tudott róla.
   JAVÍTÁS: execution.elavult_belepok_torlese — időkorlát (90 mp) + napvégi
   takarítás, csak a bot saját (client_order_id-előtagos) megbízásaira.

2) DUPLÁZOTT KITETTSÉG
   2026-10-28  SOXS short + SOXL long ugyanabban a másodpercben (a SOXS inverz:
               mindkettő a félvezetők emelkedésére fogad).
   2026-10-30  TQQQ short + QQQ short egy másodpercen belül (ugyanaz a Nasdaq-100).
   2026-10-21  SPCH + SPCX ugyanabban a másodpercben, ugyanabban a percben stop.
   A korrelációs csoportok csak a nyári termékkörre készültek — a screener óta
   kötött papírok többsége egyik csoportban sem volt benne.
   JAVÍTÁS: strategy.korrelacios_konfliktus — alaptermék-térkép + hozam-korreláció.
"""

import csv
import os
import pathlib
import types

import numpy as np
import pandas as pd
import pytest

import execution as ex
from assets import KORRELACIOS_CSOPORTOK as CSOP, ALAPTERMEK, INVERZ
from strategy import (korrelacios_konfliktus, hozam_korrelacio, kanonikus,
                      MAX_HOZAM_KORRELACIO)

GYOKER = pathlib.Path(__file__).resolve().parent.parent


# ======================================================================
#  SEGÉDEK
# ======================================================================
def _megbizas(id_, symbol, statusz="new", cid="kbot-abc", bekuldve=None,
              teljesult="0", menny="164", labak=True):
    """Az Alpaca Order objektum releváns mezői (nested=True lekérés)."""
    return types.SimpleNamespace(
        id=id_, symbol=symbol, status=statusz, client_order_id=cid,
        submitted_at=bekuldve, created_at=bekuldve, filled_qty=teljesult, qty=menny,
        legs=([types.SimpleNamespace(id=f"{id_}-stop", status="held"),
               types.SimpleNamespace(id=f"{id_}-cel", status="held")] if labak else None))


# A valós MSTR-belépő: 2026-10-21 16:58:23 helyi idő (CEST = UTC+2)
MSTR_BEKULDVE = pd.Timestamp("2026-10-21 14:58:23", tz="UTC")


class HamisKliens:
    def __init__(self, megbizasok, hibas_torles=()):
        self.megbizasok = list(megbizasok)
        self.torolt = []
        self.lekeres = 0
        self.hibas_torles = set(hibas_torles)

    def get_orders(self, *a, **k):
        self.lekeres += 1
        return list(self.megbizasok)

    def cancel_order_by_id(self, oid):
        if oid in self.hibas_torles:
            raise RuntimeError("order is not cancelable (already filled)")
        self.torolt.append(oid)


def _naplo_sorok(logdir, fajl="trades_A.csv"):
    p = os.path.join(str(logdir), fajl)
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _ar_sorozat(hozam, kezdo=100.0, start="2026-10-01 13:30"):
    ts = pd.date_range(start, periods=len(hozam) + 1, freq="15min", tz="UTC")
    ar = kezdo * np.cumprod(np.r_[1.0, 1.0 + np.asarray(hozam)])
    return pd.DataFrame({"timestamp": ts, "close": ar})


def _korrelalt_par(rho, n=200, seed=1):
    rng = np.random.default_rng(seed)
    a = rng.normal(0, 0.003, n)
    zaj = rng.normal(0, 0.003, n)
    b = rho * a + np.sqrt(1 - rho ** 2) * zaj
    return _ar_sorozat(a), _ar_sorozat(b, kezdo=50.0)


# ======================================================================
#  1. NEM TELJESÜLT BELÉPŐ — kiválasztás
# ======================================================================
def test_bot_order_id_elotag_egyedi_es_rovid():
    idk = {ex.bot_order_id() for _ in range(2000)}
    assert len(idk) == 2000
    assert all(i.startswith(ex.BOT_ORDER_ELOTAG) for i in idk)
    assert max(len(i) for i in idk) <= 128          # Alpaca-korlát


def test_csak_bracket_szulo_szamit_belepnek():
    most = MSTR_BEKULDVE + pd.Timedelta(seconds=120)
    m = [
        _megbizas("a", "MSTR", bekuldve=MSTR_BEKULDVE),                 # bot-belépő
        _megbizas("b", "AAPL", labak=False, bekuldve=MSTR_BEKULDVE),    # sima megbízás
        _megbizas("c", "QQQ", statusz="filled", bekuldve=MSTR_BEKULDVE),  # már teljesült
        _megbizas("d", "SPY", statusz="canceled", bekuldve=MSTR_BEKULDVE),
    ]
    f = ex.fuggo_belepok(m, most=most)
    assert [x["symbol"] for x in f] == ["MSTR"]
    assert 119.0 <= f[0]["kor_mp"] <= 121.0
    assert f[0]["teljesult"] == 0.0 and f[0]["mennyiseg"] == 164.0


def test_kezzel_beadott_megbizashoz_sosem_nyul():
    """A kézi (Alpaca-felületen beadott) bracket napvégén sem törlődik."""
    m = [_megbizas("k", "NVDA", cid="sajat-limit-1", bekuldve=MSTR_BEKULDVE)]
    most = MSTR_BEKULDVE + pd.Timedelta(hours=5)
    assert ex.fuggo_belepok(m, most=most) == []
    assert ex.torlendo_belepok(ex.fuggo_belepok(m, most=most), 0) == []
    # csak_bot=False-szal látszik (diagnosztikához), de jelölve, hogy nem a boté
    mind = ex.fuggo_belepok(m, most=most, csak_bot=False)
    assert len(mind) == 1 and mind[0]["bot"] is False


@pytest.mark.parametrize("eltelt_mp, torlendo", [
    (5, False), (60, False), (89, False), (90, True), (95, True), (3600, True),
])
def test_mstr_eset_idokorlat(eltelt_mp, torlendo):
    """A 10-21-i MSTR-belépő: 90 mp után semmit nem teljesült -> törlendő."""
    m = [_megbizas("mstr", "MSTR", bekuldve=MSTR_BEKULDVE)]
    most = MSTR_BEKULDVE + pd.Timedelta(seconds=eltelt_mp)
    t = ex.torlendo_belepok(ex.fuggo_belepok(m, most=most), 90)
    assert (len(t) == 1) is torlendo


def test_reszben_teljesult_belepot_az_idokorlat_nem_torli_de_a_napveg_igen():
    m = [_megbizas("r", "SOXL", statusz="partially_filled", teljesult="100",
                   menny="238", bekuldve=MSTR_BEKULDVE)]
    most = MSTR_BEKULDVE + pd.Timedelta(minutes=30)
    f = ex.fuggo_belepok(m, most=most)
    assert ex.torlendo_belepok(f, 90) == []          # a pozíció már létezik
    assert len(ex.torlendo_belepok(f, 0)) == 1       # éjszakára nem maradhat


def test_ismeretlen_koru_belepo_csak_napvegen_torlodik():
    m = [_megbizas("x", "AMD", bekuldve=None)]
    f = ex.fuggo_belepok(m, most=MSTR_BEKULDVE)
    assert f[0]["kor_mp"] is None
    assert ex.torlendo_belepok(f, 90) == []
    assert len(ex.torlendo_belepok(f, 0)) == 1


def test_enum_szeru_statusz_is_felismerheto():
    """Az alpaca-py enumja str()-ként 'OrderStatus.NEW' alakú is lehet."""
    m = [_megbizas("e", "MU", statusz="OrderStatus.NEW", bekuldve=MSTR_BEKULDVE)]
    f = ex.fuggo_belepok(m, most=MSTR_BEKULDVE + pd.Timedelta(seconds=100))
    assert len(f) == 1 and f[0]["statusz"] == "new"


def test_naiv_idobelyeg_utc_kent_ertelmezodik():
    m = [_megbizas("n", "MU", bekuldve=pd.Timestamp("2026-10-21 14:58:23"))]
    f = ex.fuggo_belepok(m, most=MSTR_BEKULDVE + pd.Timedelta(seconds=100))
    assert 99.0 <= f[0]["kor_mp"] <= 101.0


# ======================================================================
#  1b. NEM TELJESÜLT BELÉPŐ — törlés a brókernél + napló
# ======================================================================
def test_torles_a_brokernel_es_naplo(ideiglenes_logdir):
    kliens = HamisKliens([
        _megbizas("mstr", "MSTR", bekuldve=MSTR_BEKULDVE),
        _megbizas("friss", "IREN", bekuldve=MSTR_BEKULDVE + pd.Timedelta(seconds=80)),
        _megbizas("kezi", "NVDA", cid="kezi-1", bekuldve=MSTR_BEKULDVE),
    ])
    most = MSTR_BEKULDVE + pd.Timedelta(seconds=100)
    torolt = ex.elavult_belepok_torlese(kliens, 90, ok="90 mp alatt nem teljesült",
                                        forras="teszt", most=most)
    assert [t["symbol"] for t in torolt] == ["MSTR"]
    assert kliens.torolt == ["mstr"]                    # a friss és a kézi marad
    sorok = [s for s in _naplo_sorok(ideiglenes_logdir) if s["dontes"] == "BELÉPŐ-TÖRLÉS"]
    assert len(sorok) == 1 and sorok[0]["symbol"] == "MSTR"
    assert "90 mp alatt nem teljesült" in sorok[0]["megjegyzes"]
    assert "teljesült 0/164" in sorok[0]["megjegyzes"]


def test_napvegi_takaritas_mindent_torol_ami_a_bote(ideiglenes_logdir):
    kliens = HamisKliens([
        _megbizas("a", "MSTR", bekuldve=MSTR_BEKULDVE),
        _megbizas("b", "SOXL", statusz="partially_filled", teljesult="10", menny="238",
                  bekuldve=MSTR_BEKULDVE + pd.Timedelta(seconds=10)),
        _megbizas("c", "NVDA", cid="kezi", bekuldve=MSTR_BEKULDVE),
    ])
    torolt = ex.elavult_belepok_torlese(kliens, 0, ok="napvégi takarítás",
                                        most=MSTR_BEKULDVE + pd.Timedelta(seconds=20))
    assert sorted(kliens.torolt) == ["a", "b"]
    assert len(torolt) == 2


def test_sikertelen_torles_nem_szamit_toroltnek(ideiglenes_logdir):
    """Verseny: a törlés pillanatában teljesült -> a bróker hibát ad. Nem baj:
    pozíció lett, a pozíciókezelés átveszi. Nem kerül a töröltek közé."""
    kliens = HamisKliens([_megbizas("a", "MSTR", bekuldve=MSTR_BEKULDVE)],
                         hibas_torles={"a"})
    torolt = ex.elavult_belepok_torlese(kliens, 90, most=MSTR_BEKULDVE + pd.Timedelta(seconds=200))
    assert torolt == []
    hibak = _naplo_sorok(ideiglenes_logdir, "hibak.csv")
    assert any("belépő törlése sikertelen" in h["hiba"] for h in hibak)


def test_throttle_kulcsonkent_kulon(ideiglenes_logdir):
    ex._UTOLSO_TAKARITAS.clear()
    kliens = HamisKliens([])
    ex.elavult_belepok_torlese(kliens, 90, min_kozott_mp=15, kulcs="idokorlat")
    ex.elavult_belepok_torlese(kliens, 90, min_kozott_mp=15, kulcs="idokorlat")
    assert kliens.lekeres == 1                        # a második kör elfojtva
    ex.elavult_belepok_torlese(kliens, 0, min_kozott_mp=15, kulcs="napveg")
    assert kliens.lekeres == 2                        # a napvégi takarítást nem fojtja el
    ex._UTOLSO_TAKARITAS.clear()


def test_fuggo_belepo_foglalt_helynek_szamit():
    kliens = HamisKliens([_megbizas("a", "MSTR", bekuldve=MSTR_BEKULDVE),
                          _megbizas("k", "NVDA", cid="kezi", bekuldve=MSTR_BEKULDVE)])
    assert ex.fuggo_belepo_symbolok(kliens) == {"MSTR"}


# ======================================================================
#  2. KORRELÁCIÓ — alaptermék-térkép
# ======================================================================
@pytest.mark.parametrize("uj, foglalt", [
    ("SOXL", "SOXS"),      # 2026-10-28: SOXS short + SOXL long
    ("SOXS", "SOXL"),
    ("QQQ", "TQQQ"),       # 2026-10-30: TQQQ short + QQQ short
    ("TQQQ", "QQQ"),
    ("GOOG", "GOOGL"),     # részvényosztályok
    ("SPXL", "VOO"),
    ("IBIT", "BTC/USD"),
])
def test_azonos_alaptermek_tilt(uj, foglalt):
    konfl, ok = korrelacios_konfliktus(uj, {foglalt}, CSOP)
    assert konfl is True
    assert "azonos alaptermék" in ok and foglalt in ok


def test_inverz_termek_jelolve_az_indoklasban():
    _, ok = korrelacios_konfliktus("SOXL", {"SOXS"}, CSOP)
    assert "inverz" in ok and "SOXS" in ok


def test_csoporttagsag_az_alaptermeken_keresztul():
    # A TQQQ a QQQ csoportjában (US_INDEX) van -> SPY mellé nem nyílhat
    konfl, ok = korrelacios_konfliktus("TQQQ", {"SPY"}, CSOP)
    assert konfl is True and "US_INDEX" in ok
    # A GOOG a GOOGL csoportjában (MEGA_TECH) van
    konfl, ok = korrelacios_konfliktus("GOOG", {"MSFT"}, CSOP)
    assert konfl is True and "MEGA_TECH" in ok


def test_nem_rokon_termekek_nem_tiltanak():
    assert korrelacios_konfliktus("AMD", {"SOXL"}, CSOP)[0] is False
    assert korrelacios_konfliktus("SNDK", {"MU"}, CSOP)[0] is False
    assert korrelacios_konfliktus("SOXL", {"QQQ"}, CSOP)[0] is False


def test_regi_viselkedes_valtozatlan():
    assert korrelacios_konfliktus("QQQ", {"QQQ"}, CSOP)[0] is False      # ugyanaz
    assert korrelacios_konfliktus("QQQ", set(), CSOP)[0] is False
    assert korrelacios_konfliktus("SPY", {"QQQ"}, CSOP, max_egy_csoportbol=2)[0] is False
    assert korrelacios_konfliktus("IWM", {"QQQ", "SPY"}, CSOP, max_egy_csoportbol=2)[0] is True
    assert korrelacios_konfliktus("QQQ", {"SPY"}, {})[0] is False
    assert korrelacios_konfliktus("QQQ", {"SPY"}, CSOP) == \
        (True, "korreláció (US_INDEX: már nyitva SPY)")


def test_terkep_konzisztens():
    assert INVERZ <= set(ALAPTERMEK)
    # a képviselő nem mutat tovább (egylépéses térkép)
    for s, k in ALAPTERMEK.items():
        assert k not in ALAPTERMEK, f"{s} -> {k} -> {ALAPTERMEK.get(k)}"
    assert kanonikus("TQQQ") == "QQQ" and kanonikus("AAPL") == "AAPL"


# ======================================================================
#  2b. KORRELÁCIÓ — hozam-korreláció (térképen kívüli párok)
# ======================================================================
def test_hozam_korrelacio_tokeattetel_es_inverz():
    rng = np.random.default_rng(3)
    alap = rng.normal(0, 0.003, 150)
    a = _ar_sorozat(alap)
    ketszeres = _ar_sorozat(2 * alap + rng.normal(0, 0.0002, 150), kezdo=11.0)
    inverz = _ar_sorozat(-3 * alap + rng.normal(0, 0.0003, 150), kezdo=40.0)
    assert hozam_korrelacio(a, ketszeres) >= 0.99
    assert hozam_korrelacio(a, inverz) <= -0.99


def test_hozam_korrelacio_keves_adat_vagy_lapos_ar_none():
    rng = np.random.default_rng(4)
    a = _ar_sorozat(rng.normal(0, 0.003, 20))
    b = _ar_sorozat(rng.normal(0, 0.003, 20))
    assert hozam_korrelacio(a, b) is None                       # < 30 közös hozam
    lapos = _ar_sorozat(np.zeros(100))
    assert hozam_korrelacio(_ar_sorozat(rng.normal(0, 0.003, 100)), lapos) is None
    assert hozam_korrelacio(None, a) is None
    assert hozam_korrelacio(a, pd.DataFrame({"x": [1, 2]})) is None


def test_hozam_korrelacio_csak_a_kozos_gyertyakon():
    rng = np.random.default_rng(5)
    alap = rng.normal(0, 0.003, 200)
    a = _ar_sorozat(alap)
    b = _ar_sorozat(2 * alap, kezdo=11.0).iloc[50:]             # később indul
    rho = hozam_korrelacio(a, b)
    assert rho is not None and rho >= 0.999
    # Series bemenet is megy
    sa = a.set_index("timestamp")["close"]
    sb = b.set_index("timestamp")["close"]
    assert hozam_korrelacio(sa, sb) >= 0.999


def test_spch_spcx_jellegu_par_hozam_korrelacioval_tilt():
    """2026-10-21: SPCH + SPCX ugyanabban a másodpercben. Egyik sincs a térképen;
    ha a hozamuk gyakorlatilag azonos irányú (pl. 2x termék), a korreláció fogja meg."""
    rng = np.random.default_rng(6)
    alap = rng.normal(0, 0.004, 160)
    hozamok = {"SPCX": _ar_sorozat(alap, kezdo=164.0),
               "SPCH": _ar_sorozat(1.75 * alap + rng.normal(0, 0.0004, 160), kezdo=11.5)}
    konfl, ok = korrelacios_konfliktus("SPCH", {"SPCX"}, CSOP, hozamok=hozamok,
                                       max_korrelacio=MAX_HOZAM_KORRELACIO)
    assert konfl is True and "hozam-korreláció" in ok and "SPCX" in ok
    # küszöb nélkül (vagy 1,0-val) nem tilt — a régi viselkedés
    assert korrelacios_konfliktus("SPCH", {"SPCX"}, CSOP, hozamok=hozamok)[0] is False
    assert korrelacios_konfliktus("SPCH", {"SPCX"}, CSOP, hozamok=hozamok,
                                  max_korrelacio=1.0)[0] is False


@pytest.mark.parametrize("rho, tilt", [
    (0.796, False),   # AMD/MU (mért)
    (0.946, False),   # SOXL/AMD (mért) — szektortárs, nem tiltjuk
    (0.966, False),   # TQQQ/SOXL (mért)
    (0.983, True),    # GOOG/GOOGL (mért)
    (0.999, True),    # QQQ/TQQQ (mért)
])
def test_kuszob_a_mert_korrelaciok_kozott(rho, tilt):
    a, b = _korrelalt_par(rho, n=2000, seed=11)
    hozamok = {"X1": a, "X2": b}
    becsult = hozam_korrelacio(a, b, n=2000)
    assert abs(becsult - rho) < 0.02, becsult
    # 2000 hozamon mérve a küszöb éle tisztán szétválik
    konfl = abs(becsult) >= MAX_HOZAM_KORRELACIO
    assert konfl is tilt


# ======================================================================
#  2c. A valós kiosztási sorrendek visszajátszása
# ======================================================================
def _kiosztas(rangsor, nyitott, hozamok=None, max_korr=MAX_HOZAM_KORRELACIO):
    """Az app.py kiosztási ciklusának korrelációs része: a foglalt halmaz a
    kiosztás közben bővül (az app: nyitott_most[sym] = None)."""
    foglalt = set(nyitott)
    nyitva, kimaradt = [], []
    for sym in rangsor:
        konfl, ok = korrelacios_konfliktus(sym, foglalt, CSOP, hozamok=hozamok,
                                           max_korrelacio=max_korr)
        if konfl:
            kimaradt.append((sym, ok))
            continue
        nyitva.append(sym)
        foglalt.add(sym)
    return nyitva, kimaradt


def test_2026_10_28_soxs_es_soxl_egy_korben():
    # 18:08:55 kiosztás: AMD már nyitva; rangsor SOXS (1.), SOXL (3.)
    nyitva, kimaradt = _kiosztas(["SOXS", "SOXL"], {"AMD"})
    assert nyitva == ["SOXS"]
    assert kimaradt[0][0] == "SOXL" and "azonos alaptermék" in kimaradt[0][1]


def test_2026_10_30_tqqq_es_qqq_egy_korben():
    # 17:20:28 kiosztás: SNDK nyitva; rangsor TQQQ (1.), QQQ (2.)
    nyitva, kimaradt = _kiosztas(["TQQQ", "QQQ"], {"SNDK"})
    assert nyitva == ["TQQQ"]
    assert kimaradt[0][0] == "QQQ"


def test_amd_es_soxl_tovabbra_is_nyithato():
    """Szándékosan NEM tiltjuk a szektortársakat: 2026-10-28-án AMD + SOXL is nyílt.
    (ρ≈0,95 — a 0,97-es küszöb alatt; a tiltásuk stratégiaváltás volna.)"""
    a, b = _korrelalt_par(0.946, n=400, seed=21)
    nyitva, kimaradt = _kiosztas(["SOXL"], {"AMD"}, hozamok={"AMD": a, "SOXL": b})
    assert nyitva == ["SOXL"] and kimaradt == []


# ======================================================================
#  3. PARITÁS — az app és a runner ugyanazt teszi
# ======================================================================
def _forras(nev):
    return (GYOKER / nev).read_text(encoding="utf-8")


@pytest.mark.parametrize("fajl", ["app.py", "runner.py"])
def test_paritas_app_es_runner(fajl):
    s = _forras(fajl)
    assert "client_order_id=ex.bot_order_id()" in s, "a belépő nem kap bot-azonosítót"
    assert s.count("elavult_belepok_torlese(") >= 2, "időkorlát ÉS napvégi takarítás kell"
    assert "fuggo_belepo_symbolok(" in s, "a függő belépő nem foglal helyet"
    assert "max_korrelacio=" in s and "hozamok=" in s, "a hozam-korreláció nincs bekötve"
    assert '"napvégi takarítás"' in s
