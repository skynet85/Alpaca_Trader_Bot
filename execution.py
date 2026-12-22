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
        from crypto import is_crypto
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
# MÁSODIK MÉRCE UGYANARRA (2026-08-17-i valós eset):
#   AMD  bid 512,89 / ask 515,00 -> spread $2,11 = az ár 0,41%-a, DE az ATR 57%-a.
#   A 0,5%-os ÁR-arányos küszöb alatt maradt, ezért "hihetőnek" minősült, és
#   megblokkolt egy belépést — miközben egy AMD-méretű papírnak a valóságban
#   centes spreadje van. Egy magas árú papírnál az ár-arányos mérce vak: a $2,11
#   "kevés" $513-hoz képest, de óriási a napon belüli mozgáshoz (ATR) képest.
#   Ezért likvid papírnál az ATR-arányos spread is jelezhet mérési hibát.
LIKVID_MAX_SPREAD_ATR_PCT = 40.0      # likvid papírnál efelett: egyetlen tőzsde vékony könyve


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
    #    KÉT MÉRCE, mert egyik sem fogja meg önmagában az összes esetet:
    #      a) az ÁRHOZ képest  — az olcsó/közepes árú papírokat fogja meg
    #      b) az ATR-hez képest — a MAGAS ÁRÚ papírokat fogja meg, ahol az
    #         ár-arányos spread kicsinek látszik (lásd AMD, 2026-08-17)
    if bar_forgalom and bar_forgalom >= LIKVID_FORGALOM_USD:
        ar_pct = quote.get("spread_pct", 0) or 0
        if ar_pct > LIKVID_MAX_SPREAD_PCT:
            return False, (f"irreális spread ({ar_pct:.2f}%) egy "
                           f"${bar_forgalom/1e6:.0f}M/gyertya forgalmú papíron — "
                           f"egyetlen tőzsde vékony könyve, nem a valós piac")
        atr_arany, _ = spread_metrikak(quote, atr)
        if atr_arany is not None and atr_arany > LIKVID_MAX_SPREAD_ATR_PCT:
            return False, (f"irreális spread (az ATR {atr_arany:.0f}%-a) egy "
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


# ══════════════════════════════════════════════════════════════════════════
# JEL-ELAVULÁS (drift) KAPU
# ══════════════════════════════════════════════════════════════════════════
# A MÉRT PROBLÉMA (2026-09-01-i elemzés, 51 élő belépés):
#   A döntés a GYERTYAZÁRÓ árból születik, és a gyertya lezárultáig (~15 perc)
#   minden ciklusban újraértékelődik — a naplóban 9 966 gyertyánál fordult elő
#   többszöri értékelés, és az `ar` egyszer sem mozdult közben (0/9 966).
#   Közben az élő ár mozog: két gyertya között MEDIÁN 35%-nyi ATR, a 90.
#   percentilisen 109%-nyi ATR.
#
#   A stop és a pozícióméret viszont a JEL-ÁRHOZ van rögzítve. Ha a fill máshol
#   történik, a TÉNYLEGES stop-távolság elcsúszik, és vele a valós kockázat is:
#     51 belépésből 18-nál >25% eltérés, szórás 39%.
#     NVDA 2026-08-03: jel 202,26 -> fill 205,24, stop maradt 199,97
#                      -> tervezett 2,29 helyett 5,27 távolság = 2,3x kockázat.
#     SOXS 2026-08-07: jel 44,83 -> fill 42,92, stop 42,86
#                      -> 0,058 távolság = a bróker gyakorlatilag azonnal kistoppol.
#
# KÉT KÜLÖN HIBA, KÉT KÜLÖN VÉDELEM:
#   1) A jel ELAVULT (a világ továbbment) -> ez a kapu: ne lépjünk be.
#   2) A fill máshol történt, mint a jel -> a stop újrahorgonyzása a fill-árhoz
#      (lásd `ujrahorgonyzott_stop`), ami a kockázatot pontosan visszaállítja.
#
# MIÉRT ATR-ARÁNYOS a küszöb: a stop 2xATR-re van. Ha az ár fél ATR-t mozdult,
# a stop-távolság már ~25%-kal elcsúszott — ez a fájdalomküszöb.
MAX_JEL_DRIFT_ATR_PCT = 50.0          # % — efelett a jel elavultnak számít


def jel_drift(quote, jel_ar, atr):
    """Mennyit mozdult az élő ár a jel-árhoz képest, az ATR százalékában?

    Visszaad: (drift_pct, elojeles_kulonbseg) vagy (None, None), ha nem mérhető.
    """
    if not quote.get("elerheto"):
        return None, None
    try:
        atr = float(atr)
        jel_ar = float(jel_ar)
        mid = float(quote["mid"])
    except (TypeError, ValueError, KeyError):
        return None, None
    if not (atr > 0) or pd.isna(atr) or not (jel_ar > 0):
        return None, None
    kul = mid - jel_ar
    return abs(kul) / atr * 100.0, kul


def drift_ok(quote, jel_ar, atr, max_drift_atr_pct=MAX_JEL_DRIFT_ATR_PCT,
             referencia_ar=None, bar_forgalom=None):
    """Elég friss-e még a jel a belépéshez?

    A `spread_ok`-kal AZONOS ELVET követ: csak HIHETŐ quote vétózhat. Ha nem
    tudjuk megmérni (nincs quote, vagy megbízhatatlan), akkor nem blokkolunk —
    egy rossz mérés miatt kihagyni egy jó belépést ugyanúgy hiba.

    Visszaad: (rendben_van, indoklas)
    """
    if not quote.get("elerheto"):
        return True, ""
    megbizhato, _ = quote_megbizhato(quote, atr, referencia_ar, bar_forgalom)
    if not megbizhato:
        return True, ""
    drift, kul = jel_drift(quote, jel_ar, atr)
    if drift is None:
        return True, ""
    if drift > max_drift_atr_pct:
        irany = "felfelé" if kul > 0 else "lefelé"
        return False, (f"elavult jel: az ár {irany} {drift:.0f}%-nyi ATR-t mozdult "
                       f"a jel óta ({jel_ar:.4f} -> {quote['mid']:.4f})")
    return True, ""


def ujrahorgonyzott_stop(fill_ar, oldal, atr, sl_atr=2.0):
    """A stop a TÉNYLEGES fill-árhoz igazítva.

    MIÉRT ÁLLÍTJA VISSZA A KOCKÁZATOT PONTOSAN:
      a darabszám = kockázat / (sl_atr * ATR)  — a jel-árból számolva,
      az új stop-távolság = sl_atr * ATR       — a fill-ártól mérve.
      A kettő szorzata = kockázat, függetlenül attól, hol történt a fill.
    Az ATR ugyanaz marad (a belépés ATR-je), csak a horgony változik.

    Visszaad: az új stop ára (float), vagy None ha nem számolható.
    """
    try:
        fill_ar = float(fill_ar)
        atr = float(atr)
    except (TypeError, ValueError):
        return None
    if not (fill_ar > 0) or not (atr > 0) or pd.isna(atr):
        return None
    tav = sl_atr * atr
    return (fill_ar - tav) if oldal == "long" else (fill_ar + tav)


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
    from crypto import is_crypto
    from strategy import ar_tizedesek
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
    from crypto import is_crypto
    from strategy import ar_tizedesek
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


# ======================================================================
#  NEM TELJESÜLT BELÉPŐ MEGBÍZÁSOK — időkorlát és napvégi takarítás
# ======================================================================
# A MEGTALÁLT HIBA (2026-10-21, MSTR): a belépő LIMIT bracket (GTC) nem teljesült
# azonnal, mert az ár elszaladt. Senki nem törölte: a bot elfelejtette (a pozíció-
# állapotot 180 mp után takarította), a napvégi zárás csak POZÍCIÓT zár, függő
# megbízást nem. Másnap a nyitáskor, a bot leállása alatt teljesült — egy olyan
# pozíció jött létre, amiről a bot nem tudott (nem számolta a 3-as limitbe, nem
# kezelte volna a napvégi zárásnál). Az eredmény szerencsésen +$187 lett.
#
# A GTC-t NEM vehetjük el: a bracket minden lába ugyanazt az érvényességet kapja,
# és DAY-jel a stop éjjel lejárna (2026-08-26, TSLA). Ezért a függő SZÜLŐ-
# megbízást kell célzottan törölni:
#   1. időkorlát: ami BOT_BELEPO_MAX_VAR_MP alatt semmit nem teljesült, törlődik
#      (a jó limit ár 1-3 mp alatt tölt; 90 mp után a jel már elavult);
#   2. napvégi takarítás: a zárási ablakban MINDEN függő bot-belépő törlődik;
#   3. a kiosztás a függő belépőt FOGLALT helynek számolja (limit, duplikáció).
#
# CSAK A BOT SAJÁT megbízásaihoz nyúlunk: a beküldéskor client_order_id-t adunk
# BOT_ORDER_ELOTAG előtaggal. A kézzel (Alpaca felületen) beadott megbízás érintetlen.

BOT_ORDER_ELOTAG = "kbot-"
BOT_BELEPO_MAX_VAR_MP = 90

# A szülő-megbízás "még él" állapotai (a REST status mezője szerint)
FUGGO_BELEPO_STATUSZOK = {"new", "accepted", "pending_new", "partially_filled",
                          "accepted_for_bidding", "pending_replace"}


def bot_order_id():
    """Egyedi client_order_id a bot saját belépőihez (Alpaca: max. 128 karakter)."""
    import uuid
    return f"{BOT_ORDER_ELOTAG}{uuid.uuid4().hex[:24]}"


def _statusz(o):
    return str(getattr(o, "status", "")).lower().split(".")[-1]


def _utc(ts):
    if ts is None:
        return None
    try:
        t = pd.Timestamp(ts)
        return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")
    except (ValueError, TypeError):
        return None


def fuggo_belepok(megbizasok, most=None, csak_bot=True):
    """A még élő (nem teljesen teljesült) BRACKET-BELÉPŐK listája.

    megbizasok: a get_orders(status=OPEN, nested=True) eredménye. A belépő a
    felső szintű megbízás, amelynek LÁBAI vannak (stop + cél) — a sima stop-,
    trailing- és kézi egyszerű megbízás nem belépő, azt sosem érintjük.
    csak_bot: csak a bot által beküldött (client_order_id előtagos) megbízások.

    Visszaad: [{"id", "symbol", "statusz", "kor_mp", "teljesult", "mennyiseg", "bot"}]
    """
    most = _utc(most) if most is not None else pd.Timestamp.now(tz="UTC")
    eredmeny = []
    for o in megbizasok or []:
        if not (getattr(o, "legs", None) or []):
            continue
        statusz = _statusz(o)
        if statusz not in FUGGO_BELEPO_STATUSZOK:
            continue
        cid = str(getattr(o, "client_order_id", "") or "")
        bot = cid.startswith(BOT_ORDER_ELOTAG)
        if csak_bot and not bot:
            continue
        bekuldve = _utc(getattr(o, "submitted_at", None) or getattr(o, "created_at", None))
        try:
            teljesult = float(getattr(o, "filled_qty", 0) or 0)
        except (TypeError, ValueError):
            teljesult = 0.0
        try:
            mennyiseg = float(getattr(o, "qty", 0) or 0)
        except (TypeError, ValueError):
            mennyiseg = 0.0
        eredmeny.append({
            "id": str(getattr(o, "id", "") or ""),
            "symbol": getattr(o, "symbol", "?") or "?",
            "statusz": statusz,
            "kor_mp": (most - bekuldve).total_seconds() if bekuldve is not None else None,
            "teljesult": teljesult,
            "mennyiseg": mennyiseg,
            "bot": bot,
        })
    return eredmeny


def torlendo_belepok(fuggok, max_kor_mp):
    """Melyik függő belépőt kell törölni?

    max_kor_mp > 0 (IDŐKORLÁT): csak az, ami max_kor_mp-nél régebben ment be és
        SEMMIT nem teljesült. A részben teljesült belépőt nem bántjuk: a pozíció
        már létezik, a maradékát a napvégi takarítás vagy a zárás törli.
    max_kor_mp <= 0 (NAPVÉGI TAKARÍTÁS): minden függő bot-belépő, korától és
        teljesülésétől függetlenül — éjszakára egy sem maradhat.
    Ismeretlen kor (nincs időbélyeg) az időkorlátnál nem törlődik — napvégén igen.
    """
    if max_kor_mp is None or max_kor_mp <= 0:
        return list(fuggok or [])
    return [f for f in (fuggok or [])
            if f.get("kor_mp") is not None and f["kor_mp"] >= max_kor_mp
            and (f.get("teljesult") or 0) <= 0]


def nyitott_megbizasok(trading_client):
    """Az élő (nyitott) megbízások a lábakkal együtt."""
    from alpaca.trading.requests import GetOrdersRequest
    from alpaca.trading.enums import QueryOrderStatus
    return trading_client.get_orders(GetOrdersRequest(
        status=QueryOrderStatus.OPEN, nested=True, limit=500))


def fuggo_belepo_symbolok(trading_client):
    """A függő bot-belépővel foglalt termékek (a kiosztás foglaltnak számolja)."""
    return {f["symbol"] for f in fuggo_belepok(nyitott_megbizasok(trading_client))}


# Throttle: a Streamlit-app minden újrafuttatáskor (adagos elemzésnél másodpercenként)
# végigfut a gyors cikluson — REST-hívást nem akarunk minden körben. Kulcsonként külön
# óra, hogy az időkorlát és a napvégi takarítás ne fojtsa el egymást.
_UTOLSO_TAKARITAS = {}


def elavult_belepok_torlese(trading_client, max_kor_mp, ok="időkorlát", forras="app",
                            most=None, megbizasok=None, min_kozott_mp=0, kulcs=None):
    """Lekéri a függő bot-belépőket, és törli, amit a torlendo_belepok kijelöl.

    A szülő törlése a bracket lábait (stop, cél) is törli. Ha a törlés közben a
    megbízás teljesült (verseny), a bróker hibát ad — ezt naplózzuk, de nem baj:
    ilyenkor pozíció lett, a szokásos pozíciókezelés átveszi.
    min_kozott_mp: ennyi mp-en belül (kulcsonként) nem fut újra — ilyenkor [] jön vissza.
    Visszaad: a törölt belépők listája (dict-ek, lásd fuggo_belepok).
    """
    import time as _time
    from trade_logger import log_decision, log_error
    if min_kozott_mp and min_kozott_mp > 0:
        k = kulcs or ok
        mono = _time.monotonic()
        if mono - _UTOLSO_TAKARITAS.get(k, -1e18) < min_kozott_mp:
            return []
        _UTOLSO_TAKARITAS[k] = mono
    if megbizasok is None:
        megbizasok = nyitott_megbizasok(trading_client)
    torolt = []
    for f in torlendo_belepok(fuggo_belepok(megbizasok, most=most), max_kor_mp):
        try:
            trading_client.cancel_order_by_id(f["id"])
        except Exception as e:
            log_error(f["symbol"], f"belépő törlése sikertelen ({ok}): {e}")
            continue
        kor = f"{f['kor_mp']:.0f} mp" if f.get("kor_mp") is not None else "ismeretlen kor"
        log_decision("A", f["symbol"], 0, "BELÉPŐ-TÖRLÉS", 0, None, None,
                     vegrehajtva=True,
                     megjegyzes=(f"nem teljesült belépő megbízás törölve ({ok}) — "
                                 f"{kor}, státusz {f['statusz']}, teljesült "
                                 f"{f['teljesult']:g}/{f['mennyiseg']:g} — {forras}"))
        torolt.append(f)
    return torolt
