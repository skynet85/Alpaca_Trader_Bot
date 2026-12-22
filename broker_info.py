# broker_info.py
# BRÓKER-OLDALI ESZKÖZINFÓ ÉS NAPTÁR
#
# Két valós hibát old meg:
#   1. A bot eddig VAKON küldött short megbízást. Ha egy papír nem shortolható,
#      vagy nincs kölcsönözhető készlet (easy_to_borrow=False), a megbízás
#      elszáll — feleslegesen, egy előre ellenőrizhető okból.
#   2. A napvégi zárás és a session-ablak fix időpontokra épült. A hivatalos
#      kereskedési naptár ismeri az ünnepnapokat és a FÉL NAPOS zárásokat
#      (pl. hálaadás után 13:00 ET), amiket a fix 16:00 feltevés elvét.
#
# ELV: graceful degradation. Ha a lekérdezés nem megy, ENGEDÜNK (nem blokkolunk
# vakon) — a bróker úgyis visszautasítja a hibás megbízást. Kivétel: a shortolás,
# ahol az ismeretlen állapot mellett is engedünk, de a hibát naplózzuk.

import time

import pandas as pd

_cache = {}


def _cache_get(kulcs, ttl):
    b = _cache.get(kulcs)
    if b and (time.time() - b[0]) < ttl:
        return b[1]
    return None


def _cache_set(kulcs, ertek):
    _cache[kulcs] = (time.time(), ertek)
    return ertek


# ----------------------------------------------------------------------
# ESZKÖZINFÓ
# ----------------------------------------------------------------------
def eszkoz_info(trading_client, symbol, ttl=3600):
    """
    Egy termék kereskedhetőségi adatai. Napon belül alig változik -> 1 óra cache.
    Visszaad: dict, vagy {'elerheto': False} ha nem sikerült lekérdezni.
    """
    kulcs = f"asset_{symbol}"
    gyorsitott = _cache_get(kulcs, ttl)
    if gyorsitott is not None:
        return gyorsitott
    try:
        a = trading_client.get_asset(symbol)
        info = {
            "elerheto": True,
            "tradable": bool(getattr(a, "tradable", True)),
            "shortable": bool(getattr(a, "shortable", False)),
            "easy_to_borrow": bool(getattr(a, "easy_to_borrow", False)),
            "fractionable": bool(getattr(a, "fractionable", False)),
            "marginable": bool(getattr(a, "marginable", False)),
        }
    except Exception:
        # A HIBÁT NEM CACHE-ELJÜK: egyetlen hálózati hiba egy órára "nem shortolhatónak"
        # jelölte volna a papírt, és némán kiszűrte volna a short jeleit.
        return {"elerheto": False, "tradable": True, "shortable": False,
                "easy_to_borrow": False, "fractionable": False, "marginable": False}
    return _cache_set(kulcs, info)


def shortolhato(info):
    """Shortolható-e a jelöltszűrő szerint? Ismeretlen állapotnál engedünk (a bróker
    úgyis elutasítja a hibás megbízást) — ugyanaz az elv, mint a belepes_engedelyezett-nél."""
    if not info or not info.get("elerheto", True):
        return True
    return bool(info.get("shortable"))


def belepes_engedelyezett(trading_client, symbol, dontes):
    """
    Szabad-e belépni ebbe a termékbe ebben az irányban?
    Visszaad: (engedélyezett, indoklás)
    """
    info = eszkoz_info(trading_client, symbol)
    if not info["elerheto"]:
        # Nem tudtuk ellenőrizni — engedünk, a bróker úgyis visszautasít, ha baj van
        return True, ""
    if not info["tradable"]:
        return False, f"{symbol} jelenleg nem kereskedhető"
    if dontes == "ELADÁS":
        if not info["shortable"]:
            return False, f"{symbol} nem shortolható"
        if not info["easy_to_borrow"]:
            return False, f"{symbol} nincs könnyen kölcsönözhető készlet (hard-to-borrow)"
    return True, ""


# ----------------------------------------------------------------------
# HIVATALOS KERESKEDÉSI NAPTÁR
# ----------------------------------------------------------------------
def mai_kereskedesi_nap(trading_client, nap=None, ttl=6 * 3600):
    """
    A megadott (alapból mai) nap hivatalos nyitása/zárása az Alpaca naptárából.
    Kezeli az ünnepnapokat (nincs bejegyzés) és a FÉL NAPOS zárásokat is.

    Visszaad: {'kereskedesi_nap': bool, 'nyitas': Timestamp|None,
               'zaras': Timestamp|None, 'fel_napos': bool, 'elerheto': bool}
    """
    nap = pd.Timestamp(nap or pd.Timestamp.now(tz="America/New_York")).date()
    kulcs = f"cal_{nap}"
    gyorsitott = _cache_get(kulcs, ttl)
    if gyorsitott is not None:
        return gyorsitott

    eredmeny = {"kereskedesi_nap": None, "nyitas": None, "zaras": None,
                "fel_napos": False, "elerheto": False}
    try:
        from alpaca.trading.requests import GetCalendarRequest
        napok = trading_client.get_calendar(GetCalendarRequest(start=nap, end=nap))
        eredmeny["elerheto"] = True
        if not napok:
            eredmeny["kereskedesi_nap"] = False      # ünnepnap / hétvége
        else:
            c = napok[0]
            nyitas = pd.Timestamp(f"{c.date} {c.open}", tz="America/New_York")
            zaras = pd.Timestamp(f"{c.date} {c.close}", tz="America/New_York")
            eredmeny.update({
                "kereskedesi_nap": True, "nyitas": nyitas, "zaras": zaras,
                # a rendes zárás 16:00 ET; ennél korábbi = fél napos kereskedés
                "fel_napos": zaras.hour < 16,
            })
    except Exception:
        return eredmeny                              # hibát nem cache-elünk
    return _cache_set(kulcs, eredmeny)


def _screener_client(api_key, secret_key):
    from alpaca.data.historical.screener import ScreenerClient
    return ScreenerClient(api_key=api_key, secret_key=secret_key)


def legaktivabbak(api_key, secret_key, top=20, szerint="volume", ttl=900):
    """
    A nap LEGAKTÍVABB részvényei (Alpaca screener).

    szerint: 'volume' (forgalom) vagy 'trades' (kötésszám).
    A kötésszám gyakran jobb likviditás-jelző daytrade-hez, mert a nagy volumen
    jöhet néhány blokk-kötésből is.

    Visszaad: [{'symbol','volume','trade_count'}, ...] — hiba esetén üres lista.
    """
    kulcs = f"actives_{szerint}_{top}"
    gyorsitott = _cache_get(kulcs, ttl)
    if gyorsitott is not None:
        return gyorsitott
    try:
        from alpaca.data.requests import MostActivesRequest
        valasz = _screener_client(api_key, secret_key).get_most_actives(
            MostActivesRequest(by=szerint, top=int(top)))
        adat = [{"symbol": a.symbol, "volume": float(a.volume),
                 "trade_count": float(a.trade_count)} for a in valasz.most_actives]
    except Exception:
        adat = []
    return _cache_set(kulcs, adat)


def mozgatok(api_key, secret_key, top=10, ttl=900):
    """
    A nap legnagyobb nyertesei és vesztesei (Alpaca screener).
    Visszaad: {'nyertesek': [...], 'vesztesek': [...]} — hiba esetén üres listákkal.
    """
    kulcs = f"movers_{top}"
    gyorsitott = _cache_get(kulcs, ttl)
    if gyorsitott is not None:
        return gyorsitott
    try:
        from alpaca.data.requests import MarketMoversRequest
        v = _screener_client(api_key, secret_key).get_market_movers(
            MarketMoversRequest(top=int(top)))

        def _alak(lista):
            return [{"symbol": m.symbol, "percent_change": float(m.percent_change),
                     "price": float(m.price)} for m in (lista or [])]

        adat = {"nyertesek": _alak(getattr(v, "gainers", None)),
                "vesztesek": _alak(getattr(v, "losers", None))}
    except Exception:
        adat = {"nyertesek": [], "vesztesek": []}
    return _cache_set(kulcs, adat)


def screener_jeloltek(api_key, secret_key, trading_client=None, top=20,
                      szerint="trades", min_ar=5.0, max_ar=2000.0,
                      csak_shortolhato=False, kizart=None):
    """
    Kereskedhető jelöltek a screenerből, MEGSZŰRVE.

    A nyers "most actives" lista tele lehet olyan papírral, amit a bot nem tud
    kereskedni: penny stock (széles spread), nem shortolható, nem kereskedhető.
    Ez a szűrés teszi használhatóvá a listát.

    ÁR-SZŰRÉS: a min_ar/max_ar paraméter korábban LÉTEZETT, de sosem hatott —
    a ciklus egyszerűen nem használta. Az oldalsávi "Min. ár $5" beállítás
    tehát semmit nem csinált, ezért juthatott át az INLF $4,54-en (8 jelzés,
    8 LLM-hívás, 0 kötés). A screener nem ad árat, ezért a legutolsó kötésből
    kérjük le — egy hívással, az összes jelöltre.

    Visszaad: (szimbólumok listája, részletes sorok listája)
    """
    kizart = set(kizart or [])
    nyers = legaktivabbak(api_key, secret_key, top=top * 2, szerint=szerint)
    arak = utolso_arak([a["symbol"] for a in nyers], api_key, secret_key) \
        if (min_ar or max_ar) else {}

    talalt, reszletek, elutasitva = [], [], []
    for a in nyers:
        s = a["symbol"]
        if s in kizart or len(talalt) >= top:
            continue
        info = eszkoz_info(trading_client, s) if trading_client is not None else None
        if info is not None and info["elerheto"]:
            if not info["tradable"]:
                elutasitva.append((s, "nem kereskedhető"))
                continue
            if csak_shortolhato and not (info["shortable"] and info["easy_to_borrow"]):
                elutasitva.append((s, "nem shortolható"))
                continue
        ar = arak.get(s)
        if ar is not None:
            if min_ar and ar < min_ar:
                elutasitva.append((s, f"túl olcsó (${ar:.2f})"))
                continue
            if max_ar and ar > max_ar:
                elutasitva.append((s, f"túl drága (${ar:,.0f})"))
                continue
        talalt.append(s)
        reszletek.append({**a, "ar": ar,
                          "shortolhato": bool(info and info["shortable"])})
    return talalt, reszletek, elutasitva


def utolso_arak(symbols, api_key, secret_key, ttl=300):
    """
    Legutolsó kötési ár több szimbólumra, EGY hívással.
    Hiba esetén üres dict — ilyenkor az ár-szűrés kimarad (nem blokkolunk).
    """
    symbols = [s for s in dict.fromkeys(symbols) if s]
    if not symbols:
        return {}
    kulcs = "arak_" + ",".join(sorted(symbols))
    gyorsitott = _cache_get(kulcs, ttl)
    if gyorsitott is not None:
        return gyorsitott
    try:
        from alpaca.data.historical import StockHistoricalDataClient
        from alpaca.data.requests import StockLatestTradeRequest
        kliens = StockHistoricalDataClient(api_key=api_key, secret_key=secret_key)
        valasz = kliens.get_stock_latest_trade(
            StockLatestTradeRequest(symbol_or_symbols=symbols))
        adat = {s: float(t.price) for s, t in valasz.items()
                if getattr(t, "price", None)}
    except Exception:
        adat = {}
    return _cache_set(kulcs, adat)


def belepesi_ablak(trading_client, kezdes_perc=30, veg_perc=30):
    """
    A belépési ablak a HIVATALOS nyitás/zárás alapján: nyitás után kezdes_perc,
    zárás előtt veg_perc. Fél napos kereskedésnél is helyesen szűkül.
    Visszaad: (ablakban_vagyunk, kezdet, veg) — naptár nélkül (None, None, None).
    """
    nap = mai_kereskedesi_nap(trading_client)
    if not nap["elerheto"] or not nap["kereskedesi_nap"]:
        return (False if nap["elerheto"] else None), None, None
    kezdet = nap["nyitas"] + pd.Timedelta(minutes=kezdes_perc)
    veg = nap["zaras"] - pd.Timedelta(minutes=veg_perc)
    most = pd.Timestamp.now(tz="America/New_York")
    return (kezdet <= most <= veg), kezdet, veg
