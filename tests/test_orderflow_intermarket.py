# tests/test_orderflow_intermarket.py
"""Az ORDER FLOW és INTERMARKET modulok tesztjei (tape.py, konyv.py, intermarket.py).

HÁTTÉR: egy szakmai kritika szerint a technikai indikátorok késleltetettek, és
érdemesebb valódi order flow-t (footprint, ajánlati könyv) és intermarket
összefüggéseket nézni. Ezek a modulok azt mérik, mennyi ebből építhető be a mi
adatainkkal — és a tesztek azt rögzítik, hogy a matematika helyes.

FONTOS: ezek KUTATÓ eszközök. Egyik sem befolyásolja az éles kereskedést, amíg a
visszamérés ki nem mutatja az értéküket.
"""

import numpy as np
import pandas as pd
import pytest

import intermarket as im
import konyv as kv
import tape as tp


# ══════════════════════════════════════════════════ tape.py — agresszor-oldal
@pytest.mark.parametrize("ar,bid,ask,vart", [
    (100.05, 100.00, 100.05, tp.VEVO),      # ask-on -> agresszív vevő
    (100.06, 100.00, 100.05, tp.VEVO),      # ask felett
    (100.00, 100.00, 100.05, tp.ELADO),     # bid-en -> agresszív eladó
    (99.99,  100.00, 100.05, tp.ELADO),     # bid alatt
    (100.03, 100.00, 100.05, tp.VEVO),      # középár felett
    (100.02, 100.00, 100.05, tp.ELADO),     # középár alatt
])
def test_quote_rule(ar, bid, ask, vart):
    assert tp.aggresszor_oldal(ar, bid, ask) == vart


def test_kozepen_tick_szabaly_dont():
    """Pontosan a spread közepén a quote rule nem dönt -> tick szabály."""
    assert tp.aggresszor_oldal(100.025, 100.0, 100.05, elozo_ar=100.00) == tp.VEVO
    assert tp.aggresszor_oldal(100.025, 100.0, 100.05, elozo_ar=100.05) == tp.ELADO


def test_tampont_nelkul_nem_tippelunk():
    """Ha se quote, se előző ár nem dönt, SEMLEGES — nem találgatunk."""
    assert tp.aggresszor_oldal(100.025, 100.0, 100.05) == tp.SEMLEGES
    assert tp.aggresszor_oldal(100.0, np.nan, np.nan) == tp.SEMLEGES


def test_delta_es_imbalance():
    k = pd.DataFrame({"price": [100.05, 100.05, 100.00, 100.05],
                      "size": [100, 200, 50, 150],
                      "bid": [100.0] * 4, "ask": [100.05] * 4})
    o = tp.oldalak(k)
    assert tp.delta(o) == 400.0                 # 450 vevő − 50 eladó
    assert tp.imbalance(o) == pytest.approx(0.8)


def test_imbalance_hatarertekek():
    """Tiszta egyoldalú nyomásnál ±1, üres táblánál 0 (nem dob)."""
    csak_elado = pd.DataFrame({"price": [100.0] * 3, "size": [100] * 3,
                               "bid": [100.0] * 3, "ask": [100.05] * 3})
    assert tp.imbalance(tp.oldalak(csak_elado)) == -1.0
    assert tp.imbalance(tp.oldalak(pd.DataFrame({"price": [], "size": []}))) == 0.0


def test_gyertya_flow_oszlopok_es_tartomany():
    rng = np.random.default_rng(3)
    n = 300
    ts = pd.date_range("2026-03-02 14:30", periods=n, freq="1min", tz="UTC")
    ar = 100 + np.cumsum(rng.standard_normal(n) * 0.02)
    kot = pd.DataFrame({"timestamp": ts, "price": ar, "size": rng.integers(50, 500, n),
                        "bid": ar - 0.01, "ask": ar + 0.01})
    f = tp.gyertya_flow(kot, gyertya_perc=60)
    assert {"volumen", "delta", "imbalance", "kum_delta"} <= set(f.columns)
    assert (f["imbalance"].abs() <= 1.0).all()
    # a kumulatív delta tényleg a delta futó összege
    assert f["kum_delta"].iloc[-1] == pytest.approx(f["delta"].sum())


def test_ures_bemenet_nem_dob():
    assert tp.gyertya_flow(None).empty
    assert tp.gyertya_flow(pd.DataFrame()).empty


# ══════════════════════════════════════════════════ konyv.py — L2 ajánlati könyv
def test_szimmetrikus_konyv():
    m = kv.konyv_metrikak([{"p": 100.0, "s": 10}], [{"p": 100.1, "s": 10}])
    assert m["elerheto"] and m["imbalance"] == 0.0
    assert m["microprice"] == pytest.approx(m["kozepar"])


def test_veteli_tulsuly_felfele_huzza_a_microprice_ot():
    """Ha a vételi oldalon sokkal több mennyiség áll, a valós ár az ask felé tolódik."""
    m = kv.konyv_metrikak([{"p": 100.0, "s": 90}], [{"p": 100.1, "s": 10}])
    assert m["imbalance"] > 0.7
    assert m["microprice"] > m["kozepar"]
    assert kv.nyomas_cimke(m["imbalance"]) == "VÉTELI TÚLSÚLY"


def test_eladasi_tulsuly_tukorkepe():
    m = kv.konyv_metrikak([{"p": 100.0, "s": 10}], [{"p": 100.1, "s": 90}])
    assert m["imbalance"] < -0.7
    assert m["microprice"] < m["kozepar"]
    assert kv.nyomas_cimke(m["imbalance"]) == "ELADÁSI TÚLSÚLY"


@pytest.mark.parametrize("bids,asks", [
    ([{"price": 100, "size": 5}], [{"price": 101, "size": 5}]),   # price/size kulcsok
    ([(100, 5)], [(101, 5)]),                                      # tuple
])
def test_tobbfele_bemeneti_formatum(bids, asks):
    m = kv.konyv_metrikak(bids, asks)
    assert m["elerheto"] and m["spread"] == pytest.approx(1.0)


@pytest.mark.parametrize("bids,asks", [
    ([], []),                                              # üres
    ([{"p": 100, "s": 5}], []),                            # csak egyik oldal
    ([{"p": 101, "s": 5}], [{"p": 100, "s": 5}]),          # keresztezett könyv
    ([{"p": 100, "s": 0}], [{"p": 101, "s": 0}]),          # nulla mennyiség
])
def test_hibas_konyv_nem_dob(bids, asks):
    assert kv.konyv_metrikak(bids, asks)["elerheto"] is False


def test_likviditas_szuro_adat_nelkul_nem_tilt():
    """Graceful degradation: hiányzó adat miatt SOHA nem tiltunk kereskedést."""
    assert kv.likviditas_ok({"elerheto": False})[0] is True
    assert kv.likviditas_ok(None)[0] is True


# ══════════════════════════════════════════════════ intermarket.py
def _proxy(trend, seed, n=300, zaj=0.05):
    rng = np.random.default_rng(seed)
    return pd.DataFrame({
        "timestamp": pd.date_range("2026-01-01", periods=n, freq="h", tz="UTC"),
        "close": 100 + np.arange(n) * trend + np.cumsum(rng.standard_normal(n) * zaj)})


def _keszlet(kockazatos_trend, menedek_trend):
    d = {k: _proxy(kockazatos_trend, i) for i, k in enumerate(im.KOCKAZATOS)}
    d.update({k: _proxy(menedek_trend, 10 + i) for i, k in enumerate(im.MENEDEK)})
    return d


def test_risk_on_rezsim_felismerese():
    j = im.jellemzok(_keszlet(0.05, -0.04))
    assert j["rezsim"].iloc[-1] == "RISK-ON"
    assert j["risk_on"].iloc[-1] > 0


def test_risk_off_rezsim_felismerese():
    j = im.jellemzok(_keszlet(-0.05, 0.04))
    assert j["rezsim"].iloc[-1] == "RISK-OFF"
    assert j["risk_on"].iloc[-1] < 0


def test_nincs_look_ahead():
    """KRITIKUS: az állapot-lekérés SOHA nem láthat jövőbeli adatot."""
    j = im.jellemzok(_keszlet(0.05, -0.04))
    kozep = j.index[150]
    assert im.allapot_idopontban(j, kozep)["risk_on"] == j["risk_on"].iloc[150]
    # a sorozat kezdete ELŐTT nincs mit tudni
    assert im.allapot_idopontban(j, pd.Timestamp("2025-01-01", tz="UTC")) == {}


def test_hianyzo_proxy_eseten_is_fut():
    j = im.jellemzok({"RESZVENY": _proxy(0.05, 1), "KOTVENY": _proxy(-0.04, 2)})
    assert not j.empty and "risk_on" in j.columns


def test_ures_bemenet():
    assert im.jellemzok({}).empty
    assert im.allapot_idopontban(pd.DataFrame(), pd.Timestamp.now(tz="UTC")) == {}
    assert im.risk_on_index({}) is None


def test_kockazati_szorzo_csak_szelsoseges_rezsimben_avatkozik():
    assert im.kockazati_szorzo(-0.4, "VÉTEL") == 0.5     # risk-off + long -> fékez
    assert im.kockazati_szorzo(0.4, "ELADÁS") == 0.5     # risk-on + short -> fékez
    assert im.kockazati_szorzo(0.0, "VÉTEL") == 1.0      # semleges -> nincs beavatkozás
    assert im.kockazati_szorzo(-0.4, "ELADÁS") == 1.0    # risk-off + short -> rendben
    assert im.kockazati_szorzo(None, "VÉTEL") == 1.0     # adat nélkül nincs beavatkozás


# ══════════════════════════════════════════════════ gyorsabb trigger (strategy.py)
def test_hiszto_trigger_korabban_jelez_mint_a_kereszt():
    """A 'késleltetett indikátor' kritikára: a hisztogram-fordulás tényleg
    megelőzi a tényleges kereszteződést."""
    from strategy import add_indicators, score_entry, score_entry_gyors
    rng = np.random.default_rng(5)
    n = 700
    t = np.arange(n)
    close = np.abs(100 + t * 0.06 + np.cumsum(rng.standard_normal(n) * 0.4)
                   + np.sin(t / 13) * 5) + 5
    df = add_indicators(pd.DataFrame({
        "open": close, "high": close + 0.5, "low": close - 0.5, "close": close,
        "volume": 1e6 + rng.integers(0, 9e5, n)}))

    def jelek(scorer, **kw):
        return [(i, scorer(df.iloc[i - 1], df.iloc[i], allow_short=True,
                           min_score=1, **kw)[0]) for i in range(210, len(df))]

    kereszt = [(i, d) for i, d in jelek(score_entry) if d != "KIVÁRÁS"]
    hiszto = [(i, d) for i, d in jelek(score_entry_gyors, trigger="hiszto") if d != "KIVÁRÁS"]
    assert kereszt and hiszto
    elonyok = [i - max(j for j, dd in hiszto if dd == d and j <= i and i - j <= 10)
               for i, d in kereszt
               if any(dd == d and j <= i and i - j <= 10 for j, dd in hiszto)]
    assert elonyok and np.mean(elonyok) > 0


def test_gyors_trigger_nem_valtoztat_a_szavazatokon():
    """A gyorsítás CSAK az időzítést változtatja — a 6 szavazat logikája azonos."""
    from strategy import add_indicators, score_entry, score_entry_gyors
    rng = np.random.default_rng(5)
    n = 500
    close = np.abs(100 + np.arange(n) * 0.06 + np.cumsum(rng.standard_normal(n) * 0.4)) + 5
    df = add_indicators(pd.DataFrame({
        "open": close, "high": close + 0.5, "low": close - 0.5, "close": close,
        "volume": 1e6 + rng.integers(0, 9e5, n)}))
    for i in range(210, len(df)):
        a = score_entry(df.iloc[i - 1], df.iloc[i], allow_short=True, min_score=1)
        b = score_entry_gyors(df.iloc[i - 1], df.iloc[i], allow_short=True, min_score=1)
        if a[0] != "KIVÁRÁS" and b[0] != "KIVÁRÁS":
            assert (a[0], a[1]) == (b[0], b[1])
