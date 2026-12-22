# tape.py
# ORDER FLOW A KÖTÉS-SZALAGBÓL ("poor man's footprint").
#
# A GONDOLAT: a valódi footprint/DOM elemzéshez teljes mélységű ajánlati könyv kell
# (pl. CME full depth). Az Alpaca részvényre NEM ad teljes mélységet — viszont ad
# KÖTÉSEKET (trades) és legjobb vételi/eladási ajánlatot (NBBO quotes). Ebből a
# footprint LÉNYEGE rekonstruálható: minden kötésről eldönthető, hogy a VEVŐ vagy az
# ELADÓ volt-e az agresszív fél (aki "átlépett" a másik oldal árára).
#
# Ez az ún. QUOTE RULE (Lee–Ready algoritmus egyszerűsített változata):
#     kötés az ask-on vagy felette  -> a VEVŐ volt agresszív (piaci vétel)
#     kötés a bid-en vagy alatta    -> az ELADÓ volt agresszív (piaci eladás)
#     kötés a spread közepén        -> bizonytalan (tick-szabállyal pótoljuk)
#
# Ebből származik a DELTA (vevő- mínusz eladó-vezérelt volumen) és a KUMULATÍV DELTA,
# ami a tényleges agresszív nyomást mutatja — nem a múltbeli árból számolva, hanem
# abból, hogy KI LÉPETT ÁT. Ez az, amiben ez érdemben más, mint egy MACD.
#
# ══════ FONTOS KORLÁT, AMIT NEM SZABAD ELHALLGATNI ══════
# Az elemzés annyit ér, amennyit a feed lát. Az IEX feed a teljes amerikai forgalomnak
# csak egy KIS SZELETÉT látja — abból számolt delta inkább félrevezet, mint segít.
# Értelmes eredményhez SIP (konszolidált, fizetős) feed kell. A modul ezért mindig
# visszaadja, melyik feedből dolgozott, és figyelmeztet.
#
# EZ A MODUL TISZTA: a matematika hálózat nélkül fut és unit-tesztelhető; az
# adatlekérés külön függvényben van, az Alpaca csak ott jelenik meg.

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
import numpy as np
import pandas as pd

SEMLEGES, VEVO, ELADO = 0, 1, -1


def aggresszor_oldal(ar, bid, ask, elozo_ar=None):
    """Ki volt az AGRESSZÍV fél ebben a kötésben?

    Visszaad: VEVO (+1) / ELADO (−1) / SEMLEGES (0)

    Elsődleges a quote rule (az ask-on vevő, a bid-en eladó). Ha a kötés a spread
    KÖZEPÉN történt (pl. sötét pool, középár-teljesítés), a quote rule nem dönt —
    ilyenkor a TICK SZABÁLY segít: az előző kötéshez képest feljebb történt-e.
    Ha az sincs, marad a SEMLEGES (nem tippelünk).
    """
    if ar is None or ar != ar:
        return SEMLEGES
    if bid is not None and bid == bid and ask is not None and ask == ask and ask >= bid:
        kozep = (bid + ask) / 2.0
        if ar >= ask:
            return VEVO
        if ar <= bid:
            return ELADO
        if ar > kozep:
            return VEVO
        if ar < kozep:
            return ELADO
    # tick szabály tartalékként
    if elozo_ar is not None and elozo_ar == elozo_ar:
        if ar > elozo_ar:
            return VEVO
        if ar < elozo_ar:
            return ELADO
    return SEMLEGES


def oldalak(kotesek):
    """Egy kötés-tábla minden sorára megállapítja az agresszort.

    kotesek: DataFrame 'price','size' oszlopokkal; opcionálisan 'bid','ask'
             (a kötés pillanatában érvényes legjobb ajánlatok).
    Visszaad: az eredeti tábla 'oldal' és 'elojeles_meret' oszlopokkal bővítve.
    """
    d = kotesek.copy().reset_index(drop=True)
    if "bid" not in d.columns:
        d["bid"] = np.nan
    if "ask" not in d.columns:
        d["ask"] = np.nan
    elozo = d["price"].shift()
    d["oldal"] = [
        aggresszor_oldal(p, b, a, e)
        for p, b, a, e in zip(d["price"], d["bid"], d["ask"], elozo)
    ]
    d["elojeles_meret"] = d["oldal"] * d["size"]
    return d


def delta(kotesek_oldallal):
    """DELTA: vevő-vezérelt mínusz eladó-vezérelt volumen.
    Pozitív = az agresszív vevők domináltak."""
    return float(kotesek_oldallal["elojeles_meret"].sum())


def kumulativ_delta(kotesek_oldallal):
    """A delta futó összege — ez a 'kumulatív delta' görbe."""
    return kotesek_oldallal["elojeles_meret"].cumsum()


def imbalance(kotesek_oldallal):
    """EGYENSÚLYTALANSÁG −1..+1 között: a delta a teljes volumenhez viszonyítva.

    Ez a delta MÉRETFÜGGETLEN változata: egy 10 000 részvényes delta mást jelent
    100 000 és 10 millió összvolumen mellett. −1 = tiszta eladói, +1 = tiszta vevői.
    """
    ossz = float(kotesek_oldallal["size"].sum())
    if ossz <= 0:
        return 0.0
    return float(np.clip(delta(kotesek_oldallal) / ossz, -1.0, 1.0))


def gyertya_flow(kotesek, gyertya_perc=60):
    """Gyertyánkénti order flow összesítés — ez a 'footprint' tábla lényege.

    kotesek: DataFrame 'timestamp','price','size' (+ opcionálisan 'bid','ask').
    Visszaad: DataFrame gyertyánként: volumen, delta, imbalance, ár-változás.
    """
    if kotesek is None or len(kotesek) == 0:
        return pd.DataFrame()
    d = oldalak(kotesek)
    d["timestamp"] = pd.to_datetime(d["timestamp"], utc=True)
    d = d.set_index("timestamp").sort_index()
    szabaly = f"{int(gyertya_perc)}min"
    g = d.resample(szabaly)
    ki = pd.DataFrame({
        "volumen": g["size"].sum(),
        "delta": g["elojeles_meret"].sum(),
        "kotes_szam": g["size"].size(),
        "nyito": g["price"].first(),
        "zaro": g["price"].last(),
    }).dropna(subset=["nyito"])
    ki["imbalance"] = np.where(ki["volumen"] > 0, ki["delta"] / ki["volumen"], 0.0)
    ki["ar_valtozas"] = ki["zaro"] - ki["nyito"]
    ki["kum_delta"] = ki["delta"].cumsum()
    return ki


def divergencia(flow, ablak=3):
    """DELTA-DIVERGENCIA: az ár és az agresszív nyomás ellentmond egymásnak.

    Klasszikus order flow jelzés: ha az ár ÚJ CSÚCSRA megy, de a kumulatív delta
    NEM követi, akkor az emelkedést nem az agresszív vétel hajtja — gyakran kifulladás.
    Visszaad: +1 (bearish divergencia: ár fel, delta nem), −1 (bullish), 0 (nincs).

    ŐSZINTÉN: ez a jelzés népszerű, de önmagában NEM bizonyítottan nyereséges —
    pont ezért kell visszamérni, nem elhinni.
    """
    if flow is None or len(flow) < ablak + 1:
        return pd.Series(dtype=float)
    ar_max = flow["zaro"].rolling(ablak).max()
    kd_max = flow["kum_delta"].rolling(ablak).max()
    ar_min = flow["zaro"].rolling(ablak).min()
    kd_min = flow["kum_delta"].rolling(ablak).min()
    ki = pd.Series(0.0, index=flow.index)
    ki[(flow["zaro"] >= ar_max) & (flow["kum_delta"] < kd_max)] = 1.0
    ki[(flow["zaro"] <= ar_min) & (flow["kum_delta"] > kd_min)] = -1.0
    return ki


def abszorpcio(flow, vol_kuszob=1.5, ar_kuszob=0.25):
    """ABSZORPCIÓ: nagy volumen, alig ármozgás — valaki 'elnyeli' az agressziót.

    Ha kiugró forgalom mellett az ár nem megy sehova, az azt jelenti, hogy egy nagy
    szereplő a másik oldalon passzívan teljesít. Ez gyakran fordulópont közelében van.

    vol_kuszob: a volumen az átlag ennyiszerese felett legyen
    ar_kuszob:  az ármozgás a saját szórásának ennyiszerese ALATT legyen
    """
    if flow is None or len(flow) < 20:
        return pd.Series(dtype=bool)
    vol_atlag = flow["volumen"].rolling(20).mean()
    ar_szoras = flow["ar_valtozas"].abs().rolling(20).mean()
    return (flow["volumen"] > vol_atlag * vol_kuszob) & \
           (flow["ar_valtozas"].abs() < ar_szoras * ar_kuszob)


# ----------------------------------------------------------------------
# ADATLEKÉRÉS — csak itt van Alpaca (lusta import, hogy a modul e nélkül is menjen)
# ----------------------------------------------------------------------
def kotesek_lekerese(symbol, kezdo, veg, api_key=None, secret_key=None, feed=None):
    """Kötések + a hozzájuk tartozó legjobb ajánlatok lekérése.

    A quote-okat IDŐBEN VISSZAFELÉ párosítjuk a kötésekhez (merge_asof): minden
    kötéshez az a legutolsó ajánlat tartozik, ami a kötés ELŐTT érvényes volt.
    Ez kritikus — a kötés utáni quote-tal az osztályozás értelmetlen lenne.

    Visszaad: (DataFrame, info_dict). Az info tartalmazza a használt feedet és a
    figyelmeztetést, ha az nem SIP.
    """
    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.data.requests import StockTradesRequest, StockQuotesRequest
    from config import ALPACA_API_KEY, ALPACA_SECRET_KEY

    kliens = StockHistoricalDataClient(api_key or ALPACA_API_KEY,
                                       secret_key or ALPACA_SECRET_KEY)
    info = {"feed": feed or "alapértelmezett", "figyelmeztetes": ""}

    def _df(kerés, mezok):
        try:
            valasz = kerés()
        except Exception as e:
            info["figyelmeztetes"] = f"adatlekérési hiba: {str(e)[:80]}"
            return pd.DataFrame(columns=mezok)
        sorok = valasz.data.get(symbol, []) if hasattr(valasz, "data") else []
        return pd.DataFrame([{m: getattr(x, m, None) for m in mezok} for x in sorok])

    kw = {"feed": feed} if feed else {}
    t = _df(lambda: kliens.get_stock_trades(StockTradesRequest(
        symbol_or_symbols=symbol, start=kezdo, end=veg, **kw)),
        ["timestamp", "price", "size"])
    q = _df(lambda: kliens.get_stock_quotes(StockQuotesRequest(
        symbol_or_symbols=symbol, start=kezdo, end=veg, **kw)),
        ["timestamp", "bid_price", "ask_price"])

    if t.empty:
        info["figyelmeztetes"] = info["figyelmeztetes"] or "nem jött kötés-adat"
        return t, info

    t["timestamp"] = pd.to_datetime(t["timestamp"], utc=True)
    t = t.sort_values("timestamp")
    if not q.empty:
        q["timestamp"] = pd.to_datetime(q["timestamp"], utc=True)
        q = q.sort_values("timestamp").rename(
            columns={"bid_price": "bid", "ask_price": "ask"})
        t = pd.merge_asof(t, q[["timestamp", "bid", "ask"]],
                          on="timestamp", direction="backward")
    else:
        t["bid"] = np.nan; t["ask"] = np.nan
        info["figyelmeztetes"] = "nincs quote-adat -> csak tick-szabály (pontatlanabb)"

    if (feed or "").lower() != "sip":
        info["figyelmeztetes"] = (info["figyelmeztetes"] + " | " if info["figyelmeztetes"] else "") + \
            ("FIGYELEM: nem SIP feed. A részleges forgalom miatt a delta FÉLREVEZETŐ lehet — "
             "értelmes order flow elemzéshez konszolidált (SIP) adat kell.")
    return t, info
