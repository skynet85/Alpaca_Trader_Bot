# app.py
import streamlit as st
import pandas as pd
import re
import time
from datetime import datetime, timedelta
import plotly.graph_objects as go
from streamlit_autorefresh import st_autorefresh # Autorefresh az időzített frissítéshez

from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.historical.news import NewsClient
from alpaca.data.requests import StockBarsRequest, NewsRequest
from alpaca.data.timeframe import TimeFrame, TimeFrameUnit
from alpaca.trading.client import TradingClient
from alpaca.trading.requests import (MarketOrderRequest, LimitOrderRequest,
                                     TakeProfitRequest, StopLossRequest,
                                     GetOrdersRequest, ReplaceOrderRequest,
                                     TrailingStopOrderRequest, StopOrderRequest)
from alpaca.trading.enums import OrderSide, TimeInForce, OrderClass, QueryOrderStatus

from config import (ALPACA_API_KEY, ALPACA_SECRET_KEY, MAX_POSITION_PCT,
                    STOP_LOSS_PCT, TAKE_PROFIT_PCT)
from connection import ask_agent
from assets import TRADABLE_ASSETS, KORRELACIOS_CSOPORTOK
import crypto as cr
import execution as ex
from strategy import (add_indicators, session_ok, zaras_miatt_tiltott, uj_trailing_stop,
                      toke_szukseglet, napi_limitek, korrelacios_konfliktus,
                      profit_vedelem_stop, ervenyes_trailing_stop, tarthato_overnight,
                      tickre_kerekit, MAX_SCORE, NY_TZ, MAX_HOZAM_KORRELACIO)
import pipeline as pl
from data_sources import (macro_rezsim, earnings_blackout_dontes,
                          szentiment_szoveg)
import position_state as pstate
import heartbeat
import orders as ordr
import jeloltek as jlt
import eles_zar as elz
from trade_logger import log_decision, log_llm, log_equity, log_error
import notifications as notif
import broker_info as binfo
import trade_stream as tstream
import rekonciliacio as rekon

# 1. Platform alapbeállítások
st.set_page_config(page_title="AI Hedge Fund Platform", layout="wide")
st.title("Kvantitatív & Fundamentális AI Kereskedési Platform")

trading_client = TradingClient(api_key=ALPACA_API_KEY, secret_key=ALPACA_SECRET_KEY, paper=True)

# --- NEM-LLM INDIKÁTOR SZÁMOLÓ ÉS ADATKÉRŐ FÜGGVÉNYEK ---
def calculate_indicators(df):
    """Az összes indikátort a KÖZÖS strategy.add_indicators számolja
    (SMA20/50/200, RSI, MACD, ATR, ADX, volumen-átlag, ATR percentilis) —
    így az élő app és a backtest garantáltan azonos értékekkel dolgozik."""
    return add_indicators(df)

@st.cache_data(ttl=60) # A gyorsítótár 60 másodperc után elévül az új adatok letöltéséhez
def get_market_data(symbol, days=90, timeframe_nev="1 óra"):
    # days: az SMA200-hoz és ATR percentilishez kell a hosszabb előzmény
    tf_nev = "hour" if timeframe_nev == "1 óra" else "15min"
    # KRIPTÓ (BTC/USD) -> crypto kliens; részvény -> stock kliens
    if cr.is_crypto(symbol):
        df = cr.fetch_crypto_bars(symbol, days, tf_nev,
                                  api_key=ALPACA_API_KEY, secret_key=ALPACA_SECRET_KEY)
        if df is None or df.empty:
            return df
        return calculate_indicators(df)
    tf = TimeFrame.Hour if timeframe_nev == "1 óra" else TimeFrame(15, TimeFrameUnit.Minute)
    data_client = StockHistoricalDataClient(api_key=ALPACA_API_KEY, secret_key=ALPACA_SECRET_KEY)
    start_date = (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d')
    request_params = StockBarsRequest(symbol_or_symbols=symbol, timeframe=tf, start=start_date)
    bars = data_client.get_stock_bars(request_params)
    df = bars.df.copy()
    df.reset_index(inplace=True)
    df = calculate_indicators(df)
    return df

@st.cache_data(ttl=1800)
def get_macro_rezsim():
    return macro_rezsim()

@st.cache_data(ttl=21600)
def get_earnings_dontes(symbol, ts, ora_elotte=24):
    """FAIL-CLOSED earnings-döntés: (tiltva, indok).

    A sima dátumlista üres listát ad "nincs esemény" ÉS "nem jött le az adat"
    esetén is — a kettőt nem lehetett megkülönböztetni, ezért adathiba esetén a
    blackout NÉMÁN kikapcsolt. Ez a változat tilt, ha nem tudja az igazságot.
    """
    return earnings_blackout_dontes(symbol, ts, ora_elotte=ora_elotte)

@st.cache_data(ttl=1800)
def get_szentiment(symbol):
    return szentiment_szoveg(symbol)

@st.cache_data(ttl=60)
def get_news_data(symbol, limit=5):
    news_client = NewsClient(api_key=ALPACA_API_KEY, secret_key=ALPACA_SECRET_KEY)
    request_params = NewsRequest(symbols=symbol, limit=limit)
    news_response = news_client.get_news(request_params)
    news_text = ""
    try:
        news_df = news_response.df
        if not news_df.empty:
            for headline in news_df['headline']:
                news_text += f"- {headline}\n"
    except Exception:
        pass
    return news_text if news_text else "Nincsenek friss hírek."

def get_account_status():
    account = trading_client.get_account()
    # last_equity = előző kereskedési nap záró egyenlege → ebből számolható a MAI PnL
    # MEGJEGYZÉS: a PDT-szabályt a FINRA 2026. június 4-én visszavonta; az Alpaca a
    # daytrade_count mezőt el is távolította az API-ból, ezért azt már nem olvassuk.
    return (float(account.portfolio_value), float(account.buying_power),
            float(account.last_equity))

@st.cache_data(ttl=30)
def get_piac_allapot():
    """A piac VALÓS állapota az Alpaca órájáról — ünnepnapokat és fél napos
    zárásokat is kezel, szemben a gyertya-időbélyeggel."""
    try:
        clock = trading_client.get_clock()
        return {"nyitva": bool(clock.is_open),
                "most": pd.Timestamp(clock.timestamp),
                "kovetkezo_nyitas": pd.Timestamp(clock.next_open),
                "kovetkezo_zaras": pd.Timestamp(clock.next_close),
                "elerheto": True}
    except Exception:
        return {"nyitva": False, "most": None, "kovetkezo_nyitas": None,
                "kovetkezo_zaras": None, "elerheto": False}

def get_nyitott_poziciok():
    """Nyitott pozíciók {symbol: pozíció} formában. SZÁNDÉKOSAN nincs cache-elve:
    a duplikált belépés elkerüléséhez mindig friss adat kell."""
    return ordr.poziciok_lekerese(trading_client)      # hibánál üres + .hiba = True

def submit_bracket_order(symbol, decision, qty, stop_price, tp_price, limit_price=None):
    """
    Belépés + automatikus stop-loss/take-profit (bracket).

    limit_price megadásakor LIMIT belépés (spórol a spreaden vagy cappeli a
    legrosszabb fill-árat), egyébként MARKET (mindig tölt, de fizeti a spreadet).

    GTC ÉS NEM DAY (2026-08-26-i eset): a TSLA short nyitva maradt éjszakára, mert
    az app a napvégi zárás ELŐTT állt le — és a DAY érvényű stop láb a tőzsdezárással
    LEJÁRT, a pozíció védtelenül állt reggelig. GTC-vel a bróker-oldali stop túléli
    az éjszakát: a normál napvégi zárás így is cancelli (ott nincs változás), de ha
    bármi miatt nyitva marad a pozíció, a stop MARAD az utolsó védvonal.
    """
    side = OrderSide.BUY if decision == "VÉTEL" else OrderSide.SELL
    # client_order_id: a bot SAJÁT belépője — csak ezt törli a függő-belépő takarítás
    # (execution.elavult_belepok_torlese), a kézzel beadott megbízáshoz nem nyúl.
    kozos = dict(symbol=symbol, qty=qty, side=side, time_in_force=TimeInForce.GTC,
                 order_class=OrderClass.BRACKET,
                 take_profit=TakeProfitRequest(limit_price=tp_price),
                 stop_loss=StopLossRequest(stop_price=stop_price),
                 client_order_id=ex.bot_order_id())
    if limit_price:
        req = LimitOrderRequest(limit_price=float(limit_price), **kozos)
    else:
        req = MarketOrderRequest(**kozos)
    trading_client.submit_order(req)
    return True

def csak_lezart_gyertyak(df, timeframe_nev):
    """
    Eldobja a még FORMÁLÓDÓ utolsó gyertyát.

    MIÉRT: az Alpaca visszaadja az éppen épülő gyertyát is. Annak a volumene
    részleges (az óra elején a 20-gyertyás átlag töredéke), az indikátorai pedig
    percről percre változnak — a MACD-kereszteződés "villoghat". A backtest
    kizárólag LEZÁRT gyertyákkal dolgozik, ezért a jelet is lezárt gyertyáról
    kell venni, különben az élő futás eltér a mért eredménytől.

    Visszaad: (df_lezart, eldobtunk_e_egyet)
    """
    if df is None or len(df) < 3:
        return df, False
    hossz = pd.Timedelta(hours=1) if timeframe_nev == "1 óra" else pd.Timedelta(minutes=15)
    utolso = pd.Timestamp(df.iloc[-1]["timestamp"])
    if utolso.tzinfo is None:
        utolso = utolso.tz_localize("UTC")
    if utolso + hossz > pd.Timestamp.now(tz="UTC"):
        return df.iloc[:-1].copy(), True
    return df, False


def zar_poziciot(symbol, ok="kézi"):
    """
    Egyetlen pozíció azonnali zárása (piaci áron) + állapot takarítása.

    FONTOS: a bracket stop/cél megbízások LEFOGLALJÁK a teljes mennyiséget
    ("held_for_orders"), ezért a zárás előtt törölni kell őket — különben az
    Alpaca "insufficient qty available" hibát ad. A törlés aszinkron, ezért
    néhányszor újrapróbálkozunk.

    ZÁRT PIACON NEM PRÓBÁLKOZUNK (2026-08-27): a szerdáról ottmaradt TSLA shortot a
    rendszer hajnali 05:23-tól tíz órán át próbálta piaci megbízással zárni — zárt
    tőzsdén, ahol az nem teljesülhet. Minden kör törölte az előzőt és újat küldött,
    ami 60 azonos hibabejegyzést és fölösleges megbízás-forgalmat okozott.
    Ilyenkor a helyes viselkedés: NE küldjünk piaci megbízást, hanem hagyjuk a
    (GTC) stopot védeni, és várjuk meg a nyitást. Kriptó kivétel — az 24/7 megy.
    """
    if not cr.is_crypto(symbol):
        _piac = get_piac_allapot()
        if _piac.get("elerheto") and not _piac.get("nyitva"):
            raise RuntimeError(
                "a piac ZÁRVA — piaci megbízással most nem zárható. A bróker-oldali "
                "(GTC) stop véd; a zárás a nyitás után lehetséges.")

    # ══ ZÁRÁS FOLYAMATBAN — a védelmi őr innentől nem nyúl ehhez a szimbólumhoz ══
    # A jelölésnek a stop-törlés ELŐTT kell megtörténnie: a 2026-09-04-i esetben a
    # törlés és a tényleges zárás között 19 másodperc telt el, és ebben a résben az
    # őr visszatette mind a három stopot. (Lásd position_state.zaras_indul.)
    pstate.zaras_indul(symbol)
    sikerult = False          # a `finally` is olvassa — a try ELŐTT kell definiálni
    try:
        # 1. A mennyiséget lefoglaló nyitott (bracket-gyerek) megbízások törlése
        torolt = 0
        try:
            for o in trading_client.get_orders(
                    GetOrdersRequest(status=QueryOrderStatus.OPEN, symbols=[symbol])):
                try:
                    trading_client.cancel_order_by_id(o.id)
                    torolt += 1
                except Exception:
                    pass  # lehet, hogy közben már teljesült vagy törlődött
        except Exception:
            pass  # ha a lekérdezés nem megy, a zárást akkor is megpróbáljuk

        # 2. Zárás — a törlés aszinkron, ezért várunk és újrapróbálunk
        utolso_hiba = None
        for probalkozas in range(5):
            if torolt or probalkozas:
                time.sleep(0.7)
            try:
                trading_client.close_position(symbol)
                sikerult = True
                break
            except Exception as e:
                utolso_hiba = e
        else:
            raise RuntimeError(f"a pozíció {torolt} megbízás törlése után sem zárható: {utolso_hiba}")
    finally:
        # SIKERES zárásnál NEM oldjuk fel azonnal!
        #
        # MIÉRT (2026-09-28, MSFT): a `close_position` akkor tér vissza, amikor a
        # bróker BEFOGADTA a megbízást — a tényleges teljesülés 1-3 másodperccel
        # később zárul le. Ebben a résben a pozíció még létezik a brókernél, de
        # stopja már nincs (töröltük) -> a védelmi őrök "védtelen pozíciót" látnak,
        # és hamisan riasztanak. Pontosan ez történt 18:42:33-kor.
        #
        # A jelölést ezért hagyjuk MAGÁTÓL lejárni (position_state.ZARAS_JELOLES_MP).
        # Ez biztonságos: a lejárat a fail-safe, utána a védelem magától visszaáll.
        if not sikerult:
            pstate.zaras_vege(symbol)

    pstate.torol(symbol)
    log_decision("A", symbol, 0, "ZÁRÁS", 0, None, None, vegrehajtva=True,
                 megjegyzes=f"pozíció zárva ({ok}); {torolt} megbízás törölve")
    notif.zaras(symbol, ok)
    return True


def _helyi_ora_zarasig(most=None):
    """TARTALÉK: hány perc a tőzsdezárásig a HELYI óra szerint (16:00 New York)?

    Csak akkor használjuk, ha a bróker naptára nem elérhető. Nem ismeri az
    ünnepnapokat és a fél napos zárásokat — ez tudatos: a célja nem a pontosság,
    hanem hogy a napvégi zárás SOHA ne maradjon el NÉMÁN.

    Visszaad: hátralévő perc, vagy None (hétvége / kereskedési időn kívül).
    """
    most = pd.Timestamp.now(tz=NY_TZ) if most is None else pd.Timestamp(most).tz_convert(NY_TZ)
    if most.weekday() >= 5:                       # szombat/vasárnap
        return None
    nyitas = most.normalize() + pd.Timedelta(hours=9, minutes=30)
    zaras = most.normalize() + pd.Timedelta(hours=16)
    if not (nyitas <= most <= zaras):
        return None
    return (zaras - most).total_seconds() / 60.0


def napvegi_zaras_esedekes(piac, perc_zaras_elott, most=None):
    """
    Esedékes-e a napvégi zárás? A daytrade bot NEM tarthat pozíciót éjszakára:
    a nyitási gap átugorhatja a stopot, mert az csak nyitás után aktiválódik újra.

    A MEGTALÁLT HIBA (2026-09-16): a függvény FAIL-OPEN volt —
        if not elerheto or not nyitva or kovetkezo_zaras is None:
            return False, None
    Ha a bróker órája bármiért nem volt lekérdezhető (hálózati hiba, API-kiesés —
    aznap 18:38-kor 30 termékre dobott DNS-hibát a gép), a rendszer úgy viselkedett,
    mintha nem lenne zárási teendő: se zárás, se figyelmeztetés. A `None` hátralévő
    perc miatt még a "zárás X perc múlva" kiírás sem jelent meg. TELJESEN NÉMA.

    Márpedig a napvégi zárás a nap legfontosabb védelmi lépése. A VIX- és
    earnings-őröknél ezt már fail-closedra vettük (data_sources), itt kimaradt.

    MOST: ha a naptár nincs meg, a HELYI óra alapján becsülünk, és a hívónak
    megmondjuk, hogy tartalékból dolgozunk — hogy hangosan jelezhesse.
    Egy fölösleges zárási kísérlet olcsó (zárt piacon a `zar_poziciot` úgyis
    elutasítja); egy elmaradt zárás egy éjszakán át tartott, gap-nek kitett
    pozíciót jelent.

    Visszaad: (esedékes_e, hátralévő_perc, forras)
      forras: 'naptar'     — a bróker órájából (megbízható)
              'helyi_ora'  — tartalék becslés, a hívó RIASSZON
              'nincs'      — a helyi óra szerint sincs kereskedési idő (hétvége stb.)
              'zarva'      — a naptár szerint a piac zárva (nincs teendő)
    """
    if piac.get("elerheto") and piac.get("kovetkezo_zaras") is not None:
        if not piac.get("nyitva"):
            return False, None, "zarva"
        zaras = pd.Timestamp(piac["kovetkezo_zaras"])
        mo = pd.Timestamp(piac["most"]) if piac.get("most") is not None else pd.Timestamp.now(tz="UTC")
        if zaras.tzinfo is None:
            zaras = zaras.tz_localize("UTC")
        if mo.tzinfo is None:
            mo = mo.tz_localize("UTC")
        hatra = (zaras - mo).total_seconds() / 60.0
        return (0 <= hatra <= perc_zaras_elott), hatra, "naptar"

    # ══ A NAPTÁR NEM ELÉRHETŐ — tartalék a helyi órából ══
    hatra = _helyi_ora_zarasig(most)
    if hatra is None:
        return False, None, "nincs"
    return (0 <= hatra <= perc_zaras_elott), hatra, "helyi_ora"


def ido_alapu_kilepes_esedekes(allapot, max_perc):
    """A pozíció túl régóta áll-e nyitva? (a backtest --max-bars megfelelője)"""
    if not max_perc or not allapot or not allapot.get("belepes_ido"):
        return False, None
    try:
        belepes = pd.Timestamp(allapot["belepes_ido"])
    except (ValueError, TypeError):
        return False, None
    eltelt = (pd.Timestamp.now() - belepes).total_seconds() / 60.0
    return eltelt >= max_perc, eltelt


LEZART_STATUSZOK = {"filled", "canceled", "expired", "rejected", "replaced", "done_for_day"}


def _osszes_elo_megbizas(symbol):
    """
    A szimbólum ÖSSZES élő megbízása, a bracket-gyerekeket is beleértve.

    MIÉRT ÍGY: a bracket stop-lába gyakran "held" státuszban áll (a szülőre vár),
    amit az OPEN szűrő nem feltétlenül ad vissza. Ezért több úton is próbálkozunk,
    és a lezárt státuszúakat szűrjük ki magunk.
    """
    probak = []
    try:
        probak.append(GetOrdersRequest(status=QueryOrderStatus.OPEN, symbols=[symbol], nested=True))
        probak.append(GetOrdersRequest(status=QueryOrderStatus.ALL, symbols=[symbol],
                                       nested=True, limit=50))
    except Exception:
        probak.append(GetOrdersRequest(status=QueryOrderStatus.OPEN, symbols=[symbol]))
    return ordr.elo_megbizasok(trading_client, probak)


# A stop-pótlás sikertelensége NEM egyenlő azzal, hogy védtelen a pozíció.
# Ezzel az előtaggal jelöljük azokat az eseteket, amikor a bróker EGYÉRTELMŰEN
# közölte, hogy nincs mit védeni (a pozíció zárul vagy már lezárult). Ilyenkor a
# hívónak NEM szabad "VÉDTELEN POZÍCIÓ" riasztást írnia.
#
# MIÉRT FONTOS (2026-08-31): a nap végi zárásnál mindhárom pozícióra (AMZN, INTC,
# SPY) kritikus "VÉDTELEN POZÍCIÓ" hibabejegyzés került a naplóba — miközben maga
# az üzenet azt mondta, hogy "nincs teendő, nem védtelen pozíció". A hamis riasztás
# önmagában kockázat: hozzászoksz, és egy VALÓDI riasztást is átnézel felette.
NEM_VEDTELEN_ELOTAG = "[NEM-VÉDTELEN]"


def nem_vedtelen_ok(uzenet):
    """True, ha a stop-pótlás azért hiúsult meg, mert nincs mit védeni."""
    return NEM_VEDTELEN_ELOTAG in str(uzenet)


def stop_potlas(symbol, poz, stop_ar):
    """
    HIÁNYZÓ STOP PÓTLÁSA — a rendszer legfontosabb szabályának érvényesítése:
    nyitott pozíció nem maradhat stop nélkül.

    MIÉRT KELL: 2026-07-22-én a QQQ pozíción nem volt megtalálható stop láb.
    A felület a mentett állapotból mutatott stopot, ami így hamis biztonságot
    adott — a pozíció valójában védtelen volt egy nyitott piacon.

    A stop a pozícióval ELLENTÉTES oldalra megy (long -> SELL stop).
    Visszaad: (sikerult, uzenet)
    """
    # ══ FRISS ELLENŐRZÉS: TÉNYLEG NYITVA VAN-E MÉG A POZÍCIÓ? ══
    # VALÓS HIBA (2026-08-18): a PLTR shortot 21:39:05-kor lezártuk, majd 5 másodperccel
    # később ez a függvény stopot tett rá — mert a `nyitott` lista még a zárás ELŐTTI
    # állapotot tükrözte. Egy pozíció nélküli stop megbízás nem véd, hanem NYIT: ha az ár
    # eléri a szintet, védtelen (stop és cél nélküli) pozíció keletkezik belőle.
    # Aznap a DAY érvényesség miatt zárásig lejárt, de napközben valós kitettség lett volna.
    #
    # ELV: kétség esetén INKÁBB NE küldjünk megbízást. A hiányzó stopot a következő
    # ciklus úgyis újra észleli és pótolja (önjavító), egy téves megbízás viszont pénzbe kerül.
    try:
        friss = trading_client.get_open_position(
            symbol.replace("/", "") if cr.is_crypto(symbol) else symbol)
        friss_qty = float(getattr(friss, "qty", 0) or 0)
    except Exception as e:
        # KÉT KÜLÖNBÖZŐ HELYZET, amit korábban egy üzenetbe mostunk össze:
        #   a) a bróker EGYÉRTELMŰEN azt mondja, nincs ilyen pozíció (404 /
        #      "position does not exist") -> nincs mit védeni, ez NEM védtelenség;
        #   b) hálózati/API hiba -> NEM TUDJUK az állapotot, ez valódi bizonytalanság.
        # Az összemosás miatt a (a) eset is "VÉDTELEN POZÍCIÓ" riasztást írt a naplóba
        # (2026-08-31, SPY) — hamis riasztás, ami tompítja a valódi riasztás élét.
        szoveg = str(e)
        if "does not exist" in szoveg or "40410000" in szoveg or "404" in szoveg:
            return False, (f"{NEM_VEDTELEN_ELOTAG} a pozíció már nincs nyitva "
                           f"(a bróker szerint nem létezik) — nincs teendő")
        return False, (f"a pozíció állapota NEM ELLENŐRIZHETŐ ({szoveg[:60]}) — "
                       f"nem küldünk stopot, a következő ciklus újrapróbálja")
    if friss_qty == 0:
        return False, f"{NEM_VEDTELEN_ELOTAG} a pozíció időközben lezárult — nincs teendő"

    # ══ ZÁRÁS FOLYAMATBAN? ══
    # VALÓS ESET (2026-08-20, DRAM): a záró market megbízás már beküldve, a 300 db
    # mind LE VAN FOGLALVA hozzá. A pozíció formailag még létezik, de egyetlen darab
    # sem szabad — a bróker jogosan utasította el a stopot:
    #   "insufficient qty available (requested: 300, available: 0, held_for_orders: 300)"
    # Kár nem lett belőle, de HAMIS "VÉDTELEN POZÍCIÓ" riasztást írt a naplóba.
    # A hamis riasztás önmagában kockázat: hozzászoksz, és egy VALÓDI riasztást is
    # figyelmen kívül hagysz. Ha nincs szabad darab, itt nincs teendő — a pozíció
    # épp záródik, nem védtelen.
    szabad = getattr(friss, "qty_available", None)
    if szabad is not None:
        try:
            if float(szabad) == 0:
                return False, (f"{NEM_VEDTELEN_ELOTAG} zárás van folyamatban "
                               f"(minden darab lefoglalva) — nincs teendő")
        except (TypeError, ValueError):
            pass

    try:
        ok, indok = ordr.stop_ellenorzes(friss_qty, poz.current_price, stop_ar)
        if not ok:
            return False, indok
        # A FRISS mennyiséggel dolgozunk (részleges zárás után a régi darabszám túl nagy)
        p = ordr.stop_parameterek(symbol, friss_qty, stop_ar, crypto=cr.is_crypto(symbol))
        trading_client.submit_order(StopOrderRequest(
            symbol=p["symbol"], qty=p["qty"],
            side=OrderSide.SELL if p["oldal"] == "sell" else OrderSide.BUY,
            time_in_force=(TimeInForce.GTC if p["time_in_force"] == "gtc"
                           else TimeInForce.DAY),
            stop_price=p["stop_price"]))
        return True, f"stop pótolva {p['stop_price']} szinten ({p['qty']:g} db)"
    except Exception as e:
        return False, f"a stop pótlása nem sikerült: {e}"


def megbizas_diagnosztika(symbol):
    """Emberi olvasatú lista a szimbólum élő megbízásairól — a stop-hiány
    kivizsgálásához. (típus, státusz, ár, oldal)"""
    return [ordr.megbizas_leiras(o) for o in _osszes_elo_megbizas(symbol)]


def keres_stop_megbizast(symbol):
    """A szimbólumhoz tartozó élő stop (bracket-gyerek) megbízás."""
    return ordr.valassz_stop(_osszes_elo_megbizas(symbol))


def natív_trailing_bekapcsolas(symbol, qty, oldal, trail_szazalek):
    """
    A bracket STOP lábát lecseréli NATÍV, bróker-oldali trailing stopra.

    MIÉRT: a saját trailingünk csak akkor fut, ha az app él. Ha leállítod, lefagy,
    vagy elmegy a net, a stop ott marad, ahol volt. A natív trailing stop az
    Alpaca szerverén követi az árat — KIKAPCSOLT APP MELLETT IS.
    A take-profit lábat MEGTARTJUK (azt nem érinti).

    Visszaad: (sikerult, uzenet)
    """
    stop_megbizas = keres_stop_megbizast(symbol)
    if stop_megbizas is None:
        return False, "nincs cserélhető stop megbízás"
    try:
        trading_client.cancel_order_by_id(stop_megbizas.id)
    except Exception as e:
        return False, f"a régi stop nem törölhető: {e}"

    # A védő megbízás iránya ELLENTÉTES a pozícióval
    side = OrderSide.SELL if oldal == "long" else OrderSide.BUY
    utolso_hiba = None
    for _ in range(4):
        time.sleep(0.6)
        try:
            # GTC: a natív trailing pont arra való, hogy KIKAPCSOLT app mellett is
            # védjen — DAY-jel éjfélkor lejárna, és pont éjszakára szűnne meg.
            trading_client.submit_order(TrailingStopOrderRequest(
                symbol=symbol, qty=abs(int(qty)), side=side,
                time_in_force=TimeInForce.GTC, trail_percent=round(float(trail_szazalek), 2)))
            return True, f"natív trailing stop aktív ({trail_szazalek:.2f}%)"
        except Exception as e:
            utolso_hiba = e
    return False, f"a natív trailing stop nem küldhető be: {utolso_hiba}"


def _friss_atr(symbol, referencia_ar):
    """Friss ATR egy pozícióhoz, amikor nincs mihez viszonyítani (nincs stop).

    Elsődlegesen a valós órás adatból számol. Ha az bármiért nem elérhető,
    KONZERVATÍV tartalékot ad (az ár 1%-a) — a cél az, hogy inkább legyen egy
    értelmes védelmi szint, mint hogy a pozíció stop nélkül maradjon.
    """
    try:
        df = get_market_data(symbol)
        if df is not None and not getattr(df, "empty", True):
            a = float(df.iloc[-1]["atr"])
            if a == a and a > 0:
                return a
    except Exception as e:
        log_error(symbol, f"ATR-becslés sikertelen, tartalék érték: {e}")
    return max(float(referencia_ar) * 0.01, 0.01)


def allapot_helyreallitas(nyitott):
    """
    Pótolja a hiányzó pozíció-állapotot a brókertől kapott adatokból.

    MIÉRT KELL: ha az állapot elveszett (pl. app-újraindítás, vagy a pozíció nem
    ezen a gépen nyílt), akkor a stop nem látszik ÉS a trailing stop sem működne.
    A belépési árat és az irányt a bróker tudja, az aktuális stopot a nyitott
    stop-megbízásból olvassuk ki. A belépéskori ATR-t nem tudjuk visszaállítani,
    ezért azt a jelenlegi stop-távolságból becsüljük — így a trailing folytatódhat.
    """
    potolt = []
    for symbol, p in nyitott.items():
        # ══ ZÁRÁS FOLYAMATBAN? AKKOR NE NYÚLJUNK HOZZÁ ══
        # VALÓS ESET (2026-09-28, MSFT): 18:42:30-kor a záró rutin törölte a stopot
        # és a limitet, 18:42:31-kor kiment a piaci zárás, 18:42:33-ra teljesült —
        # és PONT ekkor futott ide a helyreállító, "VÉDTELEN POZÍCIÓ észlelve" hibával.
        # Hamis riasztás: a pozíció nem védtelen volt, hanem épp megszűnt.
        #
        # A 2026-09-05-i javítás a `karbantart_stopokat` ágat lefedte, EZT NEM.
        # Ugyanaz a hiba-család, egy másik ágon — a javítás fél úton megállt.
        if pstate.zarodik(symbol):
            continue
        if pstate.betolt(symbol):
            continue
        try:
            belepes = float(p.avg_entry_price)
            oldal = "long" if float(p.qty) > 0 else "short"
            megbizas = keres_stop_megbizast(symbol)
            stop = float(getattr(megbizas, "stop_price", None) or 0) if megbizas else 0.0

            if stop > 0:
                # ATR-becslés: a stop-távolság a belépéstől = sl_atr * ATR
                becsult_atr = abs(belepes - stop) / max(sl_atr, 0.1)
            else:
                # ══ NINCS STOP A BRÓKERNÉL — ez a LEGVESZÉLYESEBB eset. ══
                # KORÁBBI HIBA: itt `continue` állt ("stop nélkül nincs mit karbantartani"),
                # ezért NEM jött létre állapot -> a karbantart_stopokat is kihagyta
                # ("nincs mentett pozíció-állapot") -> a stop-pótló őr SOHA nem futott le rá.
                # Vagyis pont ott nem volt védelem, ahol a legnagyobb szükség lett volna:
                # egy védtelen pozíció NÉMÁN átcsúszott a rendszeren (pl. app-újraindítás
                # után, ha a bracket stop lába közben törlődött).
                # MOST: friss ATR-t számolunk, és a JELENLEGI árból származtatunk egy
                # védelmi szintet, hogy a stop-pótló őrnek legyen mit beküldenie.
                becsult_atr = _friss_atr(symbol, belepes)
                jelenlegi = float(getattr(p, "current_price", 0) or belepes)
                tav = sl_atr * becsult_atr
                nyers = (jelenlegi - tav) if oldal == "long" else (jelenlegi + tav)
                stop = tickre_kerekit(max(nyers, 0.0), crypto=cr.is_crypto(symbol))
                log_error(symbol, f"VÉDTELEN POZÍCIÓ észlelve állapot-helyreállításkor "
                                  f"(nincs stop a brókernél) — pótlási szint: {stop}")

            # A `belepes` itt a bróker avg_entry_price-a, vagyis MÁR a tényleges
            # fill — a horgony ezért eleve 'fill'. Az sl_atr eltevése így is kell:
            # egy későbbi rész-fill eseménynél ebből számol a stream.
            pstate.belepes_mentese(symbol, oldal, belepes, becsult_atr, stop,
                                   sl_atr=sl_atr, horgony="fill")
            potolt.append(symbol)
        except Exception as e:
            log_error(symbol, f"Állapot-helyreállítás sikertelen: {e}")
    return potolt


def karbantart_stopokat(nyitott, trail_atr, breakeven, sl_atr):
    """
    ÉLŐ trailing stop + breakeven: minden nyitott pozícióra frissíti a szélsőértéket,
    kiszámolja az új stopot, és ha az a nyereség irányába mozdult, MÓDOSÍTJA a
    stop megbízást az Alpacánál. Ez szünteti meg a backtest és az éles futás eltérését.

    A stop védelme túl fontos ahhoz, hogy némán bukjon el. Ezért minden pozícióra
    VISSZAJELZÜNK: vagy megtörtént a módosítás, vagy megmondjuk, miért nem.
    (2026-07-22: a QQQ elérte a +1R-t, a breakevennek be kellett volna húznia a
    stopot a belépési árra — nem történt meg, és mivel mindkét kilépési ág néma
    `continue` volt, semmi nem árulta el, hol akadt el.)

    HIÁNYZÓ STOP: minden pozíción ellenőrizzük, hogy VAN-E egyáltalán élő stop
    megbízás — nem csak akkor, ha épp van mit húzni. Ha nincs, pótoljuk.

    Visszaad: (frissitesek, kihagyasok, potlasok)
    """
    eredmenyek, kihagyasok, potlasok = [], [], []
    for symbol, poz in nyitott.items():
        try:
            # ══ ZÁRÁS FOLYAMATBAN? AKKOR NE NYÚLJUNK HOZZÁ ══
            # A 2026-09-04-i eset: a záró rutin 17:18:04-kor törölte a stopokat, mi
            # 17:18:05-07-kor mind a hármat visszatettük, 17:18:23-kor pedig a záró
            # rutin megint törölte őket. Tizenkilenc másodperc önmagunk elleni harc,
            # három fölösleges megbízás — és ha a zárás elakadt volna, három POZÍCIÓ
            # NÉLKÜLI stop marad a brókernél, ami nem véd, hanem nyit.
            # A jelölés LEJÁR (position_state.ZARAS_JELOLES_MP), tehát egy beragadt
            # zárás nem tudja tartósan kikapcsolni a védelmet.
            if pstate.zarodik(symbol):
                kihagyasok.append((symbol, "zárás van folyamatban — a stop-kezelés szünetel"))
                continue

            allapot = pstate.betolt(symbol)
            if not allapot:
                # Olyan pozíció, amit nem ez a bot nyitott (vagy régebbi verzió).
                # MÁSODIK VÉDELMI RÉTEG: állapot nélkül sem hagyjuk némán elmenni —
                # legalább azt ellenőrizzük, VAN-E stopja. Ha nincs, az VÉSZHELYZET,
                # és hangosan jelezzük (a néma 'kihagyás' korábban elrejtette ezt).
                if keres_stop_megbizast(symbol) is None:
                    mi_van = " | ".join(megbizas_diagnosztika(symbol)) or "EGYETLEN élő megbízás sincs"
                    kihagyasok.append((symbol, f"🚨 VÉDTELEN — nincs stop ÉS nincs mentett "
                                               f"állapot · brókernél: {mi_van}"))
                    log_error(symbol, f"VÉDTELEN POZÍCIÓ: nincs stop és nincs mentett állapot "
                                      f"— élő megbízások: {mi_van}")
                else:
                    kihagyasok.append((symbol, "nincs mentett pozíció-állapot (de van stop)"))
                continue

            jelenlegi_ar = float(poz.current_price)
            allapot = pstate.extremum_frissites(symbol, jelenlegi_ar) or allapot

            uj_stop = uj_trailing_stop(
                allapot["oldal"], allapot["entry_price"], allapot["entry_atr"],
                allapot["extremum"], allapot.get("stop"),
                trail_atr=trail_atr, breakeven=breakeven, sl_atr=sl_atr,
                crypto=cr.is_crypto(symbol))

            stop_megbizas = keres_stop_megbizast(symbol)

            # --- 1. VAN-E EGYÁLTALÁN STOP? Ez fontosabb, mint a trailing. ---
            if stop_megbizas is None:
                # A pozíció védtelen. Kiírjuk, mi van a brókernél (ebből derül ki,
                # hogy a stop láb hiányzik-e, vagy csak a keresés nem találta),
                # és azonnal pótoljuk: stop nélkül nem maradhat nyitott pozíció.
                mi_van = " | ".join(megbizas_diagnosztika(symbol)) or "EGYETLEN élő megbízás sincs"
                cel = uj_stop or allapot.get("stop")
                sikerult, uzenet = stop_potlas(symbol, poz, cel)
                if sikerult:
                    pstate.stop_frissites(symbol, cel)
                    potlasok.append((symbol, uzenet))
                    log_decision("A", symbol, cel, "STOP-PÓTLÁS", 0, cel, None,
                                 vegrehajtva=True,
                                 megjegyzes=f"hiányzó stop pótolva — a brókernél volt: {mi_van}")
                elif nem_vedtelen_ok(uzenet):
                    # NEM védtelenség: a bróker szerint nincs mit védeni (zárul vagy
                    # már lezárult). Se riasztás, se hibanapló — csak tájékoztatás.
                    tiszta = uzenet.replace(NEM_VEDTELEN_ELOTAG, "").strip()
                    kihagyasok.append((symbol, f"stop nem kell — {tiszta}"))
                else:
                    kihagyasok.append((symbol, f"⚠️ VÉDTELEN — nincs stop és a pótlás "
                                               f"sem sikerült: {uzenet} · brókernél: {mi_van}"))
                    log_error(symbol, f"VÉDTELEN POZÍCIÓ: nincs stop megbízás, a pótlás "
                                      f"sem sikerült ({uzenet}) — élő megbízások: {mi_van}")
                continue

            # --- 2. TRAILING: van stop, kell-e mozdítani? ---
            if uj_stop is None:
                be, atr_ = allapot["entry_price"], allapot["entry_atr"]
                tav = (allapot["extremum"] - be) if allapot["oldal"] == "long" else (be - allapot["extremum"])
                kihagyasok.append((symbol, f"még nincs mit húzni — csúcs {tav/(sl_atr*atr_):+.2f}R, "
                                           f"stop marad {allapot.get('stop')}"))
                continue

            # ÉRVÉNYESSÉG: a piac túloldalára eső stopot a piac közelébe vágjuk (különben
            # az Alpaca elutasítja: "must be <= base_price - 0.01"), és csak a nyereség
            # irányába mozdítunk. A capped stop a következő tick-en kiszállat — a trail szándéka.
            regi = allapot.get("stop")
            uj_stop, mozdithato = ervenyes_trailing_stop(
                uj_stop, jelenlegi_ar, allapot["oldal"], regi, crypto=cr.is_crypto(symbol))
            if not mozdithato:
                kihagyasok.append((symbol, f"a trail a piac túloldalára esne; a régi stop "
                                           f"({regi}) legalább annyira szoros — marad"))
                continue
            trading_client.replace_order_by_id(
                stop_megbizas.id, ReplaceOrderRequest(stop_price=uj_stop))
            pstate.stop_frissites(symbol, uj_stop)
            eredmenyek.append((symbol, regi, uj_stop))
        except Exception as e:
            kihagyasok.append((symbol, f"hiba: {e}"))
            log_error(symbol, f"Stop-karbantartás hiba: {e}")
    return eredmenyek, kihagyasok, potlasok


def parse_llm_decision(text):
    """Az LLM kockázatkezelő szövegéből kiolvassa a döntést és a mennyiséget."""
    t = text.upper()
    if "DÖNTÉS: VÉTEL" in t:
        d = "VÉTEL"
    elif "DÖNTÉS: ELADÁS" in t:
        d = "ELADÁS"
    else:
        d = "KIVÁRÁS"
    m = re.search(r"MENNYISÉG:\s*(\d+)", t)
    return d, (int(m.group(1)) if m else 1)

# --- FELHASZNÁLÓI FELÜLET ÉS OLDALSÁV ---
st.sidebar.header("Platform Beállítások")
termek_forras = st.sidebar.radio(
    "Termékek forrása", ["Fix lista", "Screener (legaktívabbak)", "Fix + screener"],
    help="A screener a nap legaktívabb papírjait adja — dinamikus, de kevésbé "
         "kiszámítható univerzum. A szűrés kihagyja a nem kereskedhetőket.")

# --- ESZKÖZOSZTÁLY-SZŰRŐ ---
# A részvénypiac magyar idő szerint 15:30–22:00 között él. Az idő nagy részében
# tehát csak a kriptóval lehet kereskedni (24/7) — ezt egy kattintással váltjuk.
_reszveny_lista = list(TRADABLE_ASSETS.keys())


@st.cache_data(ttl=21600)
def _elerheto_kriptok():
    """A brókernél ténylegesen kereskedhető kriptók (nem beégetett lista)."""
    return cr.elerheto_kriptok(trading_client)


_kripto_lista = _elerheto_kriptok()

_piac_most = get_piac_allapot()          # cache-elt (30 mp), lentebb újra használjuk
_piac_zarva = bool(_piac_most.get("elerheto")) and not _piac_most.get("nyitva")

auto_kripto = st.sidebar.toggle(
    "Piaczárás után automatikusan kriptó", value=True,
    help="Ha a részvénypiac zárva, a bot automatikusan csak kriptóval kereskedik "
         "(24/7). Kikapcsolva kézzel választhatsz eszközosztályt.")

if auto_kripto and _piac_zarva:
    eszkozosztaly = "Kriptó"
    _kov = _piac_most.get("kovetkezo_nyitas")
    st.sidebar.info("🔴 Részvénypiac zárva → **kriptó mód** (24/7)"
                    + (f"\n\nNyitás: {pd.Timestamp(_kov):%m-%d %H:%M}" if _kov is not None else ""))
else:
    eszkozosztaly = st.sidebar.radio(
        "Eszközosztály", ["Mind", "Részvény", "Kriptó"], horizontal=True,
        help="Kriptó: 24/7, csak long, tört mennyiség.")

_opciok = {"Mind": _reszveny_lista + _kripto_lista,
           "Részvény": _reszveny_lista,
           "Kriptó": _kripto_lista}[eszkozosztaly]

# Gyorsválasztó gombok — a felirat MEGMONDJA, hányat választ (korábban
# "Összes kriptó" néven csak 5-öt vett — félrevezető volt).
_g1, _g2, _g3 = st.sidebar.columns(3)
if _g1.button(f"₿ Mind ({len(_kripto_lista)})", use_container_width=True,
              help="Az összes kereskedhető kriptó. Több termék = több esély jelzésre, "
                   "de hosszabb ciklusidő."):
    st.session_state["valasztott_termekek"] = list(_kripto_lista)
if _g2.button("₿ Top 8", use_container_width=True,
              help="A 8 legnagyobb/leglikvidebb kriptó — jó kompromisszum."):
    _fo = [s for s in ["BTC/USD", "ETH/USD", "SOL/USD", "LTC/USD", "BCH/USD",
                       "AVAX/USD", "LINK/USD", "DOT/USD"] if s in _kripto_lista]
    st.session_state["valasztott_termekek"] = _fo or list(_kripto_lista)[:8]
if _g3.button("Törlés", use_container_width=True):
    st.session_state["valasztott_termekek"] = []

# A korábbi választás megőrzése, de csak az aktuális eszközosztályon belül
_elozo = st.session_state.get("valasztott_termekek", ["QQQ"])
_alap = [s for s in _elozo if s in _opciok]
if not _alap and _opciok:
    _alap = ["BTC/USD"] if eszkozosztaly == "Kriptó" else ["QQQ"]

fix_symbols = st.sidebar.multiselect(
    "Fix termékek:", options=_opciok, default=_alap,
    help="A '/' jelű termékek (BTC/USD) kriptók: 24/7, csak long, tört mennyiség.")
st.session_state["valasztott_termekek"] = fix_symbols

screener_symbols, screener_reszletek = [], []
if termek_forras != "Fix lista":
    sc1, sc2 = st.sidebar.columns(2)
    screener_db = sc1.number_input("Hány papír", min_value=1, max_value=30, value=8)
    screener_szerint = sc2.selectbox("Rangsor", ["trades", "volume"],
                                     help="A kötésszám gyakran jobb likviditás-jelző, "
                                          "mert a nagy volumen jöhet néhány blokk-kötésből is.")
    screener_min_ar = st.sidebar.number_input("Min. ár ($)", min_value=1.0, value=5.0,
                                              help="Penny stockok kizárása (széles spread).")
    screener_csak_short = st.sidebar.checkbox("Csak shortolható papírok", value=False)

    @st.cache_data(ttl=900)
    def _screener(db, szerint, min_ar, csak_short):
        return binfo.screener_jeloltek(
            ALPACA_API_KEY, ALPACA_SECRET_KEY, trading_client, top=int(db),
            szerint=szerint, min_ar=min_ar, csak_shortolhato=csak_short)

    screener_elutasitva = []
    try:
        screener_symbols, screener_reszletek, screener_elutasitva = _screener(
            screener_db, screener_szerint, screener_min_ar, screener_csak_short)
    except Exception as e:
        st.sidebar.warning(f"Screener nem elérhető: {e}")

    if screener_symbols:
        st.sidebar.success(f"📡 Screener: {', '.join(screener_symbols)}")
        with st.sidebar.expander("Screener részletek"):
            st.dataframe(pd.DataFrame(screener_reszletek), hide_index=True,
                         use_container_width=True)
    else:
        st.sidebar.caption("A screener nem adott vissza jelöltet.")

    # Ami KIESETT — enélkül nem derül ki, hogy a szűrő dolgozik-e egyáltalán
    if screener_elutasitva:
        with st.sidebar.expander(f"🚯 Screener kiszűrt ({len(screener_elutasitva)})"):
            for _s, _ok in screener_elutasitva:
                st.caption(f"{_s} — {_ok}")

if termek_forras == "Fix lista":
    selected_symbols = fix_symbols
elif termek_forras == "Screener (legaktívabbak)":
    selected_symbols = screener_symbols
else:
    selected_symbols = list(dict.fromkeys(fix_symbols + screener_symbols))

# === ESZKÖZOSZTÁLY-SZŰRŐ A VÉGSŐ LISTÁRA ===
# HIBA VOLT: a screener CSAK RÉSZVÉNYT ad (az Alpaca most-actives nem ismer
# kriptót), és eddig megkerülte az eszközosztály-szűrőt. Kriptó módban így a bot
# 8 részvényt elemzett, amiket aztán mind a "piac zárva" guard blokkolt —
# vagyis a teljes ciklus feleslegesen futott le.
_elotte = list(selected_symbols)
if eszkozosztaly == "Kriptó":
    selected_symbols = [s for s in selected_symbols if cr.is_crypto(s)]
elif eszkozosztaly == "Részvény":
    selected_symbols = [s for s in selected_symbols if not cr.is_crypto(s)]

_kiszurt = [s for s in _elotte if s not in selected_symbols]
if _kiszurt:
    st.sidebar.warning(
        f"⚠️ {len(_kiszurt)} termék kiszűrve ({eszkozosztaly} mód): "
        f"{', '.join(_kiszurt[:6])}{'…' if len(_kiszurt) > 6 else ''}")

# Kriptó módban a screener használhatatlan — essünk vissza a fix kriptó-listára
if eszkozosztaly == "Kriptó" and not selected_symbols:
    if termek_forras != "Fix lista":
        st.sidebar.info("📡 A screener csak részvényt ad — kriptó módban a fix listát használom.")
    selected_symbols = [s for s in fix_symbols if cr.is_crypto(s)] or _kripto_lista[:3]

# Veszélyhelyzeti Kill Switch (Pánikgomb)
st.sidebar.divider()
st.sidebar.subheader("🚨 Vészhelyzet")

# ── LEÁLLÍTÁS-ŐR (2026-08-26-i eset) ──
# Az appot a napvégi zárás előtt állították le; a TSLA short éjszakára nyitva
# maradt, a DAY stop lejárt, és semmi nem figyelmeztetett. Ez a doboz ÁLLANDÓAN
# mutatja: van-e nyitott pozíció, és mikor jön a napvégi zárás — hogy a leállítás
# előtt lásd, mit hagynál őrizetlenül.
_lo_pozik = get_nyitott_poziciok()
if _lo_pozik.hiba:
    st.sidebar.warning("⚠️ **A pozíciók most nem kérdezhetők le** (hálózat vagy bróker) — "
                       "NE állítsd le az appot, amíg nem látszik, van-e nyitott pozíció.")
elif _lo_pozik:
    _lo_lista = ", ".join(f"{s} ({float(p.qty):+g})" for s, p in _lo_pozik.items())
    st.sidebar.error(
        f"⛔ **NE állítsd le az appot!** {len(_lo_pozik)} nyitott pozíció: {_lo_lista}.\n\n"
        f"Leállítás előtt zárd a pozíciókat (lenti gomb), vagy várd meg a napvégi "
        f"zárást. A bróker-oldali stop GTC (éjszaka is él), de trailing és napvégi "
        f"zárás CSAK futó app mellett van.")
else:
    st.sidebar.success("✅ Nincs nyitott pozíció — az app biztonságosan leállítható.")

if st.sidebar.button("MINDEN POZÍCIÓ LEZÁRÁSA", type="primary"):
    # A kill switch is TÖRLI a stopokat, mielőtt zárna — tehát ugyanaz a
    # versenyhelyzet fenyegeti, mint a zar_poziciot-ot (2026-09-04). Ezért itt is
    # jelöljük a szimbólumokat, mielőtt bármit is küldenénk.
    _kill_symbols = list(_lo_pozik.keys())
    _kill_ok = False          # a `finally` is olvassa
    for _s in _kill_symbols:
        pstate.zaras_indul(_s)
    try:
        trading_client.close_all_positions(cancel_orders=True)
        _kill_ok = True
        st.sidebar.error("KILL SWITCH AKTIVÁLVA: Minden pozíció lezárva, megbízások törölve!")
        # AUDIT-NYOM: a kill switch korábban SEMMIT nem naplózott. A 2026-09-03/04-i
        # elemzésnél emiatt nem lehetett eldönteni a naplóból, hogy egy tömeges zárást
        # a profit-védő, a napvégi zárás vagy ez a gomb indított — pedig ez a nap
        # legfontosabb eseménye. Minden pozíció-záró útnak nyomot kell hagynia.
        for _s in _kill_symbols:
            log_decision("A", _s, 0, "ZÁRÁS", 0, None, None, vegrehajtva=True,
                         megjegyzes="pozíció zárva (KILL SWITCH — kézi tömeges zárás)")
        notif.ertesit("🛑 KILL SWITCH",
                      f"Minden pozíció lezárva: {', '.join(_kill_symbols) or '(nem volt nyitott)'}")
    except Exception as e:
        st.sidebar.error(f"Hiba a lezárás során: {e}")
        log_error("KILL-SWITCH", f"tömeges zárás sikertelen: {e}", throttle=False)
    finally:
        # SIKERES tömeges zárásnál hagyjuk LEJÁRNI a jelölést: a hívás visszatérése
        # csak a befogadást jelenti, a fillek másodpercekkel később zárulnak le, és
        # addig a pozíciók stop nélkül léteznek (2026-09-28, MSFT-eset).
        # SIKERTELENNÉL azonnal feloldjuk — ott a pozíciók nyitva maradtak.
        if not _kill_ok:
            for _s in _kill_symbols:
                pstate.zaras_vege(_s)

st.sidebar.divider()

# Automatizálási beállítások
st.sidebar.subheader("Automatizálás")
eles_kereskedes = st.sidebar.toggle("Éles Végrehajtás Engedélyezése", value=False)
# EGYPÉLDÁNYOS ÉLES-ZÁR: ha az ütemezett runner (vagy egy másik app-példány) már
# élesben kereskedik, itt NEM megy ki megbízás — két éles bot ugyanarra a jelre
# duplán kötne. Az app ilyenkor megfigyelésre és kézi zárásra használható.
_masik_eles = elz.masik_eles_bot()
if eles_kereskedes and _masik_eles:
    st.sidebar.error(
        f"⛔ Már fut egy ÉLES bot ({_masik_eles.get('forras')}, PID {_masik_eles.get('pid')}). "
        "Itt az éles végrehajtás LETILTVA, hogy ne legyen dupla kötés. A pozíciók "
        "figyelése és a kézi zárás működik.")
    eles_kereskedes = False
elif eles_kereskedes:
    elz.frissit("app")
elif _masik_eles:
    st.sidebar.info(f"ℹ️ Élesben most a(z) **{_masik_eles.get('forras')}** kereskedik "
                    f"(PID {_masik_eles.get('pid')}).")
auto_refresh = st.sidebar.toggle("Folyamatos Elemző Ciklus", value=False)
refresh_interval = st.sidebar.number_input("Elemzési ciklus (másodperc)", min_value=30, value=300,
                                           help="Az LLM-lánc ilyen ritkán fut — ez a drága művelet.")
pozicio_frissites = st.sidebar.number_input("Pozíció-figyelés (másodperc)", min_value=5, value=15,
                                            help="A nyitott pozíciók ára, P/L-je és a trailing stop "
                                                 "ilyen sűrűn frissül. Olcsó művelet.")

if eles_kereskedes:
    st.sidebar.warning("VIGYÁZAT: A bot mostantól ténylegesen kereskedik a piacon!")

# --- MEGJELENÍTÉS (folyamatos módban a képernyő ne fusson tele) ---
st.sidebar.divider()
st.sidebar.subheader("🖥️ Megjelenítés")
reszletek_szama = st.sidebar.slider(
    "Részletesen mutatott termékek", min_value=1, max_value=12, value=5,
    help="A jelzést adó termékek elöl. A teljes előzmény a dashboardon van.")
reszletes_grafikon = st.sidebar.toggle(
    "Grafikon a részleteknél", value=False,
    help="Folyamatos módban érdemes kikapcsolva hagyni — sokkal gyorsabb.")
llm_csak_jelzesnel = st.sidebar.toggle(
    "LLM csak jelzésnél (gyors mód)", value=True,
    help="Egy termék LLM-elemzése ~45-70 mp. 12 terméknél ez 10+ perc lenne. "
         "Bekapcsolva az LLM csak akkor fut, ha a szabály jelez vagy magas a pontszám — "
         "különben úgysincs mit vétóznia.")
llm_pont_kuszob = st.sidebar.slider(
    "LLM-hívás ettől a pontszámtól", min_value=1, max_value=MAX_SCORE, value=3,
    help="Ennél alacsonyabb pontszámnál nem hívjuk az LLM-et (ha a gyors mód aktív).")
koteg_meret = st.sidebar.number_input(
    "Termék / feldolgozási adag", min_value=1, max_value=10, value=3,
    help="Az elemzés adagokban fut, hogy egyetlen futás se tartson sokáig. "
         "Ha sok az LLM-hívás, csökkentsd 1-re.")

# Kockázatkezelési vezérlők (alapértékek a config.py-ból / .env-ből)
st.sidebar.divider()
st.sidebar.subheader("🛡️ Kockázatkezelés")
max_position_pct = st.sidebar.slider(
    "Max. pozícióméret a portfólió %-ában", min_value=1, max_value=100,
    value=int(MAX_POSITION_PCT), step=1)
stop_loss_pct = st.sidebar.number_input(
    "Stop-loss távolság (%)", min_value=0.5, value=float(STOP_LOSS_PCT), step=0.5)
take_profit_pct = st.sidebar.number_input(
    "Take-profit távolság (%)", min_value=0.5, value=float(TAKE_PROFIT_PCT), step=0.5)
max_egyideju_pozicio = st.sidebar.number_input(
    "Max. egyidejű pozíció", min_value=1, value=3,
    help="Összesített kitettség korlátja.")
korrelacio_szuro = st.sidebar.toggle(
    "Korreláció-szűrő", value=True,
    help="Egy korrelációs csoportból (pl. QQQ/SPY/IWM/DIA/XLK) egyszerre csak egy "
         "pozíció — a többszörözött azonos fogadás nem diverzifikáció. Az azonos "
         "alaptermékű termékeket (SOXL/SOXS, QQQ/TQQQ, GOOG/GOOGL) mindig kizárja.")
max_korrelacio = st.sidebar.slider(
    "Hozam-korreláció küszöb (|ρ|)", min_value=0.80, max_value=1.00,
    value=float(MAX_HOZAM_KORRELACIO), step=0.01, disabled=not korrelacio_szuro,
    help="Két termék gyertyánkénti hozamának korrelációja e fölött = gyakorlatilag "
         "ugyanaz a fogadás (a térképen nem szereplő tőkeáttételes/inverz párokra). "
         "Mérés (15 perces hozam): QQQ/TQQQ 0,999 · SOXL/SOXS −0,994 · GOOG/GOOGL "
         "0,983, de SOXL/AMD 0,946 · AMD/MU 0,796. A 0,97 csak a 'szinte azonosakat' "
         "tiltja; lejjebb véve már szektortársakat is kizár (az stratégiaváltás). "
         "1,00 = kikapcsolva.")

# --- A/B KERESKEDÉSI MÓD ---
# Mindkét ág döntése MINDEN ciklusban naplózódik (logs/trades_A.csv, trades_B.csv),
# de csak a kiválasztott ág ad be valós (papír) megbízást. Így összehasonlíthatod őket.
st.sidebar.divider()
st.sidebar.subheader("🅰️🅱️ A/B kereskedési mód")
ab_mod = st.sidebar.radio(
    "Melyik ág hajtson végre?",
    options=["A", "B"],
    format_func=lambda x: "A — Szabály dönt + LLM vétó" if x == "A" else "B — Tiszta LLM",
    help="A: a backtestelt szabály lép be, az LLM megvétózhatja. B: a jelenlegi tiszta LLM-döntés.")
allow_short = st.sidebar.checkbox("Short pozíciók engedélyezése (A ág)", value=True)
min_score = st.sidebar.slider(
    f"Belépési pontszám-küszöb (A ág, max {MAX_SCORE})", min_value=1, max_value=MAX_SCORE, value=6,
    help="Hány szabálynak kell egyetértenie a belépéshez. A 2026-01–07 portfólió-visszamérés "
         "szerint az él KIZÁRÓLAG a 6/6-nál van (min_score=6: +4,4%, min_score=4: -11,7%). "
         "Ezért az alap most 6.")
konfluencia_mod = st.sidebar.selectbox(
    "Konfluencia-mód (A ág)",
    options=["6/6", "kapu_2_3", "auto"],
    format_func=lambda x: {"6/6": "6/6 — klasszikus (mind a 6 jel szavaz)",
                           "kapu_2_3": "Kapu + 2/3 irány (ÉLES ALAP)",
                           "auto": "Auto — rezsim-váltó (trendben 2/3, oldalazásban 6/6)"}[x],
    index=1,   # kapu_2_3 az éles alap (2026-08-18-tól, tudatos döntés)
    help="6/6: a bevált, alapértelmezett modell. Kapu+2/3: az irány nélküli jelek "
         "(ADX, volatilitás, volumen) KEMÉNY SZŰRŐK, és csak az irányos jelek "
         "(SMA50/200, RSI) szavaznak; elég a többség (2/3). Auto: erős trendben "
         "(magas ADX) a lazább 2/3, oldalazásban a szigorú 6/6 — jelenként dönt. "
         "A walk-forward szerint a lazítás CSAK trendben segített. "
         "AJÁNLÁS: előbb PAPER számlán, a 6/6 mellett fusson.")
# ÉLES ALAP 2026-11-07-től: 3 (csak 3/3-as jel). A teljes futási történet (135 valós
# kötés, 323 szabály-jel) szerint a 2/3-as jelek voltak a leggyengébbek: a 29 valós
# 2/3-as kötés átlaga −0,20R (mindkét félévben negatív), az AI által jóváhagyott
# 2/3-asoké −0,37R; a szimulációban kihagyásuk +0,03–0,05R/jel. NEM szignifikáns
# (p≈0,2) — a döntési napló a pontszámot továbbra is rögzíti, így a 2/3-as jelek
# "árnyékban" tovább mérhetők. Lásd strategia_elemzes/.
irany_kuszob = st.sidebar.slider(
    "Irányos küszöb (kapu-/auto-módban)", min_value=1, max_value=3, value=3,
    help="A kapu+irány (és auto trend-ág) módban hány irányos jel (SMA50/200, RSI) "
         "kell a belépéshez. 3 = a 6/6-tal egyenértékű (ÉLES ALAP 2026-11-07-től: a 2/3-as "
         "jelek voltak a leggyengébbek, −0,20R/kötés); 2 = a nyári lazítás; 1 = már zajos.")
rezsim_adx_kuszob = st.sidebar.slider(
    "Rezsim ADX-küszöb (csak auto)", min_value=15.0, max_value=40.0, value=25.0, step=1.0,
    help="Az 'auto' módban e ADX FELETT tekintjük erős trendnek (lazább 2/3 modell); "
         "alatta oldalazás (szigorú 6/6). Az ADX-et a jel-gyertyából olvassuk.")
if konfluencia_mod == "auto":
    st.sidebar.warning("⚠ Auto rezsim: a visszamérés szerint ez a leggyengébb a három közül "
                       "(a 2/3 hozamának töredéke, de annak drawdownja).")
elif konfluencia_mod == "kapu_2_3" and irany_kuszob >= 3:
    st.sidebar.caption("Kapu + 3/3 (éles alap 2026-11-07-től): a kapuk és mind a 3 irányos "
                       "jel kell — egyenértékű a 6/6-tal. A 2/3-as jelek a naplóban tovább mérhetők.")
elif konfluencia_mod == "kapu_2_3":
    st.sidebar.caption("Kapu+2/3: több kötés és magasabb visszamért hozam, "
                       "de nagyobb szórás — oldalazó piacon rosszabb lehet a 6/6-nál.")
kripto_trend_szuro = st.sidebar.toggle(
    "Kriptó trend-szűrő (csak emelkedő SMA200 felett)", value=True,
    help="A kriptó long-only; eső piacon strukturálisan veszít. Bekapcsolva csak akkor "
         "veszünk kriptót, ha az ár az EMELKEDŐ 200-as mozgóátlag felett van.")
veto_bypass_kuszob = st.sidebar.slider(
    "Vétó-mentesség ettől a pontszámtól", min_value=1, max_value=MAX_SCORE + 1, value=5,
    help=f"Ha az A ág pontszáma eléri ezt, az LLM KIVÁRÁS-vétója NEM blokkol. "
         f"{MAX_SCORE + 1} = a vétó mindig érvényes (kikapcsolva).")
veto_ellentmondas_blokkol = st.sidebar.checkbox(
    "Ellentétes irányú LLM-döntés akkor is blokkoljon", value=True,
    help="Ha az LLM konkrétan az ELLENKEZŐ irányt mondja, az valódi nézeteltérés — "
         "ez magas pontszámnál is blokkolhat. A puszta óvatoskodás (KIVÁRÁS) viszont nem.")
risk_pct = st.sidebar.number_input("Kockázat/pozíció (A, tőke %-ában)", min_value=0.1, value=1.0, step=0.1)
sl_atr = st.sidebar.number_input("Stop-loss ATR szorzó (A)", min_value=0.5, value=2.0, step=0.5)
tp_atr = st.sidebar.number_input("Take-profit ATR szorzó (A)", min_value=0.5, value=4.0, step=0.5)

# --- ÉLŐ TRAILING STOP (a backtesttel azonos kilépési logika) ---
nativ_trailing = st.sidebar.toggle(
    "Natív (bróker-oldali) trailing stop", value=False,
    help="Belépés után a bracket stop lábát natív trailing stopra cseréli. "
         "Előny: KIKAPCSOLT APP MELLETT IS követi az árat. "
         "Hátrány: a breakeven-logika és az ATR-alapú finomhangolás elveszik.")
nativ_trail_pct = st.sidebar.number_input(
    "Natív trailing távolság (%)", min_value=0.1, max_value=20.0, value=1.5, step=0.1)
eszkoz_ellenorzes = st.sidebar.toggle(
    "Eszköz-ellenőrzés belépés előtt", value=True,
    help="Shortolható-e, van-e kölcsönözhető készlet, kereskedhető-e egyáltalán.")

# --- VÉGREHAJTÁSI KÖLTSÉG: spread-szűrő + limit belépés ---
st.sidebar.divider()
st.sidebar.subheader("💵 Végrehajtási költség")
limit_belepes = st.sidebar.toggle(
    "Limit belépés (market helyett)", value=True,
    help="Market orderrel MINDEN trade-en megfizeted a teljes spreadet. "
         "A limit ebből spórol, vagy legalább cappeli a legrosszabb fill-árat.")
limit_mod = st.sidebar.selectbox(
    "Limit ár", [ex.MOD_MID, ex.MOD_AGRESSZIV, ex.MOD_PASSZIV],
    format_func=lambda m: {"mid": "Középár (spórol a spread felén)",
                           "agressziv": "Agresszív (biztos fill, cappelt ár)",
                           "passziv": "Passzív (legjobb ár, bizonytalan fill)"}[m],
    help="Középár: jó kompromisszum. Passzív: gyakran nem tölt be — kevés jelnél kockázatos.")
spread_szuro = st.sidebar.toggle(
    "Spread-szűrő", value=True,
    help="Széles spreadnél a trade már induláskor veszteségben van — ilyenkor kihagyjuk.")
max_spread_atr = st.sidebar.number_input(
    "Max. spread (az ATR %-ában)", min_value=1.0, max_value=100.0, value=10.0, step=1.0,
    help="A stopod 2×ATR. Ha a spread az ATR 10%-a, az oda-vissza ~0,1R költség.")

# --- DRIFT-SZŰRŐ (elavult jel) ---
# A jel a gyertyazáró árból születik, de a gyertya lezárultáig újraértékelődik.
# Ha közben az ár elszaladt, a jel-árhoz kötött stop és méret hibás kockázatot ad.
drift_szuro = st.sidebar.toggle(
    "Drift-szűrő (elavult jel)", value=True,
    help="Ha az élő ár messze járt már a jel-ártól, a jel elavult — kihagyjuk. "
         "Mérés: 51 élő belépésből 18-nál >25%-kal tért el a valós kockázat a tervtől.")
max_drift_atr = st.sidebar.number_input(
    "Max. jel-drift (az ATR %-ában)", min_value=10.0, max_value=300.0,
    value=float(ex.MAX_JEL_DRIFT_ATR_PCT), step=10.0,
    help="A stop 2×ATR-re van. Fél ATR elmozdulás már ~25%-kal rontja el a "
         "stop-távolságot, és vele a tervezett 1%-os kockázatot.")
belepo_max_var = st.sidebar.number_input(
    "Belépő max. várakozás (mp)", min_value=15, max_value=900,
    value=int(ex.BOT_BELEPO_MAX_VAR_MP), step=15,
    help="Ha a limit-belépő ennyi idő alatt SEMMIT nem teljesül, a bot törli "
         "(a stop- és a cél-lábbal együtt). 2026-10-21: egy nem teljesült MSTR-"
         "belépő másnap nyitáskor, a bot leállása alatt teljesült. A napvégi "
         "zárási ablakban minden függő belépő törlődik.")

# --- JELÖLTSZŰRŐ ---
# A spread-szűrő a BELÉPÉSNÉL fog meg egy rossz papírt — de addigra már
# elment rá az elemzés és 3 LLM-hívás. Ez a szűrő ELŐBB dönt: bekerülhet-e
# egyáltalán a papír a jelöltek közé. Az alapértékek a 2026-07-22-i mérésből
# származnak, ahol a 30 elemzett részvény élesen kettévált (lásd jeloltek.py).
jelolt_szuro_be = st.sidebar.toggle(
    "Jelöltszűrő (likviditás)", value=True,
    help="Illikvid és extrém volatilis papírok kizárása MÉG AZ ELEMZÉS ELŐTT. "
         "Ezekre a stratégia gyakran ad magas pontot, de a spread miatt "
         "sosem köthetők meg gazdaságosan.")
jsz_min_forgalom = st.sidebar.number_input(
    "Min. forgalom (M$/gyertya)", min_value=0.0, max_value=500.0, value=20.0, step=5.0,
    help="A mért határ: a kereskedhető papírok $33M felett, a problémásak "
         "$7,9M alatt voltak.")
jsz_max_atr_pct = st.sidebar.number_input(
    "Max. ATR (az ár %-ában)", min_value=0.5, max_value=50.0, value=4.0, step=0.5,
    help="A mért határ: kereskedhető 0,13–2,37%, problémás 5,41–52,28%. "
         "5% felett a stop 10%-ra kerül és a spread szerkezetileg széles.")
jsz_min_ar = st.sidebar.number_input(
    "Min. ár ($) — jelöltszűrő", min_value=0.0, max_value=100.0, value=5.0, step=1.0,
    help="Penny stockok kizárása. Kriptóra nem vonatkozik (tört mennyiség).")
jsz_min_atr_pct = st.sidebar.number_input(
    "Min. ATR (az ár %-ában)", min_value=0.0, max_value=2.0,
    value=float(jlt.MIN_ATR_PCT), step=0.05,
    help="Túl csendes papírok kizárása: ha az ATR kicsi, a stop (2×ATR) nagyon közel "
         "kerül az árhoz. Mérés (141 valós kötés, 15 perces gyertya): 0,45% alatt "
         "45 kötés átlaga −0,28R mindkét félévben, felette +0,08R. Ígéretes, de NEM "
         "bizonyított (p = 0,009 egy tesztben, ~20 összevetésből). A kiszűrt jel a "
         "naplóba kerül. 0 = kikapcsolva. Órás gyertyán a küszöb nincs kalibrálva. "
         "Kriptóra nem vonatkozik.")

# --- VALÓS IDEJŰ MEGBÍZÁS-STREAM ---
# A Streamlit minden interakciónál újrafuttatja a scriptet, de a stream
# háttérszálon fut és az indítás idempotens — így csak egyszer indul el.
stream_be = st.sidebar.toggle(
    "Valós idejű megbízás-stream", value=True,
    help="WebSocket kapcsolat: a bróker AZONNAL szól a kitöltésekről. Ez szünteti "
         "meg a 'megbízás bement, de a pozíció még nem látszik' versenyhelyzetet.")
def _stop_ujrahorgonyzas(symbol, uj_stop):
    """A bróker-oldali stop áthelyezése a TÉNYLEGES fill-árhoz igazított szintre.

    A stream hívja, amikor egy belépés teljesült (lásd trade_stream._belepes_fill).
    Működik a bracket stop-lábára és a kriptó külön stop megbízására is — mindkettőt
    a `keres_stop_megbizast` találja meg.
    """
    try:
        stop_megbizas = keres_stop_megbizast(symbol)
        if stop_megbizas is None:
            # Nincs mit módosítani: a stop-pótló őr a következő körben úgyis
            # a MENTETT (már újrahorgonyzott) szintre teszi ki.
            return False, "nincs élő stop megbízás — a pótló őr fogja kitenni"
        uj = tickre_kerekit(float(uj_stop), crypto=cr.is_crypto(symbol))
        trading_client.replace_order_by_id(
            stop_megbizas.id, ReplaceOrderRequest(stop_price=uj))
        log_decision("A", symbol, uj, "STOP-ÚJRAHORGONYZÁS", 0, uj, None,
                     vegrehajtva=True,
                     megjegyzes="a stop a tényleges fill-árhoz igazítva "
                                "(a tervezett kockázat visszaállítása)")
        return True, f"stop -> {uj}"
    except Exception as e:
        return False, str(e)[:120]


tstream.set_stop_modosito(_stop_ujrahorgonyzas)

if stream_be:
    tstream.indit(paper=True)
_sallapot = tstream.allapot()
if stream_be:
    if _sallapot["csatlakozva"]:
        st.sidebar.success(f"📡 Stream él · {_sallapot['esemenyek']} esemény")
    elif _sallapot["fut"]:
        st.sidebar.info("📡 Stream csatlakozik…"
                        + (f" ({_sallapot['utolso_hiba'][:60]})" if _sallapot["utolso_hiba"] else ""))
elo_trailing = st.sidebar.toggle("Saját trailing stop + breakeven", value=True,
                                 help="Ciklusonként utánahúzza a stopot a nyitott pozíciókon — "
                                      "ez teszi az éles futást azonossá a backtesttel.")
trail_atr = st.sidebar.number_input("Trailing ATR szorzó", min_value=0.0, value=3.0, step=0.5,
                                    help="0 = csak breakeven, nincs követés.")
breakeven_be = st.sidebar.toggle("Breakeven +1R-nél", value=True,
                                 help="1R nyereségnél a stop a belépési árra ugrik — a nyerőből ne legyen vesztő.")

# --- DAYTRADE BEÁLLÍTÁSOK ---
st.sidebar.divider()
st.sidebar.subheader("☀️ Daytrade mód")
timeframe_nev = st.sidebar.selectbox("Gyertya idősík", options=["1 óra", "15 perc"],
                                     help="Daytradinghez a 15 perces a tipikus.")
session_szuro = st.sidebar.toggle("Kereskedési idő-szűrő (NY 10:00–14:00)", value=True,
                                  help="A nyitás utáni zajos fél órában és 14:00 NY után nincs új belépés (a nyitott pozíciók kezelése nem változik).")
napvegi_zaras = st.sidebar.toggle("Napvégi zárás (minden pozíció)", value=True,
                                  help="Daytrade botnál kötelező: a nyitási gap átugorhatja a stopot, "
                                       "mert az csak nyitás után aktiválódik újra.")
overnight_tartas = st.sidebar.toggle("…de az erős NYERŐT tartsd overnight (swing)", value=False,
                                     help="BE: az EOD-nál a jól nyerő (≥ min R), earnings-mentes RÉSZVÉNY-pozíciókat "
                                          "NEM zárja, hanem overnight tartja (bróker-stoppal). FIGYELEM: GAP-KOCKÁZAT, "
                                          "és ez NEM visszamért üzemmód. Alapból KI.")
overnight_min_r = st.sidebar.number_input("Overnight: min. nyereség (R)", min_value=0.0, value=1.0, step=0.5)
overnight_max_napok = st.sidebar.number_input("Overnight: max tartási nap", min_value=1, value=3)
overnight_max_db = st.sidebar.number_input("Overnight: max párhuzamos tartott pozíció", min_value=1, value=1)
# A ZÁRÁSI ABLAK SZÉLESSÉGE — 2026-09-16 tanulsága.
# Az alapérték 10 perc volt, vagyis a napvégi zárásnak EGYETLEN 10 perces ablaka
# volt, hogy lefusson. Ha az a tíz perc bármiért kimaradt (böngészőfül, újraindítás,
# elhúzódó LLM-ciklus, hálózati szünet), nem volt második esély — és nem is szólt
# senki. Aznap egy MSTR short így ragadt éjszakára:
#     tervezett kockázat  $527  (a tőke 1%-a, stop 127,35)
#     valós veszteség   $1 263  — a nyitás 130,90-en gapelt át a stopon
#     a gap ára           $736  (2,8x ATR csúszás)
# Egyetlen elmulasztott ablak többe került, mint az azt megelőző hét teljes nyeresége.
# A szélesebb ablak olcsó: legfeljebb pár perccel korábban zárunk.
zaras_elott_perc = st.sidebar.number_input(
    "Zárás a piaczárás előtt (perc)", min_value=1, max_value=120, value=25,
    help="Ennyivel a tőzsdezárás előtt zárja a pozíciókat. Az ablakon belül minden "
         "ciklus újrapróbálja, amíg van nyitott pozíció. Szűk ablaknál egyetlen "
         "kihagyott ciklus éjszakára ragadt pozíciót jelent (2026-09-16: −$1 263).")
ido_kilepes_perc = st.sidebar.number_input("Időalapú kilépés (perc, 0 = ki)", min_value=0, value=0,
                                           help="Ha a pozíció ennyi ideje áll és nem ért el se stopot, "
                                                "se célt, lezárjuk. A backtest --max-bars megfelelője.")
# --- NAPI LIMITEK: automatikusan a trade-enkénti kockázatból ---
auto_napi_limit = st.sidebar.toggle(
    "Automatikus napi limitek", value=True,
    help="A limitek a trade-enkénti kockázatból számolódnak, így nem lehet a napi "
         "limit kisebb egyetlen trade kockázatánál (ez volt a 2026-07-20-i hiba).")
if auto_napi_limit:
    veszteseg_szorzo = st.sidebar.slider("Napi veszteséglimit (× trade-kockázat)",
                                         min_value=1.0, max_value=6.0, value=3.0, step=0.5)
    cel_szorzo = st.sidebar.slider("Napi profitcél (× trade-kockázat)",
                                   min_value=1.0, max_value=10.0, value=4.0, step=0.5)
    napi_limit_hely = st.sidebar.empty()   # a számított értékek ide kerülnek
    napi_cel = napi_max_veszteseg = 0      # a portfólió ismeretében frissül lentebb
else:
    napi_cel = st.sidebar.number_input("Napi profitcél ($) — elérve leáll mára", min_value=0, value=200,
                                       help="0 = kikapcsolva. Elérésekor aznap nincs több belépés.")
    napi_max_veszteseg = st.sidebar.number_input("Napi max veszteség ($) — elérve leáll mára",
                                                 min_value=0, value=300,
                                                 help="0 = kikapcsolva. A legfontosabb védelem. "
                                                      "Legyen NAGYOBB egy trade kockázatánál!")
    napi_limit_hely = None

# --- NAPI PROFIT-VÉDŐ (trailing give-back stop a napi eredményre) ---
profit_vedelem_be = st.sidebar.toggle(
    "Napi profit-védő (trailing)", value=True,
    help="Ha a nap eredménye elér egy csúcsot, majd visszaesik a csúcs egy hányada alá, "
         "a bot ZÁRJA a pozíciókat és leállítja a napot — bezsebeli a nyereség javát. "
         "A 2026-07-24-i +$498->-$90 visszaesésre válasz.")
profit_auto_szint = st.sidebar.toggle(
    "Aktiválási szint automatikusan a tőkéből", value=True,
    help="BE (ajánlott): a szint a TRADE-KOCKÁZATBÓL számolódik induláskor, így a "
         "tőkével együtt skálázódik. KI: fix dollárérték. "
         "MIÉRT: a fix $150 egy $100k számlán már 0,15% — zajszint, ezért a védő "
         "egy 15 perces nyertest is levághat (2026-08-17: +$181 csúcs -> +$89 zárás).")
profit_aktivalas_szorzo = st.sidebar.slider(
    "…a trade-kockázat hányszorosánál élesedjen", min_value=0.25, max_value=3.0,
    value=1.0, step=0.25,
    help="1,0 = egy teljes trade-kockázatnyi (1R) nyereség felett élesedik a védelem. "
         "Kisebb érték = korábban véd (de gyakrabban zár), nagyobb = később.")
profit_aktivalas_fix = st.sidebar.number_input(
    "Fix aktiválási szint ($) — ha az automatikus KI", min_value=0, value=150,
    help="Csak akkor számít, ha az automatikus szint ki van kapcsolva.")
profit_aktivalas_hely = st.sidebar.empty()   # a számított érték ide kerül (portfólió után)
profit_aktivalas = profit_aktivalas_fix      # ideiglenes; lentebb felülíródik, ha auto
profit_megtart_pct = st.sidebar.slider(
    "A napi csúcs megtartandó hányada (%)", min_value=10, max_value=90, value=50,
    help="50% = ha a nyereség a napi csúcs fele alá esik, kiszáll. Nagyobb % = szorosabb.")
profit_folytatas = st.sidebar.toggle(
    "…de a nap menjen tovább (folytatás mód)", value=True,
    help="BE: a profit-védő kioldásakor ZÁRJA a pozíciókat és a napi csúcsot a mostani "
         "szintre állítja (újraélesít), DE a nap FOLYTATÓDIK — jöhet új 6/6 belépés. "
         "KI: a klasszikus viselkedés (zárás + teljes napi leállás).")

earnings_blackout = st.sidebar.toggle("Earnings-blackout (esemény körül nem lép be)", value=True,
                                      help="Finnhub kulcs kell hozzá. Az esemény-gap a legnagyobb egyedi veszteségforrás.")
blackout_orak = st.sidebar.number_input("Blackout az esemény előtt (óra)", min_value=1, value=24)

# --- MAKRÓ REZSIM (FRED) ---
st.sidebar.divider()
st.sidebar.subheader("🌍 Piaci rezsim (FRED)")
rezsim = get_macro_rezsim()
if rezsim["elerheto"]:
    st.sidebar.metric(f"Rezsim: {rezsim['rezsim']}", f"VIX {rezsim['vix']:.1f}",
                      f"kockázati szorzó: {rezsim['kockazat_szorzo']}×")
    if rezsim["hozamgorbe"] is not None:
        st.sidebar.caption(f"Hozamgörbe (10Y-2Y): {rezsim['hozamgorbe']:+.2f}%")
    if rezsim["figyelmeztetes"]:
        st.sidebar.warning(rezsim["figyelmeztetes"])
    if rezsim["kockazat_szorzo"] == 0:
        st.sidebar.error("PÁNIK rezsim — a bot nem nyit új pozíciót.")
else:
    st.sidebar.caption("Nincs FRED kulcs — rezsim-szűrő inaktív (a bot normálisan fut).")

with st.sidebar.expander("💰 Tőke-kalkulátor a napi célhoz"):
    kalk_cel = st.number_input("Kívánt napi profit ($)", min_value=1, value=int(napi_cel) or 50)
    kalk = toke_szukseglet(kalk_cel, trades_per_day=2, win_rate=0.45, rr=2.0, risk_pct=risk_pct)
    if kalk:
        st.write(f"**Elméleti minimum:** ${kalk['elmeleti_minimum']:,.0f}")
        st.write(f"**Ajánlott tőke (4× puffer):** ${kalk['ajanlott_toke']:,.0f}")
        st.write(f"**PDT-minimum (korlátlan daytrade):** ${kalk['pdt_minimum']:,.0f}")
        st.caption(f"Modell: 2 trade/nap, 45% találat, 1:2 RR, {risk_pct}% kockázat/trade "
                   f"→ várható {kalk['napi_hozam_pct']:.2f}%/nap. Ez modellszámítás a backtest-"
                   "feltevésekből, nem garancia!")

# --- KÉT KÜLÖN ÜTEM ---
# A pozíció-figyelés (ár, P/L, trailing stop, napvégi zárás) GYORS és olcsó.
# Az elemzés (LLM-hívások termékenként) LASSÚ és drága — ezt ritkábban futtatjuk.
# Így az árfolyamváltozást másodpercek alatt látod, de nem spammeljük az LLM-et.
if auto_refresh:
    _most = time.time()
    _utolso = st.session_state.get("utolso_elemzes", 0)
    elemzes_esedekes = (_most - _utolso) >= refresh_interval
    if elemzes_esedekes:
        st.session_state["utolso_elemzes"] = _most
    hatra_elemzesig = max(0, refresh_interval - (_most - _utolso))

    # Az elemzés ADAGOKBAN fut (lásd lentebb): minden futás rövid, és a következő
    # adagot azonnali st.rerun() indítja — nem az időzítő. Amíg ciklus van
    # folyamatban, hosszú időzítőt adunk PUSZTA BIZTONSÁGI HÁLÓNAK, hogy ne
    # szakítsa félbe az éppen futó adagot.
    _ciklus_fut = bool(st.session_state.get("ciklus_sor"))
    st_autorefresh(interval=(180 if _ciklus_fut else pozicio_frissites) * 1000, key="bot_loop")
else:
    elemzes_esedekes, hatra_elemzesig = False, 0

try:
    portfolio_val, buying_power, last_equity = get_account_status()
    napi_pnl = portfolio_val - last_equity if last_equity > 0 else 0.0
    szamla_ok = portfolio_val > 0
    st.sidebar.metric("Portfólió Értéke", f"${portfolio_val:,.2f}", f"{napi_pnl:+,.2f} $ ma")
except Exception as _e:
    # FONTOS: a 0 itt "NEM TUDOM", nem "nulla dollár". A profit-védő enélkül azt látná,
    # hogy a napi nyereség hirtelen 0-ra esett, és minden pozíciót zárna.
    portfolio_val, buying_power, last_equity, napi_pnl = 0.0, 0.0, 0.0, 0.0
    szamla_ok = False
    st.sidebar.warning("⚠️ A számla most nem kérdezhető le — nincs új belépés, és a "
                       "profit-védő szünetel. A bróker-oldali stopok élnek.")
    log_error("SZAMLA", f"számla-lekérdezés sikertelen: {_e}")

# --- PIAC ÁLLAPOTA (valós óra, nem a gyertya időbélyege) ---
piac = get_piac_allapot()
if piac["elerheto"]:
    if piac["nyitva"]:
        st.sidebar.success(f"🟢 Piac NYITVA (zárás: {piac['kovetkezo_zaras']:%H:%M})")
    else:
        st.sidebar.info(f"🔴 Piac ZÁRVA (nyitás: {piac['kovetkezo_nyitas']:%m-%d %H:%M})")
else:
    st.sidebar.caption("Piaci óra nem elérhető.")


# ======================================================================
#  IDŐSÁV — New York-i idő és a kereskedésből hátralévő idő
# ======================================================================
def _ido_str(perc):
    """Percből olvasható 'X ó Y p' formátum."""
    if perc is None or perc < 0:
        return "—"
    o, p = divmod(int(perc), 60)
    return f"{o} ó {p} p" if o else f"{p} p"


_ny = pd.Timestamp.now(tz=NY_TZ)
_bp = pd.Timestamp.now(tz="Europe/Budapest")

# A BELÉPÉSI ablak vége (a session-szűrő szerint), NY idő 14:00 (strategy.UTOLSO_BELEPES)
_ablak_kezd = _ny.normalize() + pd.Timedelta(hours=10)
_ablak_veg = _ny.normalize() + pd.Timedelta(hours=14)
_ablakban = session_ok(_ny)
_ablak_hatra = (_ablak_veg - _ny).total_seconds() / 60 if _ny < _ablak_veg else None
_ablak_kezdesig = (_ablak_kezd - _ny).total_seconds() / 60 if _ny < _ablak_kezd else None

# Piaczárásig hátralévő idő az Alpaca órájából
_zarasig = None
if piac.get("elerheto") and piac.get("nyitva") and piac.get("kovetkezo_zaras") is not None:
    _z = pd.Timestamp(piac["kovetkezo_zaras"])
    if _z.tzinfo is None:
        _z = _z.tz_localize("UTC")
    _zarasig = (_z - pd.Timestamp.now(tz="UTC")).total_seconds() / 60

i1, i2, i3, i4 = st.columns(4)
i1.metric("🗽 New York", f"{_ny:%H:%M:%S}", f"{_ny:%Y-%m-%d, %a}", delta_color="off")
i2.metric("🇭🇺 Budapest", f"{_bp:%H:%M:%S}", f"UTC{_bp:%z}"[:-2], delta_color="off")

if piac.get("nyitva"):
    i3.metric("🟢 Piac zárásig", _ido_str(_zarasig), f"zárás {_ny.normalize() + pd.Timedelta(hours=16):%H:%M} NY",
              delta_color="off")
else:
    kov = piac.get("kovetkezo_nyitas")
    i3.metric("🔴 Piac zárva", "—",
              f"nyitás {pd.Timestamp(kov):%m-%d %H:%M}" if kov is not None else "", delta_color="off")

if _ablakban:
    i4.metric("⏳ Belépési ablakból", _ido_str(_ablak_hatra), "10:00–14:00 NY", delta_color="off")
elif _ablak_kezdesig is not None:
    i4.metric("⏳ Ablak nyitásig", _ido_str(_ablak_kezdesig), "10:00 NY-kor indul", delta_color="off")
else:
    i4.metric("⏳ Belépési ablak", "lezárt", "ma már nincs új belépés", delta_color="off")

# Napvégi zárás időpontja
if napvegi_zaras and _zarasig is not None:
    _eod = _zarasig - zaras_elott_perc
    if _eod > 0:
        st.caption(f"🌙 Napvégi zárás **{_ido_str(_eod)}** múlva "
                   f"(a piaczárás előtt {zaras_elott_perc} perccel) · "
                   f"⏳ belépési ablak: {_ido_str(_ablak_hatra) if _ablakban else 'lezárt'}")
    else:
        st.caption("🌙 Napvégi zárási sávban vagyunk — a bot zárja a pozíciókat.")
st.divider()

# --- MARGIN / VÁSÁRLÓERŐ FIGYELÉS ---
# A PDT-szabályt (25 000 USD minimum + 3 daytrade/5 nap) a FINRA 2026. június 4-én
# VISSZAVONTA; helyette valós idejű intraday margin-keret van. Ezért a régi
# PDT-blokkolás megszűnt. Helyette azt figyeljük, ami most számít: van-e elég
# vásárlóerő, illetve a margin-számla 2 000 USD-s minimuma.
pdt_blokk = False   # megtartva a guard-lánc kompatibilitása miatt
if 0 < portfolio_val < 2_000:
    st.sidebar.warning(f"⚠️ Az egyenleg (${portfolio_val:,.0f}) a margin-számla "
                       "$2 000-es minimuma alatt van.")
if portfolio_val > 0 and buying_power <= 0:
    st.sidebar.error("Nincs szabad vásárlóerő — nem nyitható új pozíció.")

# --- AUTOMATIKUS NAPI LIMITEK a tényleges portfólióból ---
if auto_napi_limit:
    _lim = napi_limitek(portfolio_val, risk_pct, veszteseg_szorzo, cel_szorzo)
    napi_cel = _lim["napi_cel"]
    napi_max_veszteseg = _lim["napi_max_veszteseg"]
    if napi_limit_hely is not None:
        napi_limit_hely.info(
            f"**Számított napi limitek**\n\n"
            f"Trade-kockázat: **${_lim['trade_kockazat']:,.0f}** ({risk_pct}%)\n\n"
            f"🎯 Profitcél: **${napi_cel:,.0f}** ({_lim['cel_pct_tokebol']:.1f}% a tőkéből)\n\n"
            f"🛑 Veszteséglimit: **${napi_max_veszteseg:,.0f}** "
            f"({_lim['veszteseg_pct_tokebol']:.1f}% a tőkéből)")

# --- A PROFIT-VÉDŐ AKTIVÁLÁSI SZINTJE a tényleges portfólióból ---
# MIÉRT: fix dollárértékkel a védelem a tőkétől függően teljesen mást jelent.
# $100k-n a $150 mindössze 0,15% — zajszint, ezért egy 15 perces nyertes pozíciót
# is levághat (2026-08-17: +$181 csúcs -> +$89 zárás, 15 perc után).
# A trade-kockázatból (1R) számolva a védelem a tőkével EGYÜTT skálázódik.
if profit_auto_szint and portfolio_val > 0:
    _trade_kockazat = portfolio_val * (risk_pct / 100.0)
    profit_aktivalas = round(_trade_kockazat * profit_aktivalas_szorzo, 2)
    profit_aktivalas_hely.info(
        f"**Profit-védő (automatikus)**\n\n"
        f"1R trade-kockázat: **${_trade_kockazat:,.0f}**\n\n"
        f"🛡️ Élesedik: **${profit_aktivalas:,.0f}** felett "
        f"({profit_aktivalas_szorzo:g}×R = a tőke {profit_aktivalas/portfolio_val*100:.2f}%-a)\n\n"
        f"Kiszállás, ha a napi csúcs **{profit_megtart_pct}%-a** alá esik.")
elif profit_auto_szint:
    profit_aktivalas_hely.warning("A portfólió értéke még nem ismert — "
                                  f"átmenetileg a fix ${profit_aktivalas_fix} érvényes.")

# --- NAPI GOVERNOR: profitcél / veszteséglimit ellenőrzése ---
# NAPI CSÚCS-EREDMÉNY követése (a profit-védő trailinghez). A session_state
# őrzi a nap folyamán; napváltáskor nullázódik.
_ma_datum = pd.Timestamp.now().date()
if st.session_state.get("napi_csucs_datum") != _ma_datum:
    st.session_state["napi_csucs_datum"] = _ma_datum
    st.session_state["napi_csucs_pnl"] = napi_pnl
    st.session_state["profit_vedelem_kilepett"] = False
st.session_state["napi_csucs_pnl"] = max(st.session_state.get("napi_csucs_pnl", napi_pnl), napi_pnl)
napi_csucs_pnl = st.session_state["napi_csucs_pnl"]

napi_stop, napi_stop_ok = False, ""
profit_vedelem_zarni = False        # ha most csúszott át, a pozíciókezelő zárja a pozíciókat
if napi_cel > 0 and napi_pnl >= napi_cel:
    napi_stop, napi_stop_ok = True, f"Napi profitcél elérve (+${napi_pnl:,.2f}) — ma nincs több belépés. 🎯"
elif napi_max_veszteseg > 0 and napi_pnl <= -napi_max_veszteseg:
    napi_stop, napi_stop_ok = True, f"Napi veszteséglimit elérve (-${-napi_pnl:,.2f}) — ma nincs több belépés. 🛑"
elif profit_vedelem_be and szamla_ok:
    _kiszall, _kuszob = profit_vedelem_stop(napi_pnl, napi_csucs_pnl,
                                            profit_aktivalas, profit_megtart_pct)
    if _kiszall and not st.session_state.get("profit_vedelem_kilepett"):
        profit_vedelem_zarni = True                       # a pozíciókezelő zárja a nyitottakat
        if profit_folytatas:
            # ZÁR + ÚJRAÉLESÍT: a napi csúcs a mostani szintre áll, a nap MEGY tovább.
            # Az újraélesítés akadályozza meg, hogy minden körben újra kioldjon (churn).
            napi_stop_ok = (f"🛡️ Profit-védő: a napi csúcs (+${napi_csucs_pnl:,.0f}) "
                            f"{profit_megtart_pct}%-a (${_kuszob:,.0f}) alá esett (most +${napi_pnl:,.0f}) "
                            f"— pozíciók zárva, a kereskedés FOLYTATÓDIK.")
            st.session_state["napi_csucs_pnl"] = napi_pnl   # csúcs újraélesítés a mostani szintre
            # FONTOS: NEM állítjuk a napi_stop-ot és NEM a 'kilepett'-et -> később újra élesedhet
        else:
            napi_stop = True
            napi_stop_ok = (f"🛡️ Profit-védő stop: a napi csúcs (+${napi_csucs_pnl:,.0f}) "
                            f"{profit_megtart_pct}%-a (${_kuszob:,.0f}) alá esett a nyereség "
                            f"(most +${napi_pnl:,.0f}) — kiszállás és leállás mára.")
if napi_stop:
    st.sidebar.error(napi_stop_ok)
    # csak egyszer értesítünk naponta (a session_state őrzi)
    if st.session_state.get("napi_limit_ertesitve") != pd.Timestamp.now().date():
        st.session_state["napi_limit_ertesitve"] = pd.Timestamp.now().date()
        notif.napi_limit(napi_stop_ok)

g1, g2 = st.columns([3, 1])
run_trigger = g1.button("▶️ Kézi Elemzés Indítása", type="primary")
if g2.button("🔄 Pozíciók frissítése"):
    st.rerun()

# ======================================================================
#  POZÍCIÓKEZELÉS — MINDEN gyors cikluson lefut (nem várja meg az elemzést).
#  Így az árfolyam, a P/L, a trailing stop és a napvégi zárás naprakész.
# ======================================================================
if True:
    aktualis_poziciok = get_nyitott_poziciok()
    # SZÍVDOBBANÁS: a watchdog innen tudja, hogy a bot él és elérte a brókert.
    # Minden gyors cikluson lefut, tehát friss marad, amíg a bot dolgozik.
    heartbeat.ir(portfolio_ertek=portfolio_val, nyitott_poziciok=len(aktualis_poziciok),
                 broker_ok=szamla_ok and not aktualis_poziciok.hiba,
                 piac_nyitva=bool(piac.get("nyitva")))
    if aktualis_poziciok.hiba:
        # Ismeretlen állapotnál NEM takarítunk: a valódi pozíciók ATR-je és stopja veszne el.
        st.warning("⚠️ A nyitott pozíciók most nem kérdezhetők le — a bot vár a következő körig.")
    else:
        pstate.tisztitas(set(aktualis_poziciok.keys()))  # lezárt pozíciók állapotának takarítása
    # REST-REKONCILIÁCIÓ: a stream által (pl. zombi-kapcsolat miatt) kihagyott
    # kilépések pótlása a naplóban + értesítés + kényszerített újracsatlakozás. Throttle-olt.
    if stream_be and not aktualis_poziciok.hiba:
        try:
            _rekon_potolt = rekon.ellenoriz(trading_client, aktualis_poziciok, paper=True)
            if _rekon_potolt:
                st.warning(f"🔧 Rekonciláció: {_rekon_potolt} kihagyott megbízás-esemény "
                           "pótolva a brókertől (a stream újracsatlakozott).")
        except Exception as _e:
            log_error("REKONCILIACIO", _e)
    # NEM TELJESÜLT BELÉPŐK: ami belepo_max_var mp alatt semmit nem teljesült, törlődik
    # (stop- és cél-lábbal együtt). Valós eset: 2026-10-21 MSTR — a függő belépő
    # másnap, a bot leállása alatt teljesült. Bróker-oldali lista alapján dolgozik,
    # tehát újraindítás után is megtalálja a régi, ottfelejtett megbízást.
    try:
        for _t in ex.elavult_belepok_torlese(
                trading_client, belepo_max_var,
                ok=f"{belepo_max_var} mp alatt nem teljesült", forras="app",
                min_kozott_mp=15, kulcs="idokorlat"):
            st.warning(f"❎ **{_t['symbol']}** — a belépő {belepo_max_var} mp alatt nem "
                       f"teljesült, törölve (stop- és cél-lábbal együtt).")
            notif.ertesit(f"❎ Belépő törölve: {_t['symbol']}",
                          f"A limit-belépő {belepo_max_var} mp alatt nem teljesült — "
                          "nem jött létre pozíció.")
    except Exception as _e:
        log_error("BELEPO-TORLES", _e)
    # Hiányzó állapot pótlása a brókertől (különben nincs stop-kijelzés és trailing)
    _potolt = allapot_helyreallitas(aktualis_poziciok)
    if _potolt:
        st.info(f"🔧 Pozíció-állapot helyreállítva a brókertől: {', '.join(_potolt)}")

    # --- ÉLŐ STOP-KARBANTARTÁS ---
    if elo_trailing and aktualis_poziciok:
        frissitesek, kihagyasok, potlasok = karbantart_stopokat(
            aktualis_poziciok, trail_atr, breakeven_be, sl_atr)
        for sym, regi, uj in frissitesek:
            st.success(f"🔒 {sym}: stop feljebb húzva {regi} → **{uj}**")
            log_decision("A", sym, uj, "STOP-MÓDOSÍTÁS", 0, uj, None,
                         vegrehajtva=True, megjegyzes=f"trailing: {regi} → {uj}")
        for sym, uzenet in potlasok:
            st.warning(f"🛡️ **{sym}** — hiányzó stop PÓTOLVA: {uzenet}")
        # A kihagyás oka is látszik — némán nem múlhat el a stop-védelem
        for sym, indok in kihagyasok:
            (st.error if "VÉDTELEN" in indok else
             st.warning if "⚠️" in indok or "hiba" in indok else st.caption)(
                f"🔓 {sym} — a stop nem mozdult: {indok}")
    # --- PROFIT-VÉDŐ KISZÁLLÁS: a napi csúcs alá esett a nyereség ---
    # Zárja az ÖSSZES pozíciót (kriptót is), és a napi_stop miatt ma nincs több
    # belépés. Csak egyszer fut le (a flag a session_state-ben).
    if profit_vedelem_zarni and aktualis_poziciok:
        st.warning(napi_stop_ok)
        for sym in list(aktualis_poziciok.keys()):
            try:
                zar_poziciot(sym, ok="profit-védő kiszállás")
                st.success(f"🛡️ {sym} lezárva (profit-védő)")
            except Exception as e:
                st.error(f"❌ {sym} zárása sikertelen: {e}")
                log_error(sym, f"Profit-védő zárás hiba: {e}")
        # HALT módban lezárjuk a napot (nincs újbóli élesedés); FOLYTATÁS módban NEM,
        # hogy a csúcs-újraélesítés után később ismét védhessen.
        if not profit_folytatas:
            st.session_state["profit_vedelem_kilepett"] = True
        aktualis_poziciok = get_nyitott_poziciok()
        if st.session_state.get("napi_limit_ertesitve") != pd.Timestamp.now().date():
            st.session_state["napi_limit_ertesitve"] = pd.Timestamp.now().date()
            notif.napi_limit(napi_stop_ok)

    # --- NAPVÉGI ZÁRÁS: minden pozíció zárása a piaczárás előtt ---
    eod_esedekes, hatra_perc, eod_forras = napvegi_zaras_esedekes(piac, zaras_elott_perc)

    # HANGOS JELZÉS, ha tartalékból dolgozunk. A 2026-09-16-i tanulság: a napvégi
    # zárás elmaradása NÉMA volt, és egy MSTR short átragadt éjszakára. Ha a bróker
    # naptára nem elérhető, azt tudni kell — akkor is, ha a becslés végül helyes.
    if eod_forras == "helyi_ora" and aktualis_poziciok:
        _uz = (f"a bróker naptára NEM elérhető — a napvégi zárás a HELYI órából "
               f"becsülve ({hatra_perc:.0f} perc a feltételezett zárásig), "
               f"{len(aktualis_poziciok)} nyitott pozíció")
        st.error(f"⚠️ **{_uz}**")
        log_error("NAPVÉGI-ZÁRÁS", _uz)
        if st.session_state.get("eod_tartalek_ertesitve") != pd.Timestamp.now().date():
            st.session_state["eod_tartalek_ertesitve"] = pd.Timestamp.now().date()
            notif.hiba("NAPVÉGI-ZÁRÁS", _uz)

    # FÜGGŐ BELÉPŐK a zárási ablakban: éjszakára egy sem maradhat — pozíció nélkül is
    # (a 10-21-i MSTR-belépő mögött nem volt pozíció, ezért a zárás nem nyúlt hozzá).
    if napvegi_zaras and eod_esedekes:
        try:
            for _t in ex.elavult_belepok_torlese(trading_client, 0,
                                                 ok="napvégi takarítás", forras="app",
                                                 min_kozott_mp=15, kulcs="napveg"):
                st.warning(f"🌙 **{_t['symbol']}** — függő belépő törölve (napvégi takarítás).")
        except Exception as _e:
            log_error("BELEPO-TORLES", _e)

    if napvegi_zaras and eod_esedekes and aktualis_poziciok:
        st.error(f"🌙 **NAPVÉGI ZÁRÁS** — {hatra_perc:.0f} perc a piaczárásig "
                 f"({eod_forras}), {len(aktualis_poziciok)} pozíció zárása...")
        _held = 0
        for sym, p in list(aktualis_poziciok.items()):
            if cr.is_crypto(sym):
                continue          # kriptó 24/7 — nincs napvégi zárás
            # OVERNIGHT (swing): az erős nyerőt (max_db-ig) bent hagyjuk, a többit zárjuk
            if overnight_tartas and _held < overnight_max_db:
                _al = pstate.betolt(sym)
                _r1 = sl_atr * (_al.get("entry_atr") or 0.0) * abs(float(p.qty)) if _al else 0.0
                _nyr = (float(p.unrealized_pl) / _r1) if _r1 > 0 else 0.0
                _napok = 0
                if _al and _al.get("belepes_ido"):
                    try:
                        _napok = (pd.Timestamp.now().date() - pd.Timestamp(_al["belepes_ido"]).date()).days
                    except Exception:
                        _napok = 0
                try:
                    # fail-closed: ha a gyorsjelentés-adat nem elérhető, nem tartjuk bent
                    _earn = earnings_blackout_dontes(sym, pd.Timestamp.now(tz="UTC"), 48)[0]
                except Exception:
                    _earn = True
                _tart, _indok = tarthato_overnight(_nyr, _earn, _napok,
                                                   min_nyereseg_r=overnight_min_r,
                                                   max_napok=overnight_max_napok)
                if _tart:
                    _held += 1
                    st.info(f"🌙 **{sym}** overnight TARTVA — {_indok}")
                    continue
            try:
                zar_poziciot(sym, ok="napvégi zárás")
                st.success(f"🌙 {sym} lezárva (napvégi zárás)")
            except Exception as e:
                st.error(f"❌ {sym} zárása sikertelen: {e}")
                log_error(sym, f"Napvégi zárás hiba: {e}")
        aktualis_poziciok = get_nyitott_poziciok()
    elif napvegi_zaras and hatra_perc is not None and hatra_perc <= zaras_elott_perc * 3:
        st.info(f"🌙 Napvégi zárás {max(0, hatra_perc - zaras_elott_perc):.0f} perc múlva.")

    # ══════════════════════════════════════════════════════════════════════
    # ELMULASZTOTT NAPVÉGI ZÁRÁS — a piac BEZÁRT, és maradt részvény-pozíció
    # ══════════════════════════════════════════════════════════════════════
    # A VALÓS ESET (2026-09-16 -> 09-17): az MSTR short 21:05-kor nyílt, a napvégi
    # zárás nem futott le rá, és a pozíció átragadt éjszakára. Másnap a NYITÁS
    # gapelt át a stopon:
    #     belépés 124,80 · stop 127,35 · tényleges fill 130,90 (2,8x ATR csúszás)
    #     tervezett kockázat $527  ->  valós veszteség $1 263 (a terv 2,4-szerese)
    # A stop nem hibázott: a stop megbízás csak akkor aktiválódik, ha a piac eléri a
    # szintet, és nyitáskor már 130,90 volt az első kereskedhető ár.
    #
    # MIÉRT NEM VOLT ERRE ŐR: a `felugyelo.py` csak akkor nézi az őrizetlen
    # pozíciókat, ha a BOT ÁLL. Ha a bot FUT, de elmulasztotta a zárást, eddig
    # SENKI nem szólt. Pedig ez a rosszabb eset: azt hiszed, minden rendben.
    _zart_piac = bool(piac.get("elerheto")) and not piac.get("nyitva")
    _bent_ragadt = [s for s in aktualis_poziciok if not cr.is_crypto(s)]
    if _zart_piac and _bent_ragadt:
        _reszletek = []
        for _s in _bent_ragadt:
            _al = pstate.betolt(_s) or {}
            _st = _al.get("stop")
            _reszletek.append(f"{_s} ({_al.get('oldal', '?')}, stop {_st if _st else 'NINCS'})")
        _uz = (f"A PIAC BEZÁRT, de {len(_bent_ragadt)} részvény-pozíció NYITVA maradt: "
               f"{', '.join(_reszletek)}. A napvégi zárás elmaradt — innentől CSAK a "
               f"bróker-oldali GTC stop véd, azt viszont a nyitási gap ÁTUGORHATJA "
               f"(2026-09-16: a tervezett $527 helyett $1 263 lett a veszteség).")
        st.error(f"🌙🚨 **ELMULASZTOTT NAPVÉGI ZÁRÁS** — {_uz}")
        if st.session_state.get("eod_elmulasztva_ertesitve") != pd.Timestamp.now().date():
            st.session_state["eod_elmulasztva_ertesitve"] = pd.Timestamp.now().date()
            log_error("NAPVÉGI-ZÁRÁS", _uz, throttle=False)
            notif.hiba("ELMULASZTOTT NAPVÉGI ZÁRÁS", _uz)

    # A KAPCSOLÓ KIKAPCSOLVA, MIKÖZBEN NYITOTT POZÍCIÓ VAN a zárási ablakban.
    # 2026-09-16 után nem lehet kérdés, miért maradt nyitva egy pozíció: vagy a
    # naptár hiányzott (fent riasztunk), vagy a kapcsoló volt kikapcsolva — és
    # akkor ezt látni kell, nem utólag a naplóból kitalálni.
    if (not napvegi_zaras) and aktualis_poziciok and eod_esedekes:
        _uz = (f"a napvégi zárás KI van kapcsolva, és {len(aktualis_poziciok)} pozíció "
               f"nyitva van a zárási ablakban — éjszakára ragadhat (gap-kockázat)")
        st.error(f"🌙 **{_uz}**")
        log_error("NAPVÉGI-ZÁRÁS", _uz)

    # --- IDŐALAPÚ KILÉPÉS: túl régóta álló pozíciók zárása ---
    if ido_kilepes_perc and aktualis_poziciok:
        for sym in list(aktualis_poziciok.keys()):
            esedekes, eltelt = ido_alapu_kilepes_esedekes(pstate.betolt(sym), ido_kilepes_perc)
            if esedekes:
                try:
                    zar_poziciot(sym, ok=f"időalapú kilépés ({eltelt:.0f} perc)")
                    st.warning(f"⏱️ {sym} lezárva — {eltelt:.0f} perce nyitva, se stop, se cél.")
                except Exception as e:
                    st.error(f"❌ {sym} időalapú zárása sikertelen: {e}")
                    log_error(sym, f"Időalapú kilépés hiba: {e}")
        aktualis_poziciok = get_nyitott_poziciok()

    # --- NYITOTT POZÍCIÓK — élő ár, P/L, stop-távolság ---
    st.markdown(f"### 📌 Nyitott pozíciók ({len(aktualis_poziciok)})"
                f" · frissítve: {pd.Timestamp.now():%H:%M:%S}")
    if aktualis_poziciok:
        ossz_pl = sum(float(p.unrealized_pl) for p in aktualis_poziciok.values())
        _long = sum(1 for p in aktualis_poziciok.values() if float(p.qty) > 0)
        _short = len(aktualis_poziciok) - _long
        o1, o2 = st.columns([2, 3])
        o1.metric("Nyitott pozíciók összesített P/L", f"${ossz_pl:+,.2f}")
        o2.metric("Irány szerint", f"{_long} LONG · {_short} SHORT",
                  "vétel / eladás", delta_color="off")

        for sym, p in aktualis_poziciok.items():
            allapot = pstate.betolt(sym) or {}
            # FIGYELEM: a változó NEM lehet `pl` — az a pipeline modul neve!
            # (Korábban felülírta, és a következő elemzésnél a pl.Parameterek(...)
            #  hívás 'float object has no attribute Parameterek' hibát dobott.)
            lebego_pl, lebego_pl_pct = float(p.unrealized_pl), float(p.unrealized_plpc) * 100
            ar, belepes = float(p.current_price), float(p.avg_entry_price)
            stop = allapot.get("stop")
            # IRÁNY: a darabszám előjele dönti el (Alpaca: short = negatív qty)
            qty = float(p.qty)
            long_e = qty > 0
            irany_cimke = "🟩 LONG (vétel)" if long_e else "🟥 SHORT (eladás)"
            # Az árváltozás iránya a POZÍCIÓ szempontjából: shortnál az esés a jó
            valtozas = (ar / belepes - 1) * 100 if belepes else 0.0
            javara = valtozas if long_e else -valtozas

            _db = f"{abs(qty):.6f}".rstrip("0").rstrip(".") if cr.is_crypto(sym) else f"{abs(qty):.0f}"
            st.markdown(f"**{sym}** · {irany_cimke} · {_db} db")
            oszlop, gomb = st.columns([6, 1])
            with oszlop:
                c1, c2, c3, c4 = st.columns(4)
                c1.metric("Jelenlegi ár", f"${ar:.2f}",
                          f"{javara:+.2f}% a javadra" if belepes else None)
                c2.metric("Belépés", f"${belepes:.2f}",
                          "vételi ár" if long_e else "eladási ár", delta_color="off")
                c3.metric("Lebegő P/L", f"${lebego_pl:+,.2f}", f"{lebego_pl_pct:+.2f}%")
                if stop and ar:
                    tav = abs(ar - float(stop)) / ar * 100
                    c4.metric("Stop", f"${float(stop):.2f}", f"{tav:.2f}% távolság",
                              delta_color="off")
                else:
                    # Nincs ismert stop — derítsük ki, van-e egyáltalán a brókernél
                    _elo = _osszes_elo_megbizas(sym)
                    _stop_van = any("stop" in str(getattr(o, "order_type", None)
                                                  or getattr(o, "type", "")).lower()
                                    for o in _elo)
                    c4.metric("Stop", "⚠️ nincs" if not _stop_van else "betöltés…")
                    with st.expander(f"🔍 {sym} — miért nincs stop?"):
                        if not _elo:
                            st.error("**Nincs élő megbízás a brókernél ehhez a pozícióhoz.** "
                                     "A pozíció VÉDTELEN — nincs automatikus stop-loss! "
                                     "Zárd le kézzel, vagy adj be stopot az Alpaca felületén.")
                        else:
                            st.write(f"{len(_elo)} élő megbízás:")
                            for o in _elo:
                                st.write(
                                    f"- típus: `{getattr(o, 'order_type', None) or getattr(o, 'type', '?')}` "
                                    f"· státusz: `{getattr(o, 'status', '?')}` "
                                    f"· stop: `{getattr(o, 'stop_price', '—')}` "
                                    f"· limit: `{getattr(o, 'limit_price', '—')}`")
                            if _stop_van:
                                st.info("Van stop a brókernél — az állapot a következő "
                                        "frissítéskor helyreáll.")
            if gomb.button("Zárás", key=f"zar_{sym}", type="secondary"):
                try:
                    zar_poziciot(sym, ok="kézi zárás")
                    st.success(f"✅ {sym} lezárva.")
                    st.rerun()
                except Exception as e:
                    st.error(f"❌ {sym} zárása sikertelen: {e}")
        if auto_refresh:
            st.caption(f"⏱️ Pozíció-frissítés {pozicio_frissites} mp-enként · "
                       f"következő elemzés {hatra_elemzesig:.0f} mp múlva")
    else:
        st.caption("Nincs nyitott pozíció.")

    # --- VALÓS IDEJŰ MEGBÍZÁS-ESEMÉNYEK (WebSocket) ---
    _esemenyek = tstream.utolso_esemenyek(15)
    if _esemenyek:
        with st.expander(f"📡 Megbízás-események élőben ({tstream.allapot()['esemenyek']} összesen)"):
            # Arrow-biztos megjelenítés: a 'qty'/'ar'/'pozicio_qty' oszlopok vegyesek
            # (fill-nél float, egyéb eseménynél üres), ezért stringgé alakítjuk — különben
            # a pyarrow "Expected bytes, got a 'float' object" hibát dob a kirajzoláskor.
            _df = pd.DataFrame(_esemenyek).astype(str)
            st.dataframe(_df, hide_index=True, width="stretch")
    st.divider()

# ======================================================================
#  ELEMZÉSI CIKLUS — csak kézi indításra vagy a lassabb ütem szerint
# ======================================================================
# --- ÚJ CIKLUS INDÍTÁSA (sorba állítjuk a termékeket) ---
if run_trigger or elemzes_esedekes:
    if not selected_symbols:
        st.error("Kérlek válassz ki legalább egy terméket az oldalsávon!")
    elif not st.session_state.get("ciklus_sor"):
        st.session_state["ciklus_sor"] = list(selected_symbols)
        st.session_state["ciklus_eredmenyek"] = []
        st.session_state["ciklus_osszes"] = len(selected_symbols)
        if portfolio_val > 0:
            log_equity(portfolio_val, buying_power)

# ======================================================================
#  ELEMZÉS ADAGOKBAN — futásonként csak néhány termék.
#  Így egyetlen futás sem tart sokáig, tehát a Streamlit automatikus
#  frissítése nem szakíthatja félbe. A következő adagot azonnali
#  st.rerun() indítja, így a ciklus a lehető leggyorsabban végigfut.
# ======================================================================
_sor = st.session_state.get("ciklus_sor", [])
if _sor:
    _osszes = st.session_state.get("ciklus_osszes", len(_sor))
    _kesz = _osszes - len(_sor)
    koteg = _sor[:koteg_meret]

    statusz_hely = st.empty()
    eredmenyek = st.session_state.get("ciklus_eredmenyek", [])
    kiszurt_jeloltek = []          # (symbol, indok) — a jelöltszűrő kizárásai

    st.info(f"🔄 Elemzés: **{_kesz}/{_osszes}** termék kész"
            + ("  ·  gyors mód (LLM csak jelzésnél)" if llm_csak_jelzesnel else "  ·  teljes LLM-elemzés"))
    halado = st.progress(_kesz / max(_osszes, 1))

    for sorszam, symbol in enumerate(koteg, _kesz + 1):
        statusz_hely.info(f"⏳ Elemzés: **{symbol}** ({sorszam}/{_osszes})")
        halado.progress(sorszam / max(_osszes, 1))

        try:
                df_teljes = get_market_data(symbol, days=90 if timeframe_nev == "1 óra" else 30,
                                            timeframe_nev=timeframe_nev)

                # Üres adatok lekezelése
                if df_teljes is None or df_teljes.empty:
                    eredmenyek.append({"symbol": symbol, "kihagyva": "nincs adat az Alpacától"})
                    continue

                # A JELET csak LEZÁRT gyertyáról vesszük (a formálódó gyertya volumene
                # részleges, indikátorai villognak — a backtest is lezárt gyertyákkal dolgozik)
                df, formalodo_eldobva = csak_lezart_gyertyak(df_teljes, timeframe_nev)
                if df is None or len(df) < 2:
                    eredmenyek.append({"symbol": symbol, "kihagyva": "túl kevés lezárt gyertya"})
                    continue

                friss_hirek = get_news_data(symbol)

                # Jel-gyertya = az utolsó LEZÁRT gyertya
                latest = df.iloc[-1]
                price = latest['close']
                rsi = latest['rsi']
                macd = latest['macd']
                signal = latest['signal']
                sma20 = latest['sma20']
                sma50 = latest['sma50']
                # Az élő ár csak tájékoztatásul (a formálódó gyertyából)
                elo_ar = float(df_teljes.iloc[-1]['close'])

                # --- "A" ág: KANONIKUS PIPELINE (pipeline.py) ---
                # Ugyanaz a kód fut itt, a headless runnerben és a szimulátorban.
                _p = pl.Parameterek(
                    min_score=min_score, allow_short=allow_short, risk_pct=risk_pct,
                    sl_atr=sl_atr, tp_atr=tp_atr, max_position_pct=max_position_pct,
                    kockazat_szorzo=rezsim["kockazat_szorzo"],
                    veto_bypass_kuszob=veto_bypass_kuszob,
                    veto_ellentmondas_blokkol=veto_ellentmondas_blokkol,
                    gyertya_perc=60 if timeframe_nev == "1 óra" else 15,
                    kripto_trend_szuro=kripto_trend_szuro,
                    konfluencia_mod=konfluencia_mod, irany_kuszob=irany_kuszob,
                    rezsim_adx_kuszob=rezsim_adx_kuszob)
                _jel = pl.szabaly_jel(df_teljes, symbol, _p)
                is_cr = _jel.is_crypto
                atr = _jel.atr if _jel.ervenyes else latest['atr']
                a_dontes, a_pont = _jel.dontes, _jel.pont
                a_max_pont, a_reszletek = _jel.max_pont, _jel.reszletek

                # --- JELÖLTSZŰRŐ: kereskedhető-e egyáltalán ez a papír? ---
                # ITT, az LLM-hívás ELŐTT. A bar és az ATR már megvan, tehát
                # nem kerül extra lekérésbe, viszont megspórolja a drága
                # LLM-hívásokat olyan papírokra, amiket úgysem kötnénk meg.
                # (2026-07-22: az INLF 8 jelzést és 8 LLM-hívást evett meg,
                #  0 kötés mellett — a spread-szűrő minden alkalommal kidobta.)
                _jszuro_ok = ""
                if jelolt_szuro_be and _jel.ervenyes:
                    # A shortolhatóság a bróker-adatból jön (1 órás cache), és
                    # csak ELADÁS jelzésnél számít — egy nem shortolható papír
                    # long irányban tökéletes jelölt lehet. (2026-07-22: a SPCX
                    # 6 jelzést és 18 LLM-hívást evett meg pusztán ezért.)
                    _info = binfo.eszkoz_info(trading_client, symbol) if not is_cr else None
                    _metr = jlt.metrikak(
                        symbol, _jel.ar, volumen=latest.get('volume'), atr=atr,
                        tradable=(_info is None or _info.get("tradable", True)),
                        shortable=(False if is_cr else binfo.shortolhato(_info)))
                    _kuszob = (jlt.kripto_kuszobok() if is_cr else jlt.Kuszobok(
                        min_bar_forgalom=jsz_min_forgalom * 1e6,
                        max_atr_pct=jsz_max_atr_pct, min_atr_pct=jsz_min_atr_pct,
                        min_ar=jsz_min_ar))
                    _jok, _jszuro_ok = jlt.megfelel(_metr, _kuszob, irany=a_dontes)
                    if not _jok:
                        # Nem elemezzük tovább: se LLM, se jelölt-státusz.
                        # A NAPLÓ megőrzi, mit dobtunk el: a szabály irányát/pontját
                        # ("szabály-jel: ...") és az indikátorokat (ATR!) — enélkül a
                        # szűrő hatása utólag nem volna mérhető (lásd strategia_elemzes/).
                        _szj = jlt.szabaly_jel_megjegyzes(a_dontes, a_pont, a_max_pont)
                        _indik_j = {
                            "rsi": rsi, "adx": latest.get('adx'), "atr": atr,
                            "atr_pct": latest.get('atr_pct'), "macd": macd,
                            "macd_signal": signal, "sma50": sma50,
                            "sma200": latest.get('sma200'),
                            "volumen": latest.get('volume'),
                            "vol_atlag": latest.get('vol_sma20')}
                        a_dontes, a_pont = "KIVÁRÁS", 0
                        kiszurt_jeloltek.append((symbol, _jszuro_ok))
                        log_decision("A", symbol, _jel.ar, "KIVÁRÁS", 0, None, None,
                                     vegrehajtva=False,
                                     megjegyzes=f"JELÖLTSZŰRŐ: {_jszuro_ok}{_szj}",
                                     pont=0, max_pont=_jel.max_pont, indik=_indik_j)
                        continue

                # --- AI ÜGYNÖKÖK — csak akkor hívjuk, ha számít ---
                # Egy termék LLM-elemzése ~45-70 mp (3 hívás). 12 terméknél ez 10+ perc,
                # ami használhatatlanul lassú. A szabály viszont ingyen fut, ezért ha az
                # KIVÁRÁST mond alacsony pontszámmal, az LLM-nek nincs mit vétóznia.
                llm_kell = (not llm_csak_jelzesnel) or (a_dontes != "KIVÁRÁS") or (a_pont >= llm_pont_kuszob)

                llm_hiba = ""
                if llm_kell:
                    # AZ LLM KIMARADÁSA NEM ÖLHETI MEG AZ ELEMZÉST.
                    # Az "A" ág (pontozó szabály) teljesen kész az LLM nélkül is —
                    # az LLM csak VÉTÓT ad. Ha az LM Studio nem elérhető (pl. nincs
                    # betöltve modell), a szabály-ág fusson tovább vétó nélkül.
                    try:
                        # 1. Fundamentális ágens (strukturált szentimenttel kiegészítve)
                        szentiment = get_szentiment(symbol)
                        funda_prompt = f"Elemezd ezeket a friss híreket a(z) {symbol} piacán:\n{friss_hirek}"
                        if szentiment:
                            funda_prompt += f"\n\n{szentiment}"
                        funda_valasz = ask_agent("Fundamentalis_Elemzo", funda_prompt)
                        log_llm(symbol, "Fundamentalis_Elemzo", funda_prompt, funda_valasz)

                        # 2. Kvantitatív ágens
                        kvant_prompt = (f"A {symbol} ára ${price:.2f}. RSI: {rsi:.1f}, MACD: {macd:.2f}, Signal: {signal:.2f}, SMA20: {sma20:.2f}, SMA50: {sma50:.2f}. Értelmezd a nyers adatokat!")
                        kvant_valasz = ask_agent("Kvantitativ_Elemzo", kvant_prompt)
                        log_llm(symbol, "Kvantitativ_Elemzo", kvant_prompt, kvant_valasz)

                        # 3. Kockázatkezelő ágens
                        kockazati_prompt = (f"Portfólió: ${portfolio_val:,.2f}, Szabad tőke: ${buying_power:,.2f}. Ár: ${price:.2f}. "
                                            f"Fundamentális: {funda_valasz} | Kvantitatív: {kvant_valasz} "
                                            "Hozz végleges döntést! (Formátum: DÖNTÉS: | MENNYISÉG:)")
                        kockazat_valasz = ask_agent("Kockazat_Kezelo", kockazati_prompt)
                        log_llm(symbol, "Kockazat_Kezelo", kockazati_prompt, kockazat_valasz)
                    except Exception as llm_err:
                        llm_hiba = str(llm_err)[:160]
                        funda_valasz = kvant_valasz = kockazat_valasz = (
                            f"(LLM nem elérhető: {llm_hiba})")
                        log_error(symbol, f"LLM hiba (a szabály-ág fut tovább): {llm_err}")
                else:
                    kihagy_szoveg = (f"(LLM kihagyva — a szabály KIVÁRÁST mond "
                                     f"{a_pont}/{a_max_pont} ponttal, nincs mit vétózni)")
                    funda_valasz = kvant_valasz = kockazat_valasz = kihagy_szoveg
                
                # ============================================================
                #  A/B DÖNTÉSHOZATAL — mindkét ág döntése kiszámolódik és naplózódik,
                #  de csak a kiválasztott ág (ab_mod) ad be valós (papír) megbízást.
                # ============================================================

                # LLM (kockázatkezelő) döntése — ez a "B" ág, és egyben az "A" vétója
                # Ha az LLM-et kihagytuk, a B ág KIVÁRÁS (nem hoz döntést)
                # FONTOS a három eset megkülönböztetése:
                #   - LLM lefutott      -> a döntése vétózhat
                #   - LLM SZÁNDÉKOSAN kihagyva (a szabály KIVÁRÁST mond) -> mindegy
                #   - LLM HIBÁZOTT      -> b_dontes=None, azaz NINCS VÉTÓ.
                #     Egy infrastruktúra-hiba (pl. nincs betöltve modell az LM
                #     Studióban) nem blokkolhat egy egyébként érvényes jelzést.
                if llm_hiba:
                    b_dontes, b_qty = None, 1
                elif llm_kell:
                    b_dontes, b_qty = parse_llm_decision(kockazat_valasz)
                else:
                    b_dontes, b_qty = "KIVÁRÁS", 1

                # --- LLM VÉTÓ + MÉRETEZÉS + BRACKET SZINTEK (pipeline.py) ---
                # Nagy meggyőződésnél (5/6, 6/6) az LLM puszta óvatoskodása nem blokkol.
                # A méretezés kriptónál tört, részvénynél egész — de a szabály ugyanaz:
                # a kockázat-alapú méret és a kitettség-limit közül a KISEBBIK nyer.
                _d = pl.vegleges_dontes(_jel, portfolio_val, _p, b_dontes)
                a_vegleges, a_megjegyzes = _d.dontes, _d.megjegyzes
                if llm_hiba:
                    a_megjegyzes = "; ".join(x for x in [a_megjegyzes, "LLM kimaradt (nincs vétó)"] if x)
                a_qty, a_stop, a_tp = _d.qty, _d.stop, _d.tp
                a_limit_vagta, a_kockazat_qty = _d.limit_vagta, _d.kockazat_qty
                max_qty = int(portfolio_val * (max_position_pct / 100.0) // price) if price > 0 else 0

                b_qty = max(1, min(b_qty, max_qty)) if max_qty >= 1 else 0
                if b_dontes == "VÉTEL":
                    b_stop = round(price * (1 - stop_loss_pct / 100.0), 2)
                    b_tp = round(price * (1 + take_profit_pct / 100.0), 2)
                elif b_dontes == "ELADÁS":
                    b_stop = round(price * (1 + stop_loss_pct / 100.0), 2)
                    b_tp = round(price * (1 - take_profit_pct / 100.0), 2)
                else:
                    b_stop = b_tp = None

                # --- KEMÉNY KORLÁTOZÁSOK (guardok) kiértékelése ---
                # Ezeknek a kijelzés ELŐTT kell lefutniuk, mert a kijelzés is használja őket.
                elo_ag = ab_mod  # melyik ág hajt végre ténylegesen

                # Nyitott pozíciók FRISS lekérdezése (duplikált belépés elleni védelem)
                nyitott = get_nyitott_poziciok()
                mar_van_pozicio = symbol in nyitott
                # A pozíció-LIMIT-et nem itt, hanem a ciklus végi rangsoros
                # kiosztásnál érvényesítjük (a legjobb jelöltek kapják a helyeket).

                # KRIPTÓ: 24/7 -> nincs session-ablak, nincs earnings-blackout,
                # a piac mindig "nyitva". Ezeket a guardokat átugorjuk.
                if is_cr:
                    session_engedely = True
                    blackout, blackout_indok = (False, "")
                    piac_nyitva = True
                    zaras_tilt, zaras_indok = (False, "")
                else:
                    # A session-szűrő a VALÓS időt nézi, nem a (késleltetett) gyertya időbélyegét
                    session_engedely = (not session_szuro) or session_ok(pd.Timestamp.now(tz="UTC"))
                    # Esemény-blackout (earnings) — kemény szabály, FAIL-CLOSED.
                    # Ha az earnings-adat NEM elérhető (van kulcs, de a lekérés hibázik),
                    # nem lépünk be: nem tudhatjuk, van-e ma gyorsjelentés, és egy
                    # earnings-gap átlövi a 2×ATR stopot. Kulcs nélkül az őr tudatosan
                    # kikapcsolt, olyankor nem tiltunk.
                    # (ez az ág eleve csak RÉSZVÉNYRE fut — a kriptó fent kilépett)
                    blackout, blackout_indok = (False, "")
                    if earnings_blackout:
                        blackout, blackout_indok = get_earnings_dontes(
                            symbol, latest['timestamp'], blackout_orak)
                    # A piac VALÓS nyitottsága (ünnepnap, hétvége, fél napos zárás is)
                    piac_nyitva = piac["nyitva"] if piac["elerheto"] else False
                    # Rövidített napon a fix belépési ablak a zárás után is nyitva volna
                    zaras_tilt, zaras_indok = zaras_miatt_tiltott(
                        piac_nyitva, piac["kovetkezo_zaras"], zaras_elott_perc)

                # A pozíció-LIMIT-et NEM itt érvényesítjük: a ciklus végén a
                # legjobb pontszámú jelöltek kapják a szabad helyeket (nem a
                # lista sorrendje dönt). Itt csak a termék-specifikus kapuk vannak.
                guard_ok = (not napi_stop and session_engedely and not blackout
                            and piac_nyitva and not zaras_tilt
                            and not nyitott.hiba and not mar_van_pozicio
                            and not pdt_blokk
                            and rezsim["kockazat_szorzo"] > 0)

                # Az indoklás a legfontosabb korlátozást mutatja
                if not piac_nyitva:
                    guard_megj = "piac zárva"
                elif nyitott.hiba:
                    guard_megj = "a nyitott pozíciók nem kérdezhetők le"
                elif buying_power <= 0:
                    guard_megj = "nincs szabad vásárlóerő"
                elif mar_van_pozicio:
                    guard_megj = f"már van nyitott {symbol} pozíció"
                elif napi_stop:
                    guard_megj = "napi limit elérve"
                elif not session_engedely:
                    guard_megj = "session-ablakon kívül"
                elif zaras_tilt:
                    guard_megj = zaras_indok
                elif blackout:
                    guard_megj = blackout_indok
                elif rezsim["kockazat_szorzo"] == 0:
                    guard_megj = "PÁNIK rezsim"
                else:
                    guard_megj = ""

                # --- A VÉGREHAJTÓ ÁG kiválasztása és a jelölt-státusz ---
                # Ezeknek a NAPLÓZÁS ELŐTT kell lefutniuk, mert a napló is használja őket.
                if elo_ag == "A":
                    v_dontes, v_qty, v_stop, v_tp = a_vegleges, a_qty, a_stop, a_tp
                else:
                    v_dontes, v_qty, v_stop, v_tp = b_dontes, b_qty, b_stop, b_tp
                # A darabszám KRIPTÓN TÖRT lehet (0,37 BTC teljesen érvényes pozíció).
                # A korábbi `v_qty >= 1` feltétel a drága kriptókat (BTC) csendben
                # kizárta — ezért használunk pozitív-ellenőrzést darabszám helyett.
                jelolt = (v_dontes in ("VÉTEL", "ELADÁS") and v_qty > 0 and guard_ok)

                # --- NAPLÓZÁS: mindkét ág, minden ciklusban, indikátor-pillanatképpel ---
                indik = {
                    "rsi": rsi, "adx": latest['adx'], "atr": atr, "atr_pct": latest['atr_pct'],
                    "macd": macd, "macd_signal": signal, "sma50": sma50, "sma200": latest['sma200'],
                    "volumen": latest['volume'], "vol_atlag": latest['vol_sma20'],
                }
                # FONTOS: a DÖNTÉS-napló sosem jelöl végrehajtást. Korábban azt írta be,
                # hogy "végrehajtódna, ha nyer a rangsorban" — de a ciklus végi kiosztás
                # ezt még elutasíthatja (pozíció-limit, korreláció, elmozdult ár).
                # Emiatt 2026-07-20-án 9 sor volt végrehajtottnak jelölve, miközben
                # ténylegesen csak 3 megbízás ment be. A compare.py és az attribution.py
                # erre a mezőre szűr, tehát a hibás jelölés az elemzést is torzította.
                # A tényleges végrehajtást KIZÁRÓLAG a kiosztás naplózza (vegrehajtva=True).
                jelolt_megj = "jelölt" if jelolt else ""
                log_decision("A", symbol, price, a_vegleges, a_qty, a_stop, a_tp,
                             vegrehajtva=False,
                             megjegyzes="; ".join(x for x in [a_megjegyzes, guard_megj, jelolt_megj] if x),
                             pont=a_pont, max_pont=a_max_pont, indik=indik)
                log_decision("B", symbol, price, b_dontes, b_qty, b_stop, b_tp,
                             vegrehajtva=False, megjegyzes=guard_megj, indik=indik)

                # --- VALÓS (PAPÍR) VÉGREHAJTÁS ---
                # A tényleges beküldés a ciklus VÉGÉN történik (rangsoros kiosztás),
                # hogy a legjobb pontszámú jelöltek kapják a szabad pozíció-helyeket.
                vegrehajtva, vh_uzenet = False, ""
                if v_dontes in ("VÉTEL", "ELADÁS"):
                    if not guard_ok:
                        vh_uzenet = f"🚫 Blokkolva — {guard_megj}"
                    elif not eles_kereskedes:
                        vh_uzenet = "💤 Éles végrehajtás kikapcsolva (csak jelzés)"
                    elif v_qty <= 0:
                        vh_uzenet = "⚠️ 0 darab jönne ki — nincs elég tőke"
                    else:
                        vh_uzenet = f"⏳ Jelölt ({a_pont}/{a_max_pont} pont) — rangsorolás alatt"

                eredmenyek.append({
                    "symbol": symbol, "ar": price, "elo_ar": elo_ar,
                    "formalodo_eldobva": formalodo_eldobva, "jel_ido": latest['timestamp'],
                    "rsi": rsi, "macd": macd, "signal": signal, "sma20": sma20, "sma50": sma50,
                    "a_dontes": a_vegleges, "a_pont": a_pont, "a_max_pont": a_max_pont,
                    "a_qty": a_qty, "a_stop": a_stop, "a_tp": a_tp,
                    "a_limit_vagta": a_limit_vagta, "a_kockazat_qty": a_kockazat_qty,
                    # A kitettség a VÉGREHAJTÓ ág méretéből számol (korábban mindig
                    # az A ágéból, ami a B ág futtatásakor téves számot mutatott)
                    "kitettseg_pct": (v_qty * price / portfolio_val * 100) if portfolio_val else 0,
                    "a_megjegyzes": a_megjegyzes, "a_reszletek": a_reszletek,
                    "b_dontes": b_dontes, "b_qty": b_qty, "b_stop": b_stop, "b_tp": b_tp,
                    "guard_ok": guard_ok, "guard_megj": guard_megj,
                    "elo_ag": elo_ag, "v_dontes": v_dontes, "v_qty": v_qty,
                    "v_stop": v_stop, "v_tp": v_tp,
                    "vegrehajtva": vegrehajtva, "vh_uzenet": vh_uzenet, "jelolt": jelolt,
                    "atr": atr,
                    # Gyertya-dollárforgalom: ez dönti el, hihető-e egy széles
                    # spread. Nagy forgalmú papírnak nem lehet — kicsinek lehet.
                    "bar_forgalom": (float(price) * float(latest['volume'])
                                     if pd.notna(latest.get('volume')) else None),
                    "df_teljes": df_teljes, "hirek": friss_hirek,
                    "funda": funda_valasz, "kvant": kvant_valasz, "kockazat": kockazat_valasz,
                })

        except Exception as e:
            eredmenyek.append({"symbol": symbol, "hiba": str(e)})
            log_error(symbol, e)

    statusz_hely.empty()
    halado.empty()

    # A jelöltszűrő munkája LÁTHATÓ legyen: egy néma szűrő és egy elromlott
    # szűrő ugyanúgy néz ki, ha nem írja ki, mit dobott el és miért.
    if kiszurt_jeloltek:
        _osszes_ok = jlt.osszefoglalo(kiszurt_jeloltek)
        _rovid = " · ".join(f"{k} ({v})" for k, v in _osszes_ok.items())
        with st.expander(f"🚯 Jelöltszűrő: {len(kiszurt_jeloltek)} termék kihagyva — {_rovid}"):
            for _s, _ok in kiszurt_jeloltek:
                st.caption(f"**{_s}** — {_ok}")
            st.caption("Ezekre nem futott LLM-elemzés. A küszöbök az oldalsávban állíthatók.")

    # Az adag kész — mentjük a haladást
    st.session_state["ciklus_eredmenyek"] = eredmenyek
    st.session_state["ciklus_sor"] = _sor[koteg_meret:]

    if st.session_state["ciklus_sor"]:
        st.rerun()   # azonnal jöhet a következő adag (nem várunk az időzítőre)
    else:
        # ==============================================================
        #  A CIKLUS LEFUTOTT — VÉGREHAJTÁS PONTSZÁM SZERINTI RANGSORBAN
        #  A szabad pozíció-helyeket a LEGJOBB jelöltek kapják, nem az,
        #  amelyik előrébb van a termékek listájában.
        # ==============================================================
        jeloltek = [e for e in eredmenyek if e.get("jelolt")]

        # DIAGNOSZTIKA: ha van jelölt, de nem lesz belőle megbízás, MONDJUK MEG MIÉRT.
        # Korábban ez néma volt — a naplóban "jelölt" állt, de sosem derült ki,
        # hogy a végrehajtás miért maradt el.
        if jeloltek and not eles_kereskedes:
            _n = ", ".join(f"{e['symbol']} ({e['v_dontes']})" for e in jeloltek)
            st.warning(f"💤 **{len(jeloltek)} jelölt, de az éles végrehajtás KI van kapcsolva** — "
                       f"nem megy be megbízás.\n\n{_n}\n\n"
                       "Bekapcsolás: oldalsáv → *Automatizálás* → **Éles Végrehajtás Engedélyezése**.")
        elif not jeloltek:
            _iranyok = [e for e in eredmenyek
                        if e.get("v_dontes") in ("VÉTEL", "ELADÁS")]
            if _iranyok:
                _okok = "; ".join(f"{e['symbol']}: {e.get('vh_uzenet') or e.get('guard_megj') or '—'}"
                                  for e in _iranyok[:5])
                st.info(f"ℹ️ Volt {len(_iranyok)} irányjelzés, de egyikből sem lett jelölt. {_okok}")

        if jeloltek and eles_kereskedes:
            # Rangsor: az A ágnál a pontszám a meggyőződés mértéke. A B ágnál (tiszta
            # LLM) nincs pontszám, ezért ott a kitettség dönt — a pontszám csak
            # másodlagos szempont, hogy a rendezés determinisztikus maradjon.
            if elo_ag == "A":
                jeloltek.sort(key=lambda e: (e["a_pont"], e["v_qty"] * e["ar"]), reverse=True)
            else:
                jeloltek.sort(key=lambda e: (e["v_qty"] * e["ar"], e["a_pont"]), reverse=True)
            nyitott_most = get_nyitott_poziciok()
            _lekerdezes_hiba = nyitott_most.hiba
            # A FÜGGŐ (még nem teljesült) bot-belépő is FOGLALT hely: különben a limit
            # túlléphető, és ugyanarra a termékre második belépő is kimehetne.
            try:
                _fuggo_belepo = ex.fuggo_belepo_symbolok(trading_client) - set(nyitott_most)
            except Exception as _e:
                _fuggo_belepo = set()
                _lekerdezes_hiba = True
                log_error("BELEPO-FUGGO", _e)
            for _s in _fuggo_belepo:
                nyitott_most[_s] = None
            szabad_hely = max(0, max_egyideju_pozicio - len(nyitott_most))
            # A jelölt-státusz percekkel korábbi lehet (sok termék, LLM): a beküldés
            # előtt a FRISS bróker-órával újra ellenőrizzük, hogy szabad-e még belépni.
            try:
                _ora = trading_client.get_clock()
                _ido_tilt, _ido_indok = zaras_miatt_tiltott(
                    bool(_ora.is_open), _ora.next_close, zaras_elott_perc)
            except Exception as _e:
                _ido_tilt, _ido_indok = True, "a tőzsde órája nem elérhető"
                log_error("KIOSZTAS-ORA", _e)
            if not _ido_tilt and session_szuro and not session_ok(pd.Timestamp.now(tz="UTC")):
                _ido_tilt, _ido_indok = True, "a belépési ablak közben lezárult"
            # A hozam-korrelációhoz: az e ciklusban elemzett termékek gyertyái
            # (a nyitott pozíciók termékeit is elemezzük, így azok is benne vannak).
            _hozam_adat = {r["symbol"]: r["df_teljes"] for r in eredmenyek
                           if r.get("df_teljes") is not None}

            st.markdown(f"#### 🎯 Végrehajtás — {len(jeloltek)} jelölt, {szabad_hely} szabad hely")

            # MŰSZEREZÉS: minden kiosztási kimenetel a NAPLÓBA is kerül.
            # Korábban a kihagyás oka csak a képernyőre ment — ha a felület
            # időközben frissült, nyom nélkül elveszett, és a naplóban csak
            # annyi állt, hogy "jelölt". Így sosem derült ki, MIÉRT maradt el
            # a megbízás. Mostantól minden ok visszakereshető.
            def _kiosztas_naplo(e, ok, vegre=False):
                # A quote-bizonyíték BENNE VAN a megjegyzésben: ha egy jelzést
                # spread miatt hagyunk ki, utólag ellenőrizhető legyen, valós
                # piaci spread volt-e, vagy csak az IEX vékony könyve.
                reszlet = ""
                if e.get("bid") is not None:
                    reszlet = (f" [bid {e['bid']:.4f}/{e.get('bid_size') or 0:.0f} · "
                               f"ask {e['ask']:.4f}/{e.get('ask_size') or 0:.0f} · "
                               f"feed={e.get('feed')} · "
                               f"hihető={'igen' if e.get('quote_megbizhato') else 'NEM'}]")
                log_decision("A", e["symbol"], e["ar"], e["v_dontes"], e["v_qty"],
                             e["v_stop"], e["v_tp"], vegrehajtva=vegre,
                             megjegyzes=f"KIOSZTÁS: {ok}{reszlet}",
                             pont=e.get("a_pont"), max_pont=e.get("a_max_pont"))

            log_decision("A", "—", 0, "KIOSZTÁS-START", len(jeloltek), None, None,
                         vegrehajtva=False,
                         megjegyzes=(f"{len(jeloltek)} jelölt · {szabad_hely} szabad hely · "
                                     f"éles={eles_kereskedes} · nyitott={len(nyitott_most)}"
                                     + (f" (ebből függő belépő: {', '.join(sorted(_fuggo_belepo))})"
                                        if _fuggo_belepo else "")))

            for rang, e in enumerate(jeloltek, 1):
                sym = e["symbol"]
                # FAIL-CLOSED: ha nem tudjuk, mi van nyitva, a limit és a duplikáció-őr vak
                _tilt = ("a nyitott pozíciók vagy megbízások nem kérdezhetők le"
                         if _lekerdezes_hiba else
                         _ido_indok if _ido_tilt and not cr.is_crypto(sym) else "")
                if _tilt:
                    e["vh_uzenet"] = f"🚫 Kihagyva — {_tilt}"
                    st.warning(f"🚫 **{sym}** kihagyva: {_tilt}")
                    _kiosztas_naplo(e, _tilt)
                    continue
                if sym in nyitott_most:
                    if sym in _fuggo_belepo:
                        e["vh_uzenet"] = "🚫 Már van függő belépő megbízás erre a termékre"
                        _kiosztas_naplo(e, "függő belépő megbízás már van")
                    else:
                        e["vh_uzenet"] = "🚫 Közben nyílt pozíció ebben a termékben"
                        _kiosztas_naplo(e, "közben nyílt pozíció")
                    continue
                if szabad_hely <= 0:
                    e["vh_uzenet"] = (f"⏸️ Kimaradt — betelt a pozíció-limit "
                                      f"({max_egyideju_pozicio}), {rang}. a rangsorban")
                    _kiosztas_naplo(e, f"pozíció-limit betelt ({rang}. rangsor)")
                    continue

                # KORRELÁCIÓ-SZŰRŐ: egy csoportból (pl. US indexek) csak egy pozíció
                if korrelacio_szuro:
                    konfl, konfl_ok = korrelacios_konfliktus(
                        sym, set(nyitott_most.keys()), KORRELACIOS_CSOPORTOK,
                        hozamok=_hozam_adat, max_korrelacio=max_korrelacio)
                    if konfl:
                        e["vh_uzenet"] = f"⛓️ Kimaradt — {konfl_ok}"
                        st.info(f"⛓️ **{sym}** kimaradt: {konfl_ok}")
                        _kiosztas_naplo(e, konfl_ok)
                        continue

                # ÉPSZERŰSÉGI ELLENŐRZÉS: a stop/cél a jel-gyertya árából számolt,
                # de a végrehajtás a ciklus végén történik — addigra az ár elmozdulhat.
                # Ha a stop már a rossz oldalon van, a pozíció azonnal kiütne.
                _elo = e.get("elo_ar") or e["ar"]
                _rossz_oldal = ((e["v_dontes"] == "VÉTEL" and _elo <= e["v_stop"]) or
                                (e["v_dontes"] == "ELADÁS" and _elo >= e["v_stop"]))
                _cel_elerve = ((e["v_dontes"] == "VÉTEL" and _elo >= e["v_tp"]) or
                               (e["v_dontes"] == "ELADÁS" and _elo <= e["v_tp"]))
                if _rossz_oldal or _cel_elerve:
                    e["vh_uzenet"] = (f"⚠️ Kihagyva — az ár elmozdult a jelzés óta "
                                      f"(${_elo:.2f} vs stop ${e['v_stop']} / cél ${e['v_tp']})")
                    st.warning(f"⚠️ **{sym}** kihagyva: az ár elmozdult a jel-gyertya óta.")
                    _kiosztas_naplo(e, f"ár elmozdult (élő {_elo:.4f}, stop {e['v_stop']}, cél {e['v_tp']})")
                    continue

                _is_cr = cr.is_crypto(sym)
                # KRIPTÓ: csak long. A short jelzést itt is elzárjuk (a szabály
                # már nem adta, de a B/LLM ág adhatta volna).
                if _is_cr:
                    _ok, _indok = cr.crypto_belepes_engedelyezett(e["v_dontes"])
                    if not _ok:
                        e["vh_uzenet"] = f"🚷 Kihagyva — {_indok}"
                        st.warning(f"🚷 **{sym}** kihagyva: {_indok}")
                        _kiosztas_naplo(e, _indok)
                        continue
                # ESZKÖZ-ELLENŐRZÉS részvényre: shortolható-e, van-e készlet?
                elif eszkoz_ellenorzes:
                    _ok, _indok = binfo.belepes_engedelyezett(trading_client, sym, e["v_dontes"])
                    if not _ok:
                        e["vh_uzenet"] = f"🚷 Kihagyva — {_indok}"
                        st.warning(f"🚷 **{sym}** kihagyva: {_indok}")
                        _kiosztas_naplo(e, _indok)
                        continue
                # --- SPREAD-SZŰRŐ ÉS LIMIT ÁR ---
                # Market orderrel minden trade-en megfizetnénk a teljes spreadet.
                # FIGYELEM: ingyenes Alpaca csomagon a quote IEX-ből jön (egyetlen
                # tőzsde ~2-3% forgalommal), ami irreálisan széles lehet. Ezért
                # minden quote-ot megbízhatósági vizsgálat elé teszünk, és csak
                # hihető mérés vétózhat. (Lásd execution.quote_megbizhato.)
                _quote = ex.get_quote(sym, ALPACA_API_KEY, ALPACA_SECRET_KEY)
                _friss_ar = e.get("elo_ar") or e.get("ar")
                _forgalom = e.get("bar_forgalom")
                _megbizhato, _qmert = ex.quote_megbizhato(_quote, e["atr"], _friss_ar,
                                                          _forgalom)

                # BIZONYÍTÉK a naplóba: mit mértünk és melyik forrásból
                if _quote.get("elerheto"):
                    e["bid"], e["ask"] = _quote.get("bid"), _quote.get("ask")
                    e["bid_size"], e["ask_size"] = _quote.get("bid_size"), _quote.get("ask_size")
                    e["feed"] = _quote.get("feed")
                    e["quote_megbizhato"] = _megbizhato

                if spread_szuro:
                    _sok, _sindok = ex.spread_ok(_quote, e["atr"],
                                                 max_spread_atr_pct=max_spread_atr,
                                                 referencia_ar=_friss_ar,
                                                 bar_forgalom=_forgalom)
                    if not _sok:
                        e["vh_uzenet"] = f"📏 Kihagyva — {_sindok}"
                        st.warning(f"📏 **{sym}** kihagyva: {_sindok}")
                        _kiosztas_naplo(e, _sindok)
                        continue

                # ══ DRIFT-KAPU: elavult-e már a jel? ══
                # A döntés a GYERTYAZÁRÓ árból született, és a gyertya lezárultáig
                # (~15 perc) minden ciklusban újraértékelődik — közben az élő ár
                # elmozdulhat. A stop és a méret viszont a jel-árhoz van kötve, így
                # a távoli fill elrontja a tervezett 1%-os kockázatot (mérés:
                # 51 belépésből 18-nál >25% eltérés). Ha a világ továbbment, a jel
                # már nem érvényes — inkább kihagyjuk.
                if drift_szuro:
                    _dok, _dindok = ex.drift_ok(_quote, e["ar"], e["atr"],
                                                max_drift_atr_pct=max_drift_atr,
                                                referencia_ar=_friss_ar,
                                                bar_forgalom=_forgalom)
                    if not _dok:
                        e["vh_uzenet"] = f"⏳ Kihagyva — {_dindok}"
                        st.warning(f"⏳ **{sym}** kihagyva: {_dindok}")
                        _kiosztas_naplo(e, _dindok)
                        continue

                if _quote.get("elerheto") and not _megbizhato:
                    st.caption(f"⚠️ {sym} — a quote nem hihető ({_qmert}); "
                               f"a spread-szűrő emiatt NEM blokkol, a limit ár "
                               f"a friss árból számol. Forrás: {_quote.get('feed')}")

                if limit_belepes:
                    _limit, _forras = ex.belepesi_limit_ar(
                        _quote, e["v_dontes"], limit_mod, symbol=sym,
                        atr=e["atr"], referencia_ar=_friss_ar,
                        bar_forgalom=_forgalom)
                else:
                    _limit, _forras = None, None

                if _limit:
                    e["limit_ar"], e["spread"] = _limit, _quote.get("spread")
                    if _forras == "quote":
                        _sporol = ex.megtakaritas(_quote, e["v_dontes"], limit_mod, symbol=sym)
                        st.caption(f"💵 {sym} limit ${_limit} "
                                   f"(bid ${_quote['bid']:.2f} / ask ${_quote['ask']:.2f}) · "
                                   f"megtakarítás ~${_sporol:.3f}/db")
                    else:
                        st.caption(f"💵 {sym} limit ${_limit} — a friss árból "
                                   f"(${_friss_ar:.4f}) számolva, mert a quote nem hihető")

                try:
                    if _is_cr:
                        # KRIPTÓ: market VÉTEL (GTC) + KÜLÖN stop megbízás (nincs bracket)
                        cr.submit_crypto_market(trading_client, sym, e["v_qty"])
                        _stop_ok = cr.submit_crypto_stop(trading_client, sym, e["v_qty"], e["v_stop"])
                        if not _stop_ok:
                            st.warning(f"⚠️ **{sym}** — a bróker-oldali stop nem ment be; "
                                       "a saját trailing véd (de csak futó app mellett).")
                            log_error(sym, "Kriptó stop megbízás sikertelen")
                    else:
                        submit_bracket_order(sym, e["v_dontes"], e["v_qty"], e["v_stop"],
                                             e["v_tp"], limit_price=_limit)
                    # sl_atr és jel_ar ELTÉVE: a fill beérkezésekor ebből horgonyozzuk
                    # újra a stopot a TÉNYLEGES fill-árhoz (lásd trade_stream._belepes_fill).
                    pstate.belepes_mentese(
                        sym, "long" if e["v_dontes"] == "VÉTEL" else "short",
                        e["ar"], e["atr"], e["v_stop"],
                        sl_atr=sl_atr, jel_ar=e["ar"], horgony="jel")
                    e["vegrehajtva"] = True
                    e["vh_uzenet"] = f"✅ Megbízás beküldve ({e['v_qty']}) — {rang}. a rangsorban"
                    notif.belepes(sym, e["v_dontes"], e["v_qty"], e["ar"],
                                  e["v_stop"], e["v_tp"], ag=elo_ag)

                    # NATÍV trailing stop (csak részvényre — kriptó külön stopot kapott)
                    if nativ_trailing and not _is_cr:
                        _siker, _uz = natív_trailing_bekapcsolas(
                            sym, e["v_qty"], "long" if e["v_dontes"] == "VÉTEL" else "short",
                            nativ_trail_pct)
                        if _siker:
                            st.info(f"🔗 **{sym}** — {_uz}")
                            pstate.stop_frissites(sym, None)   # a stopot már a bróker kezeli
                        else:
                            st.warning(f"⚠️ **{sym}** — natív trailing nem sikerült ({_uz}); "
                                       "marad a saját trailing.")
                            log_error(sym, f"Natív trailing hiba: {_uz}")
                    szabad_hely -= 1
                    nyitott_most[sym] = None
                    st.success(f"✅ **{sym}** {e['v_dontes']} · {e['v_qty']} db · "
                               f"{e['a_pont']}/{e['a_max_pont']} pont · {rang}. a rangsorban")
                    log_decision("A", sym, e["ar"], e["v_dontes"], e["v_qty"],
                                 e["v_stop"], e["v_tp"], vegrehajtva=True,
                                 megjegyzes=f"végrehajtva, rangsor {rang}/{len(jeloltek)}",
                                 pont=e["a_pont"], max_pont=e["a_max_pont"])
                except Exception as order_err:
                    e["vh_uzenet"] = f"❌ Megbízási hiba: {order_err}"
                    st.error(f"❌ {sym}: {order_err}")
                    log_error(sym, f"Megbízási hiba: {order_err}")
                    _kiosztas_naplo(e, f"MEGBÍZÁSI HIBA: {str(order_err)[:120]}")

        # Az eredmény MEGMARAD a gyors frissítések között
        st.session_state["utolso_eredmenyek"] = eredmenyek
        st.session_state["utolso_elemzes_ido"] = pd.Timestamp.now()
        st.session_state["ciklus_eredmenyek"] = []
        # A visszaszámlálás a ciklus BEFEJEZÉSÉTŐL indul — így egy hosszú ciklus
        # után nem indul azonnal a következő.
        st.session_state["utolso_elemzes"] = time.time()

        # FONTOS: az automatikus frissítés időzítője a script ELEJÉN dől el, és ott
        # a sor még nem volt üres -> a hosszú (180 mp-es) biztonsági időzítő maradt
        # érvényben. Egy azonnali újrafuttatással visszaállítjuk a GYORS ütemet,
        # különben a ciklus után percekig semmi nem frissülne.
        if auto_refresh:
            st.rerun()


# ======================================================================
#  ELEMZÉS KIJELZÉSE — MINDEN cikluson lefut, a legutóbbi eredményből.
#  Így a gyors pozíció-frissítések között sem tűnik el a kép.
# ======================================================================
eredmenyek = st.session_state.get("utolso_eredmenyek", [])
elemzes_ido = st.session_state.get("utolso_elemzes_ido")

if eredmenyek:
    kor = (f" · {(pd.Timestamp.now() - elemzes_ido).total_seconds() / 60:.0f} perce"
           if elemzes_ido is not None else "")
    st.markdown(f"### 🧠 Legutóbbi elemzés — {elemzes_ido:%H:%M:%S}{kor}"
                if elemzes_ido is not None else "### 🧠 Legutóbbi elemzés")

    ervenyes = [e for e in eredmenyek if "hiba" not in e and "kihagyva" not in e]
    # Jelzés = a VÉGREHAJTÓ ág belépési döntése
    jelzesek = [e for e in ervenyes if e["v_dontes"] in ("VÉTEL", "ELADÁS")]

    # FONTOS: az eredmény-dictek DataFrame-et is tartalmaznak (df_teljes), ezért
    # `e not in jelzesek` NEM használható — a dict-összehasonlítás elemenkénti
    # DataFrame-összevetést csinálna, aminek nincs egyértelmű igaz/hamis értéke
    # ("The truth value of a DataFrame is ambiguous"). Szimbólum szerint szűrünk.
    _jelzett = {e["symbol"] for e in jelzesek}
    masik_jelzesek = [e for e in ervenyes if e["symbol"] not in _jelzett and
                      (e["a_dontes"] in ("VÉTEL", "ELADÁS") or e["b_dontes"] in ("VÉTEL", "ELADÁS"))]
    _masik = {e["symbol"] for e in masik_jelzesek}

    # --- 1. KIEMELT JELZÉS-BANNER ---
    if True:
        if jelzesek:
            for e in jelzesek:
                ikon = "🟢 VÉTEL" if e["v_dontes"] == "VÉTEL" else "🔴 ELADÁS"
                fej = (f"### {ikon} — {e['symbol']}  ·  {e['elo_ag']} ág"
                       + (f"  ·  {e['a_pont']}/{e['a_max_pont']} pont" if e["elo_ag"] == "A" else ""))
                kockazat = abs(e['ar'] - e['v_stop']) * e['v_qty'] if e['v_stop'] else 0
                reszlet = (f"**{e['v_qty']} db @ ${e['ar']:.2f}**  ·  "
                           f"kitettség ${e['v_qty'] * e['ar']:,.0f} "
                           f"({e.get('kitettseg_pct', 0):.0f}% a tőkéből)  ·  "
                           f"kockázat ${kockazat:,.0f}\n\n"
                           f"SL ${e['v_stop']}  /  TP ${e['v_tp']}  |  {e['vh_uzenet']}"
                           + ("  |  ⚖️ a kitettség-limit vágta a méretet"
                              if e.get("a_limit_vagta") and e["elo_ag"] == "A" else ""))
                doboz = st.success if e["v_dontes"] == "VÉTEL" else st.error
                doboz(f"{fej}\n\n{reszlet}")
        else:
            st.info("😴 Ebben a ciklusban nincs belépési jelzés a végrehajtó ágon.")

        if masik_jelzesek:
            nevek = ", ".join(f"{e['symbol']} ({'A' if e['a_dontes'] != 'KIVÁRÁS' else 'B'}: "
                              f"{e['a_dontes'] if e['a_dontes'] != 'KIVÁRÁS' else e['b_dontes']})"
                              for e in masik_jelzesek)
            st.caption(f"ℹ️ A másik ág jelzett volna: {nevek}")

    # --- 2. KOMPAKT ÖSSZEFOGLALÓ TÁBLÁZAT (minden termék egy sorban) ---
    if True:
        st.markdown("#### 📋 Ciklus összefoglaló")
        sorok = []
        for e in eredmenyek:
            if "hiba" in e:
                sorok.append({"": "❌", "Termék": e["symbol"], "Jel-ár": "—",
                              "A ág": "hiba", "Pont": "", "B ág": "", "Állapot": e["hiba"][:60]})
                continue
            if "kihagyva" in e:
                sorok.append({"": "⏭️", "Termék": e["symbol"], "Jel-ár": "—",
                              "A ág": "kihagyva", "Pont": "", "B ág": "", "Állapot": e["kihagyva"]})
                continue
            ikon = ("🟢" if e["v_dontes"] == "VÉTEL" else
                    "🔴" if e["v_dontes"] == "ELADÁS" else
                    "🚫" if not e["guard_ok"] else "·")
            sorok.append({
                "": ikon, "Termék": e["symbol"], "Jel-ár": f"${e['ar']:.2f}",
                "A ág": e["a_dontes"], "Pont": f"{e['a_pont']}/{e['a_max_pont']}",
                "B ág": e["b_dontes"],
                "Állapot": e["vh_uzenet"] or e["guard_megj"] or e["a_megjegyzes"] or "—",
            })
        st.dataframe(pd.DataFrame(sorok), use_container_width=True, hide_index=True)
        st.caption("A teljes előzmény és a grafikonok a **dashboard.py**-ban: "
                   "`streamlit run dashboard.py --server.port 8502`")

    # --- 3. RÉSZLETEK — összecsukva, korlátozott számban ---
    if True:
        # Prioritás: előbb a jelzést adó termékek, utána a többi, max. a beállított darabszám
        rangsor = jelzesek + masik_jelzesek + [e for e in ervenyes
                                               if e["symbol"] not in _jelzett
                                               and e["symbol"] not in _masik]
        mutatando = rangsor[:reszletek_szama]
        if mutatando:
            st.markdown(f"#### 🔍 Részletek ({len(mutatando)}/{len(ervenyes)} termék)")
        for e in mutatando:
            van_jel = e["v_dontes"] in ("VÉTEL", "ELADÁS")
            cim = (f"{'🟢' if e['v_dontes']=='VÉTEL' else '🔴' if e['v_dontes']=='ELADÁS' else '📊'} "
                   f"{e['symbol']} — A: {e['a_dontes']} ({e['a_pont']}/{e['a_max_pont']}) · "
                   f"B: {e['b_dontes']}")
            with st.expander(cim, expanded=van_jel):
                c1, c2, c3, c4 = st.columns(4)
                c1.metric("Jel-ár (lezárt)", f"${e['ar']:.2f}",
                          f"élő: ${e['elo_ar']:.2f}" if e["formalodo_eldobva"] else None)
                c2.metric("RSI (14)", f"{e['rsi']:.1f}")
                c3.metric("MACD / Signal", f"{e['macd']:.2f} / {e['signal']:.2f}")
                c4.metric("SMA 20/50", f"{e['sma20']:.1f} / {e['sma50']:.1f}")
                if e["guard_megj"]:
                    st.caption(f"⚠️ Aktív korlátozás: {e['guard_megj']}")

                cA, cB = st.columns(2)
                cA.info(f"**🅰️ Pontozó szabály + vétó:** `{e['a_dontes']}` — "
                        f"{e['a_pont']}/{e['a_max_pont']} pont"
                        + (f" ({e['a_megjegyzes']})" if e["a_megjegyzes"] else "")
                        + (f"\n\nMennyiség: {e['a_qty']} | SL ${e['a_stop']} / TP ${e['a_tp']}"
                           if e["a_dontes"] != "KIVÁRÁS" else ""))
                with cA.expander("Pontozás részletei"):
                    for r in e["a_reszletek"]:
                        st.write(r)
                cB.warning(f"**🅱️ Tiszta LLM:** `{e['b_dontes']}`"
                           + (f"\n\nMennyiség: {e['b_qty']} | SL ${e['b_stop']} / TP ${e['b_tp']}"
                              if e["b_dontes"] != "KIVÁRÁS" else ""))

                if reszletes_grafikon:
                    d = e["df_teljes"]
                    fig = go.Figure(data=[go.Candlestick(
                        x=d['timestamp'], open=d['open'], high=d['high'],
                        low=d['low'], close=d['close'], name="Árfolyam")])
                    fig.add_trace(go.Scatter(x=d['timestamp'], y=d['sma20'], mode='lines',
                                             name='SMA 20', line=dict(color='#00C0F2')))
                    fig.add_trace(go.Scatter(x=d['timestamp'], y=d['sma50'], mode='lines',
                                             name='SMA 50', line=dict(color='#FFA500')))
                    fig.update_layout(yaxis_title="Ár (USD)", xaxis_rangeslider_visible=False,
                                      template="plotly_dark", height=320,
                                      margin=dict(t=10, b=10))
                    st.plotly_chart(fig, use_container_width=True)

                with st.expander("🤖 AI ügynökök válaszai"):
                    st.info(f"**📰 Fundamentális:**\n{e['funda']}")
                    st.success(f"**📈 Kvantitatív:**\n{e['kvant']}")
                    st.warning(f"**🛡️ Kockázatkezelő:**\n{e['kockazat']}")
                with st.expander("📰 Friss hírek"):
                    st.write(e["hirek"])