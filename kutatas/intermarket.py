# intermarket.py
# INTERMARKET REZSIM — más piacok állapotából származó kontextus a döntéshez.
#
# A GONDOLAT (egy szakmai kritikából): a technikai indikátorok EGYETLEN termék múltjából
# számolnak, ezért késleltetettek. Az intermarket megközelítés azt nézi, mit üzennek a
# KAPCSOLÓDÓ piacok — pl. az olaj a kanadai dollárra, a kínai kereslet a nyersanyagokra.
# Ez nem jövőbelátás, de más információ, mint amit a papír saját ára hordoz.
#
# A MI KORLÁTUNK ÉS MEGOLDÁSUNK: a botunk amerikai RÉSZVÉNYT kereskedik (Alpaca), nincs
# deviza (CAD/AUD) és nincs valódi nyersanyag-határidős. Ezért ETF-PROXYKAT használunk,
# amik mind elérhetők ugyanazon a brókeren és ugyanazzal az adatlekéréssel:
#
#     olaj        -> USO / XLE      (energia)
#     réz         -> CPER           ("Dr. Copper" — globális ipari kereslet)
#     Kína        -> FXI            (kínai nagyvállalatok)
#     dollár      -> UUP            (erős dollár = szűkülő likviditás)
#     kötvény     -> TLT            (hosszú lejáratú állampapír = menekülőeszköz)
#     arany       -> GLD            (menekülőeszköz)
#     részvény    -> SPY / QQQ      (a kockázatvállalás mércéje)
#
# EZ A MODUL TISZTA: nincs benne Alpaca-hívás, hálózat vagy UI — csak matek.
# Így hálózat nélkül is unit-tesztelhető, és a backtest ugyanazt futtatja, mint az élő.
#
# FONTOS ELVÁRÁS-KEZELÉS: az intermarket összefüggések NEM állandók. Az olaj-CAD kapcsolat
# évekig erős, majd szétesik. Ezért a modul nem "szabályokat" mond, hanem MÉRHETŐ
# jellemzőket ad — hogy a visszamérés döntse el, van-e bennük érték.

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
import numpy as np
import pandas as pd

# ---------------------------------------------------------------- proxy-univerzum
PROXIK = {
    "OLAJ":     "USO",    # olaj-ár
    "ENERGIA":  "XLE",    # energiaszektor (az olajnál likvidebb)
    "REZ":      "CPER",   # réz — globális ipari kereslet mérője
    "KINA":     "FXI",    # kínai nagyvállalatok
    "DOLLAR":   "UUP",    # amerikai dollár indexe
    "KOTVENY":  "TLT",    # 20+ éves állampapír
    "ARANY":    "GLD",    # arany
    "RESZVENY": "SPY",    # széles amerikai részvénypiac
}

# A "kockázatvállalás" (risk-on) mérésére: mi számít kockázatos, és mi menedék.
KOCKAZATOS = ["RESZVENY", "REZ", "KINA", "ENERGIA"]
MENEDEK = ["KOTVENY", "ARANY", "DOLLAR"]


def hozamok(zaro_arak, periodus=1):
    """Százalékos hozam egy záróár-sorozatból. pandas Series be, Series ki."""
    s = pd.Series(zaro_arak, dtype=float)
    return s.pct_change(periodus)


def relativ_ero(sorozat, ablak=20):
    """RELATÍV ERŐ: hol áll az ár a saját közelmúltjához képest, 0..1 skálán.

    0,9 -> az elmúlt `ablak` gyertya felső 10%-ában van (erős).
    0,1 -> az alsó 10%-ban (gyenge).
    Azért percentilis és nem nyers hozam, mert így KÜLÖNBÖZŐ volatilitású piacok
    (arany vs réz) összehasonlíthatók és összeadhatók.
    """
    s = pd.Series(sorozat, dtype=float)
    return s.rolling(ablak).rank(pct=True)


def korrelacio(a, b, ablak=60):
    """Gördülő korreláció két hozamsorozat között (−1..+1).

    MIÉRT HOZAMON és nem áron: két emelkedő trendű ár korrelációja mindig ~1 lesz,
    ez félrevezető ("spurious correlation"). A hozamok korrelációja a valódi együttmozgás.
    """
    x, y = pd.Series(a, dtype=float), pd.Series(b, dtype=float)
    return x.rolling(ablak).corr(y)


def risk_on_index(relativ_erok):
    """KOCKÁZATVÁLLALÁSI INDEX (−1 .. +1).

    relativ_erok: {kulcs: relatív erő 0..1} pillanatkép (lásd relativ_ero).
    A kockázatos eszközök átlagos ereje MÍNUSZ a menedékeszközök átlagos ereje.

      +1 közelében: a pénz a kockázatos eszközökbe áramlik (risk-on)
      -1 közelében: menekülés a kötvénybe/aranyba/dollárba (risk-off)

    Hiányzó adat esetén a rendelkezésre állókból számol; ha semmi nincs, None.
    """
    k = [relativ_erok[x] for x in KOCKAZATOS
         if x in relativ_erok and relativ_erok[x] is not None and relativ_erok[x] == relativ_erok[x]]
    m = [relativ_erok[x] for x in MENEDEK
         if x in relativ_erok and relativ_erok[x] is not None and relativ_erok[x] == relativ_erok[x]]
    if not k and not m:
        return None
    ka = float(np.mean(k)) if k else 0.5
    ma = float(np.mean(m)) if m else 0.5
    return float(np.clip(ka - ma, -1.0, 1.0))


def rezsim_cimke(risk_on, hatar=0.15):
    """Emberi olvasatú címke a risk_on indexből."""
    if risk_on is None:
        return "ISMERETLEN"
    if risk_on >= hatar:
        return "RISK-ON"
    if risk_on <= -hatar:
        return "RISK-OFF"
    return "SEMLEGES"


def jellemzok(proxy_dfs, ablak=20, korr_ablak=60):
    """A teljes intermarket jellemző-készlet IDŐSORKÉNT.

    proxy_dfs: {kulcs: DataFrame}, mindegyikben 'timestamp' és 'close' oszlop.
      A kulcsok a PROXIK kulcsai (OLAJ, REZ, ...). Hiányzó proxy megengedett.

    Visszaad: DataFrame 'timestamp' indexszel és ezekkel az oszlopokkal:
      re_<KULCS>        — relatív erő 0..1 minden proxyra
      risk_on           — kockázatvállalási index (−1..+1)
      rezsim            — RISK-ON / SEMLEGES / RISK-OFF / ISMERETLEN
      korr_reszveny_kotveny — a részvény és a kötvény gördülő korrelációja

    A korr_reszveny_kotveny önmagában is jelzés: normál piacon negatív (a kötvény
    ellensúlyoz). Ha POZITÍVBA fordul, az gyakran stressz — együtt esik minden,
    és a szokásos diverzifikáció nem véd.
    """
    if not proxy_dfs:
        return pd.DataFrame()

    # közös időtengely: az összes proxy timestamp-jének metszete
    sorozatok = {}
    for kulcs, df in proxy_dfs.items():
        if df is None or len(df) == 0:
            continue
        d = df[["timestamp", "close"]].copy()
        d["timestamp"] = pd.to_datetime(d["timestamp"], utc=True)
        sorozatok[kulcs] = d.set_index("timestamp")["close"].astype(float)
    if not sorozatok:
        return pd.DataFrame()

    arak = pd.DataFrame(sorozatok).sort_index()
    # hiányzó pontok kitöltése az utolsó ismert árral (a proxyk naptára eltérhet)
    arak = arak.ffill()

    ki = pd.DataFrame(index=arak.index)
    for kulcs in arak.columns:
        ki["re_" + kulcs] = relativ_ero(arak[kulcs], ablak).values

    ki["risk_on"] = [
        risk_on_index({k: sor.get("re_" + k) for k in arak.columns})
        for _, sor in ki.iterrows()
    ]
    ki["rezsim"] = [rezsim_cimke(x) for x in ki["risk_on"]]

    if "RESZVENY" in arak.columns and "KOTVENY" in arak.columns:
        ki["korr_reszveny_kotveny"] = korrelacio(
            arak["RESZVENY"].pct_change(), arak["KOTVENY"].pct_change(), korr_ablak).values
    else:
        ki["korr_reszveny_kotveny"] = np.nan

    return ki


def allapot_idopontban(jellemzo_df, ts):
    """A LEGUTOLSÓ ISMERT intermarket állapot egy adott időpontban.

    KRITIKUS A VISSZAMÉRÉS HELYESSÉGÉHEZ: szigorúan `ts`-ig (bezárólag) néz vissza —
    soha nem használ jövőbeli adatot. Ez a "look-ahead bias" leggyakoribb forrása.
    Visszaad: dict, vagy üres dict, ha nincs adat.
    """
    if jellemzo_df is None or len(jellemzo_df) == 0:
        return {}
    ts = pd.Timestamp(ts)
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    korabbi = jellemzo_df[jellemzo_df.index <= ts]
    if len(korabbi) == 0:
        return {}
    return korabbi.iloc[-1].to_dict()


def kockazati_szorzo(risk_on, irany, eros=0.25):
    """JAVASLAT (nem szabály): mennyivel súlyozzuk a pozíciót az intermarket állapot alapján?

    A logika: erős risk-off rezsimben a LONG oldalt fogjuk vissza, erős risk-on
    rezsimben a SHORT oldalt. Semleges tartományban nincs beavatkozás (1,0).

    FIGYELEM: ezt a függvényt a rendszer alapból NEM használja. Előbb a
    backtest_intermarket.py-nak kell kimutatnia, hogy egyáltalán van benne érték.
    A múltbeli összefüggés nem garancia — az intermarket kapcsolatok elromolhatnak.
    """
    if risk_on is None or risk_on != risk_on:
        return 1.0
    if irany == "VÉTEL" and risk_on <= -eros:
        return 0.5
    if irany == "ELADÁS" and risk_on >= eros:
        return 0.5
    return 1.0
