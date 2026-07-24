# execution.py
# VÉGREHAJTÁSI KÖLTSÉG — spread-mérés, spread-szűrő és limit-áras belépés.
#
# MIÉRT EZ A LEGFONTOSABB JAVÍTÁS: a bot eddig MARKET orderrel dolgozott, tehát
# minden be- és kiszállásnál megfizette a teljes spreadet. Napi 2-3 trade és
# $10-50-es célsáv mellett a spread a cél JELENTŐS hányada — mérés nélkül pedig
# láthatatlanul eszi a hozamot.
#
# Két eszköz:
#   1. SPREAD-SZŰRŐ: ne lépj be, ha a spread a stop-távolsághoz (ATR) képest nagy.
#      Széles spread = a trade már induláskor veszteségben van.
#   2. LIMIT ÁR: a market helyett limit — a spread egy részét megspórolod
#      (mid), vagy legalább a rossz fill ellen véd (agresszív).
#
# ELV: graceful degradation. Ha a quote nem elérhető, ENGEDÜNK és market-re
# esünk vissza — a végrehajtási optimalizálás sosem blokkolhatja a kereskedést.

import pandas as pd

# Limit-ár módok
MOD_MID = "mid"              # középár: a spread felét megspórolod, jó fill-esély
MOD_AGRESSZIV = "agressziv"  # a másik oldalon: szinte biztos fill, de a rossz fill ellen véd
MOD_PASSZIV = "passziv"      # a saját oldalon: legjobb ár, de gyakran nem tölt be


# Melyik adatforrás (feed) működött legutóbb? Csak egyszer próbáljuk a SIP-et:
# ha a fiók nem jogosult rá, minden hívásnál felesleges hibát kérnénk.
_FEED_ALLAPOT = {"reszveny": None}      # None = még nem tudjuk, 'sip' vagy 'iex'


def feed_allapot():
    """Melyik részvény-adatforrást használjuk? (diagnosztikához)"""
    return _FEED_ALLAPOT["reszveny"]


def get_quote(symbol, api_key=None, secret_key=None):
    """
    Aktuális bid/ask (Level 1). Kriptóra és részvényre is működik.

    ADATFORRÁS — EZ DÖNTŐ FONTOSSÁGÚ:
    Az Alpaca ingyenes csomagja alapértelmezetten az IEX feedet adja. Az IEX
    EGYETLEN tőzsde, az amerikai forgalom ~2-3%-a. A könyvének teteje sokszor
    nagyságrendekkel szélesebb a valós, konszolidált NBBO-nál.
    Valós példa (2026-07-22): SNDK spread 2,12% (~$33), miközben a papír ATR-je
    $21,7 és óránként ~$800M forog — ekkora spread a valóságban lehetetlen.
    Ezért: előbb a SIP (konszolidált) feedet kérjük, és csak ha a fiók nem
    jogosult rá, esünk vissza IEX-re — de akkor a quote-ot MEGBÍZHATÓSÁGI
    vizsgálatnak vetjük alá (lásd quote_megbizhato).

    Visszaad: dict a spread-metrikákkal, vagy {'elerheto': False} hiba esetén.
    """
    try:
        from core.crypto import is_crypto
        if is_crypto(symbol):
            # Kriptónál nincs IEX/SIP megkülönböztetés — egy konszolidált forrás van
            from alpaca.data.historical.crypto import CryptoHistoricalDataClient
            from alpaca.data.requests import CryptoLatestQuoteRequest
            kliens = CryptoHistoricalDataClient(api_key=api_key, secret_key=secret_key)
            q = kliens.get_crypto_latest_quote(
                CryptoLatestQuoteRequest(symbol_or_symbols=symbol))[symbol]
            hasznalt_feed = "crypto"
        else:
            from alpaca.data.historical import StockHistoricalDataClient
            from alpaca.data.requests import StockLatestQuoteRequest
            kliens = StockHistoricalDataClient(api_key=api_key, secret_key=secret_key)

            ismert = _FEED_ALLAPOT["reszveny"]
            sorrend = [ismert] if ismert else ["sip", "iex"]
            q, hasznalt_feed, utolso_hiba = None, None, None
            for feed in sorrend:
                try:
                    q = kliens.get_stock_latest_quote(StockLatestQuoteRequest(
                        symbol_or_symbols=symbol, feed=feed))[symbol]
                    hasznalt_feed = feed
                    _FEED_ALLAPOT["reszveny"] = feed
                    break
                except Exception as e:
                    utolso_hiba = e                  # tipikusan: nincs SIP jogosultság
            if q is None:
                raise utolso_hiba or RuntimeError("nincs quote")

        bid, ask = float(q.bid_price), float(q.ask_price)
        if bid <= 0 or ask <= 0 or ask < bid:
            return {"elerheto": False}
        mid = (bid + ask) / 2.0
        spread = ask - bid
        return {"elerheto": True, "bid": bid, "ask": ask, "mid": mid,
                "spread": spread, "spread_pct": (spread / mid * 100) if mid else 0.0,
                "bid_size": float(getattr(q, "bid_size", 0) or 0),
                "ask_size": float(getattr(q, "ask_size", 0) or 0),
                "feed": hasznalt_feed}
    except Exception:
        return {"elerheto": False}


def spread_metrikak(quote, atr):
    """
    A spread viszonyítása a VÁRHATÓ MOZGÁSHOZ (ATR). Ez a mérvadó, nem az
    abszolút centérték: egy 5 centes spread olcsó egy $2 ATR-ű papíron,
    de drága egy 20 centes ATR-űn.
    Visszaad: (spread_az_atr_szazalekaban, spread_szazalek_arban)
    """
    if not quote.get("elerheto"):
        return None, None
    atr = float(atr) if atr and not pd.isna(atr) else 0.0
    atr_pct = (quote["spread"] / atr * 100) if atr > 0 else None
    return atr_pct, quote.get("spread_pct")


# A MEGKÜLÖNBÖZTETŐ A LIKVIDITÁS — nem az ATR-arány.
#
# Ezt majdnem elrontottuk. Kézenfekvőnek tűnt azt mondani: "valós spread sosem
# nagyobb az ATR-nél". A 2026-07-22-i adatok viszont megcáfolják:
#     INLF  ATR = az ár 13,59%-a (!), forgalom $16,8M/gyertya, spread 15%
#           -> ez egy alacsony közkézhányadú, +38%/óra futó papír.
#              Ekkora spread NÁLA TELJESEN VALÓS. A szűrőnek meg KELL fognia.
#     SNDK  ATR = az ár 1,37%-a, forgalom $797M/gyertya, spread 2,12%
#           -> egy ekkora forgalmú papírnak fizikailag nem lehet 2%-os
#              spreadje. EZ a mérési hiba (IEX egyetlen tőzsde könyve).
#
# Az ATR-arány mindkettőt "irreálisnak" mondta volna (126% vs 154%), és
# átengedte volna az INLF-et — pont a veszélyes irányba tévedve.
# A forgalom viszont élesen szétválasztja őket. Ezért CSAK nagy forgalmú
# papírnál merjük felülbírálni a mérést; minden más esetben hiszünk neki.
LIKVID_FORGALOM_USD = 100_000_000     # gyertyánkénti dollárforgalom küszöbe
LIKVID_MAX_SPREAD_PCT = 0.5           # efelett likvid papírnál: mérési hiba


def quote_megbizhato(quote, atr=None, referencia_ar=None, bar_forgalom=None):
    """
    Elég megbízható-e ez a quote ahhoz, hogy MEGTILTSON egy belépést?

    MIÉRT KELL: a rendszer alapelve, hogy amit nem tudunk megmérni, az nem
    blokkolhat kereskedést (graceful degradation). Egy IEX-ből jövő, abszurd
    quote NEM valós mérés — ezért nem is vétózhat.

    DE ÓVATOSAN: a felülbírálás veszélyesebb, mint a téves blokkolás. Egy
    kihagyott trade nem kerül pénzbe; egy valóban 15%-os spreaden megnyitott
    pozíció igen. Ezért a felülbírálás feltétele SZŰK: csak akkor, ha a papír
    forgalma miatt a mért spread fizikailag lehetetlen.

    bar_forgalom: az utolsó gyertya dollárforgalma (ár × volumen). Enélkül
      nem bírálunk felül — inkább higgyünk a mérésnek.

    Visszaad: (megbizhato, indok)
    """
    if not quote.get("elerheto"):
        return False, "nincs quote"

    # 1. Van-e egyáltalán mennyiség a két oldalon? (üres könyv teteje)
    bs, a_s = quote.get("bid_size"), quote.get("ask_size")
    if bs is not None and a_s is not None and (bs <= 0 or a_s <= 0):
        return False, "üres a könyv egyik oldala"

    # 2. A quote a friss ár közelében van-e? Egy elavult quote messze elsodródik.
    if referencia_ar and referencia_ar > 0:
        atr_ = float(atr) if atr and not pd.isna(atr) else 0.0
        turhato = max(3 * atr_, 0.03 * referencia_ar)
        if abs(quote["mid"] - referencia_ar) > turhato:
            return False, (f"a quote elsodródott a friss ártól "
                           f"(mid {quote['mid']:.4f} vs ár {referencia_ar:.4f})")

    # 3. Nagy forgalmú papír nem lehet széles spreadű — ott a mérés a hibás.
    if (bar_forgalom and bar_forgalom >= LIKVID_FORGALOM_USD
            and quote.get("spread_pct", 0) > LIKVID_MAX_SPREAD_PCT):
        return False, (f"irreális spread ({quote['spread_pct']:.2f}%) egy "
                       f"${bar_forgalom/1e6:.0f}M/gyertya forgalmú papíron — "
                       f"egyetlen tőzsde vékony könyve, nem a valós piac")
    return True, ""


def spread_ok(quote, atr, max_spread_atr_pct=10.0, max_spread_pct=0.5,
              referencia_ar=None, bar_forgalom=None):
    """
    Elfogadható-e a spread a belépéshez?

    max_spread_atr_pct: a spread legfeljebb ennyi %-a lehet az ATR-nek.
      A stopod 2*ATR; ha a spread az ATR 10%-a, az a stop-távolság 5%-a —
      vagyis a trade -0.05R-ről indul, oda-vissza -0.1R. Ennél többet nem éri meg.
    max_spread_pct: abszolút vészfék az árhoz képest (illikvid papír kiszűrése).

    KÉTLÉPCSŐS: előbb azt nézzük, HIHETŐ-E a mérés, és csak hihető mérés
    vétózhat. Egy megbízhatatlan quote ugyanolyan, mintha nem lenne quote —
    nem tudjuk megmérni a spreadet, tehát nem is blokkolunk miatta.

    Visszaad: (rendben_van, indoklas)
    """
    if not quote.get("elerheto"):
        return True, ""          # nem tudjuk mérni -> nem blokkolunk

    megbizhato, mert = quote_megbizhato(quote, atr, referencia_ar, bar_forgalom)
    if not megbizhato:
        return True, ""          # rossz mérés -> szintén nem blokkolunk

    atr_pct, ar_pct = spread_metrikak(quote, atr)
    if ar_pct is not None and ar_pct > max_spread_pct:
        return False, f"túl széles spread ({ar_pct:.2f}% az árhoz képest)"
    if atr_pct is not None and atr_pct > max_spread_atr_pct:
        return False, f"túl széles spread (az ATR {atr_pct:.0f}%-a)"
    return True, ""


def limit_ar(quote, dontes, mod=MOD_MID, puffer_pct=0.02, symbol=None):
    """
    Limit ár a belépéshez.

    VÉTEL esetén: passzív = bid (olcsó, bizonytalan fill), mid = középár,
                  agresszív = ask + kis puffer (szinte biztos fill, de CAPPELT ár).
    ELADÁS (short) esetén tükrözve.

    Az agresszív mód lényege nem a spórolás, hanem hogy a market orderrel
    ellentétben KORLÁTOZZA a legrosszabb fill-árat (spread-kiugrás ellen).
    Visszaad: limit ár (float), vagy None ha nincs quote.
    """
    if not quote.get("elerheto") or dontes not in ("VÉTEL", "ELADÁS"):
        return None
    bid, ask, mid = quote["bid"], quote["ask"], quote["mid"]
    if dontes == "VÉTEL":
        if mod == MOD_PASSZIV:
            ar = bid
        elif mod == MOD_AGRESSZIV:
            ar = ask * (1 + puffer_pct / 100.0)
        else:
            ar = mid
    else:
        if mod == MOD_PASSZIV:
            ar = ask
        elif mod == MOD_AGRESSZIV:
            ar = bid * (1 - puffer_pct / 100.0)
        else:
            ar = mid
    # A limit árra UGYANAZ a tick-szabály vonatkozik, mint a stop/célra:
    # részvénynél 1 dollár felett csak egész cent (SEC sub-penny szabály).
    # symbol nélkül a BIZTONSÁGOS részvény-szabályt alkalmazzuk.
    from core.crypto import is_crypto
    from core.strategy import ar_tizedesek
    kripto = is_crypto(symbol) if symbol else False
    return round(float(ar), ar_tizedesek(ar, crypto=kripto))


def tartalek_limit_ar(referencia_ar, dontes, puffer_pct=0.3, symbol=None):
    """
    Limit ár quote NÉLKÜL — a friss árból, egy kis pufferrel.

    MIÉRT: ha a quote megbízhatatlan, a mid-jéből számolt limit is az lenne
    (egy hibás bid/ask közepe ugyanúgy hibás). Viszont market orderre váltani
    a legrosszabb válasz: pont akkor adnánk fel az ár-kontrollt, amikor a
    könyvről semmi hihetőt nem tudunk. Ezért a friss árhoz kötünk egy limitet:
    a kitöltés nem garantált, de a rossz fill ki van zárva.
    """
    if dontes not in ("VÉTEL", "ELADÁS") or not referencia_ar or referencia_ar <= 0:
        return None
    from core.crypto import is_crypto
    from core.strategy import ar_tizedesek
    ar = (referencia_ar * (1 + puffer_pct / 100.0) if dontes == "VÉTEL"
          else referencia_ar * (1 - puffer_pct / 100.0))
    kripto = is_crypto(symbol) if symbol else False
    return round(float(ar), ar_tizedesek(ar, crypto=kripto))


def belepesi_limit_ar(quote, dontes, mod=MOD_MID, puffer_pct=0.02,
                      symbol=None, atr=None, referencia_ar=None,
                      bar_forgalom=None):
    """
    A belépési limit ár ÉS annak forrása — egy helyen eldöntve.

    Visszaad: (limit_ar, forras) ahol a forrás 'quote', 'friss_ar' vagy None.
    A hívónak nem kell tudnia, megbízható-e a quote: ez a függvény dönt.
    """
    megbizhato, _mert = quote_megbizhato(quote, atr, referencia_ar, bar_forgalom)
    if megbizhato:
        ar = limit_ar(quote, dontes, mod, puffer_pct, symbol=symbol)
        if ar:
            return ar, "quote"
    ar = tartalek_limit_ar(referencia_ar, dontes, symbol=symbol)
    return (ar, "friss_ar") if ar else (None, None)


def megtakaritas(quote, dontes, mod=MOD_MID, symbol=None):
    """
    Mennyit spórolunk a market orderhez képest? (tájékoztató, darabonként USD)
    Market VÉTEL az ask-on tölt; a mid-limit a spread felét megspórolja.
    """
    if not quote.get("elerheto"):
        return 0.0
    ar = limit_ar(quote, dontes, mod, symbol=symbol)
    if ar is None:
        return 0.0
    return round((quote["ask"] - ar) if dontes == "VÉTEL" else (ar - quote["bid"]), 4)
