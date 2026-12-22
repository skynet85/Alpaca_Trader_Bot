# konyv.py
# AJÁNLATI KÖNYV (L2) — kriptóra ez nálunk VALÓDI mélységi adat, nem proxy.
#
# MIÉRT KÜLÖN MODUL: a részvényre az Alpaca csak a legjobb ajánlatot (NBBO) adja, ezért
# ott a tape-ből kellett rekonstruálni az agressziót (lásd tape.py). KRIPTÓRA viszont az
# Alpaca ad TÖBB SZINTŰ (L2) ajánlati könyvet — vagyis itt ténylegesen látszik, mekkora
# mennyiség vár a vételi és az eladási oldalon, több árszinten.
#
# EBBŐL SZÁRMAZIK, AMI A TECHNIKAI INDIKÁTORBÓL NEM:
#   - KÖNYV-EGYENSÚLYTALANSÁG: melyik oldalon van több várakozó mennyiség (JELEN idejű
#     állapot, nem múltbeli árból számolt).
#   - MICROPRICE (súlyozott középár): a mennyiséggel súlyozott "valódi" középár. Ha a
#     vételi oldalon sokkal több mennyiség áll, a valós ár közelebb van az ask-hoz.
#   - MÉLYSÉG: mekkora mennyiség áll egyáltalán a könyvben — ez a likviditás mérője.
#
# ══════ ŐSZINTE KORLÁTOK ══════
#   1. Az ajánlati könyv PILLANATKÉP, és gyorsan változik. A benne lévő ajánlatok nagy
#      része törlődik teljesülés nélkül — a könyv-imbalance ezért zajos és manipulálható
#      (spoofing). NE tekintsd önmagában jelzésnek.
#   2. A kriptó tőzsdék töredezettek: az Alpaca könyve nem a "teljes piac".
#   3. A botunk kriptón CSAK long, és a trend-szűrő miatt jelenleg ritkán köt — vagyis
#      ennek a modulnak most korlátozott a gyakorlati haszna. Kutatási eszköznek épült.
#
# A MATEMATIKA TISZTA (hálózat nélkül tesztelhető); az Alpaca csak a lekérő függvényben.

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
import numpy as np


def _szintek(oldal, max_szint=None):
    """Az ajánlati oldal (ár, mennyiség) párokká alakítása.

    Elfogad többféle alakot, mert az SDK és a nyers JSON is előfordulhat:
      [{'p':..,'s':..}], [{'price':..,'size':..}], [(ar, db), ...],
      vagy objektumok .price/.size attribútummal.
    """
    ki = []
    for x in (oldal or []):
        ar = db = None
        if isinstance(x, dict):
            ar = x.get("p", x.get("price"))
            db = x.get("s", x.get("size"))
        elif isinstance(x, (list, tuple)) and len(x) >= 2:
            ar, db = x[0], x[1]
        else:
            ar, db = getattr(x, "price", None), getattr(x, "size", None)
        try:
            ar, db = float(ar), float(db)
        except (TypeError, ValueError):
            continue
        if ar > 0 and db > 0:
            ki.append((ar, db))
        if max_szint and len(ki) >= max_szint:
            break
    return ki


def konyv_metrikak(bids, asks, szintek=10):
    """A könyv állapotának összefoglalása.

    bids: vételi oldal (legjobb elöl), asks: eladási oldal (legjobb elöl).
    szintek: hány árszintet veszünk figyelembe oldalanként.

    Visszaad dict:
      elerheto        — van-e értelmezhető adat
      legjobb_bid/ask, spread, spread_pct
      bid_mennyiseg / ask_mennyiseg / ossz_mennyiseg
      imbalance       — (bid−ask)/(bid+ask), −1..+1. Pozitív = több vételi várakozás.
      microprice      — mennyiséggel súlyozott középár
      microprice_elteres_pct — mennyivel tér el a sima középártól (%)
    """
    b = _szintek(bids, szintek)
    a = _szintek(asks, szintek)
    if not b or not a:
        return {"elerheto": False}

    legjobb_bid, legjobb_ask = b[0][0], a[0][0]
    if legjobb_ask <= 0 or legjobb_bid <= 0 or legjobb_ask < legjobb_bid:
        return {"elerheto": False}

    bid_db = sum(d for _, d in b)
    ask_db = sum(d for _, d in a)
    ossz = bid_db + ask_db
    imb = (bid_db - ask_db) / ossz if ossz > 0 else 0.0

    kozep = (legjobb_bid + legjobb_ask) / 2.0
    # microprice: a SZEMBEN álló mennyiséggel súlyozunk — ha a vételi oldalon nagy a
    # mennyiség, az ár felfelé "húz", tehát az ask kap nagyobb súlyt.
    b1, a1 = b[0][1], a[0][1]
    micro = ((legjobb_ask * b1) + (legjobb_bid * a1)) / (b1 + a1) if (b1 + a1) > 0 else kozep
    spread = legjobb_ask - legjobb_bid

    return {
        "elerheto": True,
        "legjobb_bid": legjobb_bid, "legjobb_ask": legjobb_ask,
        "spread": spread, "spread_pct": (spread / kozep * 100) if kozep else 0.0,
        "kozepar": kozep,
        "bid_mennyiseg": bid_db, "ask_mennyiseg": ask_db, "ossz_mennyiseg": ossz,
        "imbalance": float(np.clip(imb, -1.0, 1.0)),
        "microprice": micro,
        "microprice_elteres_pct": ((micro - kozep) / kozep * 100) if kozep else 0.0,
        "szintek_bid": len(b), "szintek_ask": len(a),
    }


def nyomas_cimke(imbalance, hatar=0.25):
    """Emberi olvasatú címke a könyv-egyensúlytalanságból.

    FIGYELEM: a könyv-imbalance NEM irányjelzés önmagában. A várakozó ajánlatok nagy
    része törlődik, és szándékosan félrevezető ajánlatok is előfordulnak (spoofing).
    Kontextusnak jó, döntési szabálynak önmagában NEM.
    """
    if imbalance is None or imbalance != imbalance:
        return "ISMERETLEN"
    if imbalance >= hatar:
        return "VÉTELI TÚLSÚLY"
    if imbalance <= -hatar:
        return "ELADÁSI TÚLSÚLY"
    return "KIEGYENSÚLYOZOTT"


def likviditas_ok(metrikak, min_ossz_mennyiseg=0.0, max_spread_pct=0.5):
    """Elég likvid-e a könyv a belépéshez? (kemény szűrő, nem szavazat)

    Visszaad: (rendben, indok)
    """
    if not metrikak or not metrikak.get("elerheto"):
        return True, ""          # adat hiányában nem tiltunk (graceful degradation)
    if max_spread_pct and metrikak["spread_pct"] > max_spread_pct:
        return False, f"széles könyv-spread ({metrikak['spread_pct']:.2f}% > {max_spread_pct}%)"
    if min_ossz_mennyiseg and metrikak["ossz_mennyiseg"] < min_ossz_mennyiseg:
        return False, f"vékony könyv ({metrikak['ossz_mennyiseg']:.4f} < {min_ossz_mennyiseg})"
    return True, ""


# ----------------------------------------------------------------------
# ADATLEKÉRÉS — csak itt van Alpaca (lusta import)
# ----------------------------------------------------------------------
def konyv_lekerese(symbol, api_key=None, secret_key=None, szintek=10):
    """Kriptó L2 ajánlati könyv pillanatkép az Alpacától.

    symbol: pl. 'BTC/USD'. Visszaad: konyv_metrikak(...) eredménye, hibánál
    {'elerheto': False, 'hiba': ...} — a hívó fél sose kapjon kivételt.
    """
    try:
        from alpaca.data.historical import CryptoHistoricalDataClient
        from alpaca.data.requests import CryptoLatestOrderbookRequest
        from config import ALPACA_API_KEY, ALPACA_SECRET_KEY
        kliens = CryptoHistoricalDataClient(api_key or ALPACA_API_KEY,
                                            secret_key or ALPACA_SECRET_KEY)
        valasz = kliens.get_crypto_latest_orderbook(
            CryptoLatestOrderbookRequest(symbol_or_symbols=symbol))
        ob = valasz.get(symbol) if isinstance(valasz, dict) else None
        if ob is None:
            return {"elerheto": False, "hiba": "nincs könyv-adat erre a termékre"}
        m = konyv_metrikak(getattr(ob, "bids", None), getattr(ob, "asks", None), szintek)
        m["symbol"] = symbol
        return m
    except Exception as e:
        return {"elerheto": False, "hiba": str(e)[:120]}
