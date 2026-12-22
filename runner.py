# runner.py
# HEADLESS FUTTATÓ — a bot Streamlit és böngésző NÉLKÜL.
#
#   python runner.py --symbols QQQ SPY IWM --interval 300 --live
#
# MIÉRT: az app.py csak nyitott böngészőfüllel fut. Ez a daemon ugyanazt a
# döntési láncot futtatja (közös strategy-függvények!), de sima ciklusban:
# megbízhatóbb éles futás, a Streamlit marad monitornak (dashboard.py).
#
# --live nélkül CSAK JELEZ és naplóz (dry-run) — megbízást nem küld.
# Leállítás: Ctrl+C (előtte opcionálisan zárja a pozíciókat: --eod-zaras-kilepeskor)

import argparse
import os
import sys
import time
import traceback

import pandas as pd

from alpaca.trading.client import TradingClient
from alpaca.trading.requests import (MarketOrderRequest, LimitOrderRequest, TakeProfitRequest,
                                     StopLossRequest, GetOrdersRequest, ReplaceOrderRequest)
from alpaca.trading.enums import OrderSide, TimeInForce, OrderClass, QueryOrderStatus

from config import ALPACA_API_KEY, ALPACA_SECRET_KEY
from assets import TRADABLE_ASSETS, KORRELACIOS_CSOPORTOK
from backtest import fetch_data
from strategy import (add_indicators, session_ok, napi_limitek, uj_trailing_stop,
                      korrelacios_konfliktus, zaras_miatt_tiltott, ervenyes_trailing_stop,
                      tarthato_overnight, tickre_kerekit, NY_TZ, MAX_HOZAM_KORRELACIO)
from data_sources import macro_rezsim, earnings_blackout_dontes
from trade_logger import log_decision, log_equity, log_error
import position_state as pstate
import notifications as notif
import broker_info as binfo
import trade_stream as tstream
import rekonciliacio as rekon
import pipeline as pl
import crypto as cr
import jeloltek as jlt
import orders as ordr
import execution as ex
import heartbeat
import eles_zar as elz

trading = TradingClient(api_key=ALPACA_API_KEY, secret_key=ALPACA_SECRET_KEY, paper=True)

LEZART_STATUSZOK = {"filled", "canceled", "expired", "rejected", "replaced", "done_for_day"}


# ----------------------------------------------------------------------
# BRÓKER-SEGÉDEK (az app.py-val azonos viselkedés, UI nélkül)
# ----------------------------------------------------------------------
def poziciok():
    return ordr.poziciok_lekerese(trading)      # hibánál üres + .hiba = True


def szamla():
    a = trading.get_account()
    return float(a.portfolio_value), float(a.buying_power), float(a.last_equity)


def piac_nyitva():
    try:
        c = trading.get_clock()
        return bool(c.is_open), pd.Timestamp(c.next_close)
    except Exception:
        return False, None


def stop_megbizas(symbol):
    try:
        for o in trading.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN,
                                                     symbols=[symbol], nested=True)):
            for x in [o] + list(getattr(o, "legs", None) or []):
                allapot = str(getattr(x, "status", "")).lower().split(".")[-1]
                tipus = str(getattr(x, "order_type", "") or getattr(x, "type", "")).lower()
                if allapot not in LEZART_STATUSZOK and "stop" in tipus and getattr(x, "stop_price", None):
                    return x
    except Exception:
        pass
    return None


def bracket_bekuld(symbol, dontes, qty, stop, tp, limit_ar=None):
    """Belépés + stop + cél (bracket). limit_ar megadásakor LIMIT belépés.

    MIÉRT LIMIT: market megbízással minden be- és kiszálláson megfizetjük a teljes
    spreadet. Napi 2-3 trade mellett ez a napi cél jelentős hányada. Az app.py
    kezdettől limit áras belépést használ — a runner korábban NEM, ezért a két
    élő útvonal eltérő költséggel dolgozott. Most egyezik.
    """
    side = OrderSide.BUY if dontes == "VÉTEL" else OrderSide.SELL
    # GTC: ha a folyamat a napvégi zárás előtt áll le, a DAY stop lejárna éjfélkor,
    # és a pozíció védtelenül maradna reggelig (2026-08-26, TSLA). GTC-vel a
    # bróker-oldali stop az utolsó védvonal marad. (Az EOD zárás így is cancelli.)
    # client_order_id: a bot SAJÁT belépője — csak ezt törli a függő-belépő takarítás
    # (execution.elavult_belepok_torlese), a kézzel beadott megbízáshoz nem nyúl.
    kozos = dict(symbol=symbol, qty=qty, side=side, time_in_force=TimeInForce.GTC,
                 order_class=OrderClass.BRACKET,
                 take_profit=TakeProfitRequest(limit_price=tp),
                 stop_loss=StopLossRequest(stop_price=stop),
                 client_order_id=ex.bot_order_id())
    if limit_ar:
        trading.submit_order(LimitOrderRequest(limit_price=float(limit_ar), **kozos))
    else:
        trading.submit_order(MarketOrderRequest(**kozos))


def zaras(symbol, ok):
    # ZÁRÁS FOLYAMATBAN jelölés a stop-törlés ELŐTT — különben a trailing/stop-pótló
    # őr a törlés és a tényleges zárás közti résben visszateszi a stopot.
    # (Valós eset 2026-09-04: 19 másodperc önmaga elleni harc, lásd position_state.)
    pstate.zaras_indul(symbol)
    sikerult = False          # a `finally` is olvassa — a try ELŐTT kell definiálni
    try:
        for o in trading.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN, symbols=[symbol])):
            try:
                trading.cancel_order_by_id(o.id)
            except Exception:
                pass
        for _ in range(5):
            time.sleep(0.7)
            try:
                trading.close_position(symbol)
                sikerult = True
                break
            except Exception:
                continue
        if not sikerult:
            # A zárás NEM ment be (5 próbálkozás) — ezt nem naplózhatjuk zárásként,
            # és a pozíció-állapotot sem törölhetjük: a pozíció él, kell rá a trailing.
            # (Korábban ez az ág is "zárva" bejegyzést és értesítést adott.)
            log_error(symbol, f"runner zárás SIKERTELEN ({ok}) — a pozíció nyitva maradt")
            print(f"  ❌ {symbol} zárása nem sikerült ({ok})")
            return False
        pstate.torol(symbol)
        # AUDIT-NYOM: az app.py minden zárást naplóz; a runner eddig csak kiírta a
        # képernyőre. A napló nélkül utólag nem rekonstruálható, mi zárta a pozíciót.
        log_decision("A", symbol, 0, "ZÁRÁS", 0, None, None, vegrehajtva=True,
                     megjegyzes=f"pozíció zárva ({ok}) — runner")
        notif.zaras(symbol, ok)
        print(f"  🔒 {symbol} zárva ({ok})")
        return True
    except Exception as e:
        log_error(symbol, f"runner zárás hiba: {e}")
    finally:
        # SIKERES zárásnál NEM oldjuk fel azonnal: a `close_position` visszatérése
        # csak a BEFOGADÁST jelenti, a teljesülés 1-3 mp-cel később zárul le, és
        # abban a résben a pozíció stop nélkül létezik -> hamis "védtelen" riasztás
        # (2026-09-28, MSFT). A jelölést hagyjuk lejárni — az a fail-safe.
        # SIKERTELEN zárásnál viszont AZONNAL feloldjuk: a pozíció nyitva maradt,
        # attól a pillanattól kell rá a stop-védelem.
        if not sikerult:
            pstate.zaras_vege(symbol)


def _stop_ujrahorgonyzas(symbol, uj_stop):
    """A bróker-oldali stop áthelyezése a TÉNYLEGES fill-árhoz igazított szintre.
    A stream hívja belépési fillnél (trade_stream._belepes_fill).
    Az app.py azonos nevű függvényének runner-oldali párja."""
    try:
        m = stop_megbizas(symbol)
        if m is None:
            return False, "nincs élő stop megbízás — a pótló őr fogja kitenni"
        uj = tickre_kerekit(float(uj_stop), crypto=cr.is_crypto(symbol))
        trading.replace_order_by_id(m.id, ReplaceOrderRequest(stop_price=uj))
        pstate.stop_frissites(symbol, uj)
        print(f"  🎯 {symbol} stop a fill-árhoz igazítva -> {uj}")
        return True, f"stop -> {uj}"
    except Exception as e:
        return False, str(e)[:120]


def trailing_karbantartas(nyitott, trail_atr, breakeven, sl_atr):
    for symbol, p in nyitott.items():
        try:
            # Zárás alatt álló szimbólumhoz nem nyúlunk (lásd position_state.zaras_indul).
            # A jelölés lejár, tehát egy beragadt zárás nem kapcsolja ki tartósan a védelmet.
            if pstate.zarodik(symbol):
                continue
            allapot = pstate.betolt(symbol)
            if not allapot:
                continue
            allapot = pstate.extremum_frissites(symbol, float(p.current_price)) or allapot
            uj = uj_trailing_stop(allapot["oldal"], allapot["entry_price"],
                                  allapot["entry_atr"], allapot["extremum"],
                                  allapot.get("stop"), trail_atr=trail_atr,
                                  breakeven=breakeven, sl_atr=sl_atr,
                                  crypto=cr.is_crypto(symbol))
            if uj is None:
                continue
            # a piac túloldalára eső stopot a piac közelébe vágjuk (Alpaca-kompatibilis),
            # és csak a nyereség irányába mozdítunk
            uj, mozdithato = ervenyes_trailing_stop(
                uj, float(p.current_price), allapot["oldal"], allapot.get("stop"),
                crypto=cr.is_crypto(symbol))
            if not mozdithato:
                continue
            m = stop_megbizas(symbol)
            if m is None:
                log_error(symbol, "nem található élő stop megbízás a brókernél — a runner "
                                  "nem tudja húzni a stopot, ellenőrizd a pozíciót")
            else:
                trading.replace_order_by_id(m.id, ReplaceOrderRequest(stop_price=uj))
                pstate.stop_frissites(symbol, uj)
                print(f"  🔒 {symbol} stop -> {uj}")
        except Exception as e:
            log_error(symbol, f"runner trailing hiba: {e}")


def overnight_dontes(symbol, p, args):
    """EOD-nál: tartható-e a pozíció overnight? Kiszámolja a nyereséget R-ben, a tartott
    napokat és az earnings-közelséget, majd a strategy.tarthato_overnight dönt.
    Kriptót SOHA nem tart ez az ág (24/7, külön logika). Visszaad: (tartsuk, indok)."""
    if cr.is_crypto(symbol):
        return False, "kriptó — nem overnight-kérdés"
    allap = pstate.betolt(symbol)
    if not allap:
        return False, "nincs pozíció-állapot"
    entry_atr = allap.get("entry_atr") or 0.0
    R1 = args.sl_atr * entry_atr * abs(float(p.qty))            # 1R $-ban
    nyereseg_r = (float(p.unrealized_pl) / R1) if R1 > 0 else 0.0
    tartott = 0
    ido = allap.get("belepes_ido")
    if ido:
        try:
            tartott = (pd.Timestamp.now().date() - pd.Timestamp(ido).date()).days
        except Exception:
            tartott = 0
    earn = False
    try:
        # fail-closed: ha a gyorsjelentés-adat nem elérhető, nem tartjuk bent
        earn = earnings_blackout_dontes(symbol, pd.Timestamp.now(tz="UTC"),
                                        args.overnight_earnings_ora)[0]
    except Exception:
        earn = True
    return tarthato_overnight(nyereseg_r, earn, tartott,
                              min_nyereseg_r=args.overnight_min_r,
                              max_napok=args.overnight_max_napok)


# ----------------------------------------------------------------------
# EGY ELEMZÉSI KÖR
# ----------------------------------------------------------------------
def _helyi_ora_zarasig(most=None):
    """TARTALÉK: hány perc a tőzsdezárásig a New York-i óra szerint (16:00)?
    Csak akkor használjuk, ha a bróker órája nem elérhető. Nem ismeri az ünnepeket
    és a fél napos zárást — a célja, hogy a napvégi zárás SOHA ne maradjon el némán.
    (Az app.py azonos nevű függvényének párja.)  None: hétvége / kereskedési időn kívül."""
    most = pd.Timestamp.now(tz=NY_TZ) if most is None else pd.Timestamp(most).tz_convert(NY_TZ)
    if most.weekday() >= 5:
        return None
    nyitas = most.normalize() + pd.Timedelta(hours=9, minutes=30)
    zar = most.normalize() + pd.Timedelta(hours=16)
    if not (nyitas <= most <= zar):
        return None
    return (zar - most).total_seconds() / 60.0


def napvegi_ablak(nyitva, zaras_ts, eod_perc, most=None):
    """Esedékes-e a napvégi zárás? FAIL-CLOSED (2026-09-16 tanulsága, mint az appban).

    nyitva, zaras_ts: a piac_nyitva() eredménye — zaras_ts None, ha a bróker órája
    NEM elérhető. Ilyenkor nem hallgatunk: a New York-i helyi órából becsülünk.
    Visszaad: (esedékes, hátralévő_perc, forrás)
      forrás: 'naptar' | 'zarva' | 'helyi_ora' (tartalék — a hívó RIASSZON) | 'nincs'
    """
    if zaras_ts is not None:
        if not nyitva:
            return False, None, "zarva"
        z = zaras_ts if zaras_ts.tzinfo else zaras_ts.tz_localize("UTC")
        mo = pd.Timestamp.now(tz="UTC") if most is None else pd.Timestamp(most)
        if mo.tzinfo is None:
            mo = mo.tz_localize("UTC")
        hatra = (z - mo).total_seconds() / 60.0
        return (0 <= hatra <= eod_perc), hatra, "naptar"
    hatra = _helyi_ora_zarasig(most)
    if hatra is None:
        return False, None, "nincs"
    return (0 <= hatra <= eod_perc), hatra, "helyi_ora"


def profit_aktivalasi_szint(portfolio, args):
    """A napi profit-védő élesedési szintje ($) — az app.py-val azonosan:
    alapból a trade-kockázat (tőke × kockázat%) szorzója; 0 szorzónál a fix érték."""
    if args.profit_aktivalas_szorzo and args.profit_aktivalas_szorzo > 0 and portfolio > 0:
        return round(portfolio * (args.risk / 100.0) * args.profit_aktivalas_szorzo, 2)
    return args.profit_aktivalas


def screener_frissites(args):
    """A fix lista + a screener AKTUÁLIS legaktívabb papírjai (az app 15 percenként
    frissíti; a runner korábban csak induláskor kérte le). Hiba esetén a lista marad."""
    if not args.screener:
        return
    try:
        uj, _reszlet, kiszurt = binfo.screener_jeloltek(
            ALPACA_API_KEY, ALPACA_SECRET_KEY, trading, top=args.screener,
            szerint=args.screener_szerint, kizart=args.alap_symbols)
        args.symbols = list(dict.fromkeys(list(args.alap_symbols) + list(uj or [])))
        print(f"📡 Screener: {', '.join(uj) if uj else '— nincs jelölt —'}"
              + (f"  (kiszűrve {len(kiszurt)})" if kiszurt else ""))
    except Exception as e:
        print(f"📡 Screener hiba (a lista változatlan): {e}")
        log_error("SCREENER", e)


def _eletjel(args, **allapot):
    """Éles módban: az éles-zár megújítása + szívdobbanás. Az elemzési kör termékenként
    hívja, mert egy hosszú kör (sok termék, LLM) alatt a gyors ciklus nem fut — a zár
    elavulna (az app átvehetné a kereskedést), a felügyelő pedig riasztana.
    Dry-runban semmit nem ír: ott az éles bot életjelét nem szabad felülírni."""
    if not getattr(args, "live", False):
        return
    elz.frissit("runner")
    heartbeat.ir(**allapot)


# ----------------------------------------------------------------------
# EGY ELEMZÉSI KÖR
# ----------------------------------------------------------------------
def elemzesi_kor(args, rezsim):
    portfolio, buying_power, last_equity = szamla()
    log_equity(portfolio, buying_power)
    napi_pnl = portfolio - last_equity if last_equity > 0 else 0.0

    nyitva, zaras_ts = piac_nyitva()
    if not nyitva:
        print("  ⏰ a piac zárva — nincs elemzés")
        return

    lim = napi_limitek(portfolio, args.risk, args.veszt_szorzo, args.cel_szorzo)
    napi_stop = ((lim["napi_cel"] > 0 and napi_pnl >= lim["napi_cel"]) or
                 (lim["napi_max_veszteseg"] > 0 and napi_pnl <= -lim["napi_max_veszteseg"]))
    if napi_stop:
        print(f"  🛑 napi limit elérve (PnL ${napi_pnl:+,.2f}) — ma nincs új belépés")
    session = session_ok(pd.Timestamp.now(tz="UTC"))
    if not session:
        print("  ⏰ session-ablakon kívül — csak naplózás, belépés nincs")
    # Rövidített napon a fix ablak a zárás után is nyitva volna — a valós zárást nézzük
    zaras_tilt, zaras_indok = zaras_miatt_tiltott(nyitva, zaras_ts, args.eod_perc)

    nyitott = poziciok()
    lekerdezes_hiba = nyitott.hiba
    # A FÜGGŐ (még nem teljesült) bot-belépő is FOGLALT: különben a pozíció-limit
    # túlléphető, és ugyanarra a termékre második belépő is kimehetne (app.py-val azonos).
    try:
        fuggo = ex.fuggo_belepo_symbolok(trading) - set(nyitott)
    except Exception as e:
        fuggo = set()
        lekerdezes_hiba = True
        log_error("BELEPO-FUGGO", e)
    if lekerdezes_hiba:
        print("  ⚠️ a pozíciók / megbízások nem kérdezhetők le — ebben a körben nincs belépés")
    if fuggo:
        print(f"  ⏳ függő belépő: {', '.join(sorted(fuggo))}")
    jeloltek = []
    for symbol in args.symbols:
        _eletjel(args, portfolio_ertek=portfolio, nyitott_poziciok=len(nyitott),
                 broker_ok=True, piac_nyitva=True)
        try:
            # BELÉPÉSI TILALOM oka (ha van). FONTOS: tiltott terméket is ELEMZÜNK és
            # NAPLÓZUNK — az app is így tesz, és a döntési napló árfolyam-sora nélkül
            # utólag nem mérhető, mi történt a nyitott pozícióval vagy a kihagyott jellel.
            if lekerdezes_hiba:
                guard = "a nyitott pozíciók vagy megbízások nem kérdezhetők le"
            elif symbol in nyitott:
                guard = f"már van nyitott {symbol} pozíció"
            elif symbol in fuggo:
                guard = "függő belépő megbízás már van"
            elif napi_stop:
                guard = "napi limit elérve"
            elif not session:
                guard = "session-ablakon kívül"
            elif zaras_tilt:
                guard = zaras_indok
            else:
                guard = ""
            df = fetch_data(symbol, 90 if args.timeframe == "hour" else 30, args.timeframe)
            if df is None or df.empty or len(df) < 3:
                continue
            df = add_indicators(df.sort_values("timestamp").reset_index(drop=True))

            # === KANONIKUS DÖNTÉSI PIPELINE (pipeline.py) ===
            # Ugyanaz a kód fut itt, az élő appban és a szimulátorban.
            p = pl.Parameterek(
                min_score=args.min_score, allow_short=args.short, risk_pct=args.risk,
                sl_atr=args.sl_atr, tp_atr=args.tp_atr,
                max_position_pct=args.max_position_pct,
                kockazat_szorzo=rezsim["kockazat_szorzo"],
                veto_bypass_kuszob=args.veto_kuszob,
                gyertya_perc={"hour": 60, "15min": 15}.get(args.timeframe, 60),
                kripto_trend_szuro=not args.no_kripto_trend,
                konfluencia_mod=args.konfluencia_mod, irany_kuszob=args.irany_kuszob,
                rezsim_adx_kuszob=args.rezsim_adx_kuszob)

            jel = pl.szabaly_jel(df, symbol, p)
            if not jel.ervenyes:
                continue

            latest = jel.latest
            indik = {"rsi": latest["rsi"], "adx": latest["adx"], "atr": latest["atr"],
                     "atr_pct": latest["atr_pct"], "macd": latest["macd"],
                     "macd_signal": latest["signal"], "sma50": latest["sma50"],
                     "sma200": latest["sma200"], "volumen": latest["volume"],
                     "vol_atlag": latest["vol_sma20"]}

            # JELÖLTSZŰRŐ — ugyanaz, mint az appban. Ha a headless futás más
            # jelöltekkel dolgozna, a két ág eredménye nem volna összemérhető.
            if not args.nincs_jeloltszuro:
                info = binfo.eszkoz_info(trading, symbol) if not jel.is_crypto else None
                metr = jlt.metrikak(
                    symbol, jel.ar, volumen=latest["volume"], atr=jel.atr,
                    tradable=(info is None or info.get("tradable", True)),
                    shortable=(False if jel.is_crypto else binfo.shortolhato(info)))
                kuszob = (jlt.kripto_kuszobok() if jel.is_crypto else jlt.Kuszobok(
                    min_bar_forgalom=args.min_forgalom * 1e6,
                    max_atr_pct=args.max_atr_pct, min_atr_pct=args.min_atr_pct,
                    min_ar=args.min_ar))
                jok, jindok = jlt.megfelel(metr, kuszob, irany=jel.dontes)
                if not jok:
                    # A kiszűrt szabály-jel és az indikátorok a naplóba kerülnek,
                    # hogy a szűrő hatása utólag mérhető legyen (mint az appban).
                    log_decision("A", symbol, jel.ar, "KIVÁRÁS", 0, None, None,
                                 vegrehajtva=False,
                                 megjegyzes=(f"JELÖLTSZŰRŐ: {jindok}" + jlt.szabaly_jel_megjegyzes(
                                     jel.dontes, jel.pont, jel.max_pont)),
                                 pont=0, max_pont=jel.max_pont, indik=indik)
                    continue

            if jel.dontes == "KIVÁRÁS":
                log_decision("A", symbol, jel.ar, "KIVÁRÁS", megjegyzes=guard,
                             pont=jel.pont, max_pont=jel.max_pont, indik=indik)
                continue

            # Earnings-blackout (kriptóra nem értelmezett) — FAIL-CLOSED:
            # ha van Finnhub kulcs, de az adat nem jön le, NEM lépünk be.
            if not guard and args.earnings_blackout and not jel.is_crypto:
                tiltva, _bok = earnings_blackout_dontes(
                    symbol, pd.Timestamp.now(tz="UTC"), ora_elotte=args.blackout_orak)
                if tiltva:
                    print(f"  📅 {symbol} kihagyva — {_bok}")
                    guard = _bok

            # LLM-vétó (opcionális — LM Studio kell hozzá); tiltott terméknél fölösleges
            b_dontes = None
            if args.llm and not guard:
                try:
                    from connection import ask_agent
                    valasz = ask_agent("Kockazat_Kezelo",
                                       f"A {symbol} ára ${jel.ar:.2f}. "
                                       f"RSI {float(latest['rsi']):.1f}, ADX {float(latest['adx']):.1f}. "
                                       "Hozz döntést! (Formátum: DÖNTÉS: | MENNYISÉG:)")
                    t = valasz.upper()
                    b_dontes = ("VÉTEL" if "DÖNTÉS: VÉTEL" in t else
                                "ELADÁS" if "DÖNTÉS: ELADÁS" in t else "KIVÁRÁS")
                except Exception as e:
                    log_error(symbol, f"runner LLM hiba (a szabály-ág fut tovább): {e}")
                    b_dontes = None

            d = pl.vegleges_dontes(jel, portfolio, p, b_dontes)
            kesz = pl.belepesre_kesz(d) and not guard

            # A döntés-napló SOSEM jelöl végrehajtást (azt csak a kiosztás teszi) —
            # különben a compare.py / attribution.py hamis trade-eket számolna.
            log_decision("A", symbol, jel.ar, d.dontes, d.qty, d.stop, d.tp,
                         vegrehajtva=False,
                         megjegyzes="; ".join(x for x in [d.megjegyzes, guard,
                                                          "jelölt" if kesz else ""] if x),
                         pont=jel.pont, max_pont=jel.max_pont, indik=indik)
            if kesz:
                jeloltek.append(dict(symbol=symbol, dontes=d.dontes, pont=jel.pont,
                                     maxp=jel.max_pont, ar=jel.ar, atr=jel.atr,
                                     stop=d.stop, tp=d.tp, qty=d.qty, df=df,
                                     forgalom=(float(jel.ar) * float(latest["volume"])
                                               if pd.notna(latest["volume"]) else None)))
        except Exception as e:
            log_error(symbol, f"runner elemzés hiba: {e}\n{traceback.format_exc()[:400]}")

    if not jeloltek:
        return

    # rangsoros kiosztás + korreláció-szűrő (mint élesben)
    jeloltek.sort(key=lambda j: (j["pont"], j["qty"] * j["ar"]), reverse=True)
    szabad = max(0, args.max_pozicio - len(nyitott) - len(fuggo))
    foglalt = set(nyitott.keys()) | fuggo
    # Hozam-adatok a korreláció-szűrőnek: a jelöltekét már letöltöttük; a foglalt
    # (nyitott / függő) termékekét csak akkor kérjük le, ha lesz mivel összevetni.
    hozamok = {j["symbol"]: j["df"] for j in jeloltek}
    if args.max_korrelacio < 1.0:
        for s in foglalt:
            if s not in hozamok:
                try:
                    hozamok[s] = fetch_data(s, 90 if args.timeframe == "hour" else 30,
                                            args.timeframe)
                except Exception as e:
                    log_error(s, f"runner korreláció-adat: {e}")

    # MŰSZEREZÉS — az app.py-val azonos napló-nyomok (KIOSZTÁS-START, "KIOSZTÁS: ok",
    # "végrehajtva, rangsor i/n"), hogy a heti elemzés ugyanúgy olvassa a runner futását.
    def _kiosztas_naplo(j, ok):
        log_decision("A", j["symbol"], j["ar"], j["dontes"], j["qty"], j["stop"], j["tp"],
                     vegrehajtva=False, megjegyzes=f"KIOSZTÁS: {ok}",
                     pont=j["pont"], max_pont=j["maxp"])

    log_decision("A", "—", 0, "KIOSZTÁS-START", len(jeloltek), None, None, vegrehajtva=False,
                 megjegyzes=(f"{len(jeloltek)} jelölt · {szabad} szabad hely · "
                             f"éles={bool(args.live)} · nyitott={len(foglalt)} — runner"))

    for rang, j in enumerate(jeloltek, 1):
        if szabad <= 0:
            _kiosztas_naplo(j, f"pozíció-limit betelt ({rang}. rangsor)")
            continue
        konfl, konfl_ok = korrelacios_konfliktus(j["symbol"], foglalt, KORRELACIOS_CSOPORTOK,
                                                 hozamok=hozamok,
                                                 max_korrelacio=args.max_korrelacio)
        if konfl:
            print(f"  ⛓️ {j['symbol']} kihagyva — {konfl_ok}")
            _kiosztas_naplo(j, konfl_ok)
            continue
        # eszköz-ellenőrzés (shortolható? kereskedhető?)
        eng, indok = binfo.belepes_engedelyezett(trading, j["symbol"], j["dontes"])
        if not eng:
            print(f"  🚷 {j['symbol']} kihagyva — {indok}")
            _kiosztas_naplo(j, indok)
            continue
        # --- SPREAD-SZŰRŐ + LIMIT ÁR (ugyanaz, mint az app.py-ban) ---
        # KORÁBBAN HIÁNYZOTT A RUNNERBŐL: a 8 kockázati őr egyike nem futott le itt,
        # és market megbízással minden trade megfizette a teljes spreadet. A quote-ot
        # megbízhatósági vizsgálat elé tesszük — csak hihető mérés vétózhat.
        _limit = None
        if not args.nincs_spread_szuro or not args.nincs_limit or not args.nincs_drift_szuro:
            _quote = ex.get_quote(j["symbol"], ALPACA_API_KEY, ALPACA_SECRET_KEY)
            if not args.nincs_spread_szuro:
                _sok, _sindok = ex.spread_ok(_quote, j["atr"],
                                             max_spread_atr_pct=args.max_spread_atr,
                                             referencia_ar=j["ar"],
                                             bar_forgalom=j.get("forgalom"))
                if not _sok:
                    print(f"  📏 {j['symbol']} kihagyva — {_sindok}")
                    _kiosztas_naplo(j, _sindok)
                    continue
            # DRIFT-KAPU: elavult-e a jel? (a gyertyazáró árhoz képest hol jár az élő ár)
            if not args.nincs_drift_szuro:
                _dok, _dindok = ex.drift_ok(_quote, j["ar"], j["atr"],
                                            max_drift_atr_pct=args.max_drift_atr,
                                            referencia_ar=j["ar"],
                                            bar_forgalom=j.get("forgalom"))
                if not _dok:
                    print(f"  ⏳ {j['symbol']} kihagyva — {_dindok}")
                    _kiosztas_naplo(j, _dindok)
                    continue
            if not args.nincs_limit:
                _limit, _ = ex.belepesi_limit_ar(_quote, j["dontes"], ex.MOD_MID,
                                                 symbol=j["symbol"], atr=j["atr"],
                                                 referencia_ar=j["ar"],
                                                 bar_forgalom=j.get("forgalom"))

        if not args.live:
            print(f"  💤 [DRY-RUN] {j['symbol']} {j['dontes']} {j['qty']} db @ ${j['ar']:.2f} "
                  f"({j['pont']}/{j['maxp']})" + (f" limit ${_limit}" if _limit else " (market)"))
            _kiosztas_naplo(j, f"DRY-RUN — megbízás NEM ment be, rangsor {rang}/{len(jeloltek)}"
                               + (f", limit {_limit}" if _limit else ", market"))
            szabad -= 1                      # a körön belül úgy osztunk, mintha bement volna
            foglalt.add(j["symbol"])
            continue
        try:
            bracket_bekuld(j["symbol"], j["dontes"], j["qty"], j["stop"], j["tp"], _limit)
            # sl_atr és jel_ar ELTÉVE — enélkül a stop fill utáni újrahorgonyzása
            # NÉMÁN kimaradna (trade_stream._belepes_fill ebből számol). Az app.py
            # ugyanezt menti; a két útnak azonosan kell viselkednie.
            pstate.belepes_mentese(j["symbol"], "long" if j["dontes"] == "VÉTEL" else "short",
                                   j["ar"], j["atr"], j["stop"],
                                   sl_atr=args.sl_atr, jel_ar=j["ar"], horgony="jel")
            log_decision("A", j["symbol"], j["ar"], j["dontes"], j["qty"], j["stop"], j["tp"],
                         vegrehajtva=True,
                         megjegyzes=f"végrehajtva, rangsor {rang}/{len(jeloltek)} — runner",
                         pont=j["pont"], max_pont=j["maxp"])
            notif.belepes(j["symbol"], j["dontes"], j["qty"], j["ar"], j["stop"], j["tp"], ag="A")
            print(f"  ✅ {j['symbol']} {j['dontes']} {j['qty']} db @ ${j['ar']:.2f}")
            szabad -= 1
            foglalt.add(j["symbol"])
        except Exception as e:
            log_error(j["symbol"], f"runner megbízás hiba: {e}")
            _kiosztas_naplo(j, f"MEGBÍZÁSI HIBA: {str(e)[:120]}")
            notif.hiba(j["symbol"], e)


def _konzol_utf8():
    """A kiírások ékezetet és emojit tartalmaznak. Windows alatt, ha a kimenet fájlba
    vagy régi kódlapú konzolra megy, a print() UnicodeEncodeError-ral elszállna — egy
    KIÍRÁS miatt nem állhat meg a kereskedés."""
    for folyam in (sys.stdout, sys.stderr):
        try:
            folyam.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main():
    _konzol_utf8()
    ap = argparse.ArgumentParser(description="Headless kereskedő daemon (Streamlit nélkül).")
    ap.add_argument("--symbols", nargs="+", default=["QQQ", "SPY", "IWM"],
                    choices=list(TRADABLE_ASSETS.keys()))
    ap.add_argument("--screener", type=int, default=0,
                    help="N legaktívabb papír hozzávétele a screenerből (0 = ki)")
    ap.add_argument("--screener-szerint", default="trades", choices=["trades", "volume"])
    ap.add_argument("--nincs-jeloltszuro", action="store_true",
                    help="A likviditási jelöltszűrő kikapcsolása (nem ajánlott)")
    ap.add_argument("--min-forgalom", type=float, default=20.0,
                    help="Min. gyertya-dollárforgalom millióban (alap: 20)")
    ap.add_argument("--max-atr-pct", type=float, default=4.0,
                    help="Max. ATR az ár %%-ában (alap: 4)")
    ap.add_argument("--min-ar", type=float, default=5.0,
                    help="Min. részvényár dollárban (alap: 5)")
    ap.add_argument("--min-atr-pct", type=float, default=jlt.MIN_ATR_PCT, dest="min_atr_pct",
                    help="Min. ATR az ár %%-ában (alap: 0.45, 15 perces gyertyára kalibrálva; "
                         "0 = ki). Túl csendes papíron a stop túl közel kerül az árhoz — "
                         "a kiszűrt jel a naplóba kerül ('szabály-jel: ...').")
    ap.add_argument("--no-stream", action="store_true",
                    help="A valós idejű trade_updates stream kikapcsolása")
    ap.add_argument("--timeframe", default="hour", choices=["hour", "15min"])
    ap.add_argument("--interval", type=int, default=300, help="Elemzési ciklus (mp)")
    ap.add_argument("--gyors", type=int, default=20, help="Pozíció-karbantartás (mp)")
    ap.add_argument("--min-score", type=int, default=6,
                    help="belépési pontszám-küszöb (a visszamérés szerint 6 a legjobb)")
    ap.add_argument("--no-kripto-trend", action="store_true",
                    help="a kriptó trend-szűrő kikapcsolása (alapból be: csak emelkedő SMA200 felett)")
    ap.add_argument("--nincs-spread-szuro", action="store_true", dest="nincs_spread_szuro",
                    help="a spread-szűrő kikapcsolása (NEM ajánlott — széles spreadnél a trade "
                         "már induláskor veszteségben van)")
    ap.add_argument("--max-spread-atr", type=float, default=10.0, dest="max_spread_atr",
                    help="max. spread az ATR %%-ában (alap: 10, mint az appban)")
    ap.add_argument("--nincs-limit", action="store_true", dest="nincs_limit",
                    help="limit helyett MARKET belépés (NEM ajánlott — megfizeti a teljes spreadet)")
    ap.add_argument("--nincs-drift-szuro", action="store_true", dest="nincs_drift_szuro",
                    help="a drift-szűrő kikapcsolása (NEM ajánlott — az elavult jelre való "
                         "belépés elrontja a tervezett kockázatot)")
    ap.add_argument("--max-drift-atr", type=float, default=ex.MAX_JEL_DRIFT_ATR_PCT,
                    dest="max_drift_atr",
                    help="max. jel-drift az ATR %%-ában (alap: 50, mint az appban)")
    ap.add_argument("--konfluencia-mod", choices=["6/6", "kapu_2_3", "auto"], default="kapu_2_3",
                    dest="konfluencia_mod",
                    help="belépési modell: '6/6' (alap, mind a 6 jel szavaz); 'kapu_2_3' "
                         "(ADX/volatilitás/volumen KEMÉNY SZŰRŐ, csak SMA50/200+RSI szavaz, elég 2/3); "
                         "'auto' (rezsim-váltó: erős trendben 2/3, oldalazásban 6/6). "
                         "A kapu_2_3/auto kísérleti: idén jobb, de nagyobb szórású — előbb PAPER!")
    # ALAP 2026-11-07-től: 3 (csak 3/3-as jel) — az app.py-val azonos; indoklás: strategia_elemzes/
    ap.add_argument("--irany-kuszob", type=int, default=3, dest="irany_kuszob",
                    help="kapu_2_3/auto trend-ágban: hány irányos jel kell (1..3; alap: 3 = ekvivalens a 6/6-tal; "
                         "2 = a nyári lazítás, a futási adatok szerint a leggyengébb jelekkel)")
    ap.add_argument("--rezsim-adx-kuszob", type=float, default=25.0, dest="rezsim_adx_kuszob",
                    help="csak 'auto' módban: e ADX felett erős trend (lazább 2/3), alatta szigorú 6/6")
    ap.add_argument("--no-profit-vedelem", action="store_true",
                    help="a napi profit-védő (trailing give-back) kikapcsolása")
    ap.add_argument("--profit-aktivalas-szorzo", type=float, default=1.0,
                    dest="profit_aktivalas_szorzo",
                    help="a profit-védő a trade-kockázat (tőke × kockázat%%) ennyiszeresénél "
                         "élesedik (alap: 1.0, mint az appban); 0 = a fix --profit-aktivalas érvényes")
    ap.add_argument("--profit-aktivalas", type=float, default=150.0,
                    help="e napi profit felett élesedik a profit-védő ($, alap: 150)")
    ap.add_argument("--profit-megtart", type=float, default=50.0,
                    help="a napi csúcs ennyi %%-a alá esve kiszáll (alap: 50)")
    ap.add_argument("--profit-folytatas", action="store_true",
                    help="FOLYTATÁS mód: a profit-védő zár + csúcs-újraélesítés, de a nap MEGY tovább (nincs napi leállás)")
    ap.add_argument("--veto-kuszob", type=int, default=5)
    ap.add_argument("--llm", action="store_true", help="LLM-vétó bekapcsolása (LM Studio kell)")
    ap.add_argument("--short", action="store_true", default=True)
    ap.add_argument("--risk", type=float, default=1.0)
    ap.add_argument("--sl-atr", type=float, default=2.0)
    ap.add_argument("--tp-atr", type=float, default=4.0)
    ap.add_argument("--trail-atr", type=float, default=3.0)
    ap.add_argument("--max-position-pct", type=float, default=25.0)
    ap.add_argument("--max-pozicio", type=int, default=3)
    ap.add_argument("--max-korrelacio", type=float, default=MAX_HOZAM_KORRELACIO,
                    dest="max_korrelacio",
                    help="hozam-korreláció küszöb (|ρ|): efelett két termék 'ugyanaz a fogadás' "
                         "(alap: 0.97; 1.0 = csak a fix alaptermék-térkép és a csoportok)")
    ap.add_argument("--belepo-max-var", type=int, default=ex.BOT_BELEPO_MAX_VAR_MP,
                    dest="belepo_max_var",
                    help="ennyi mp alatt SEMMIT nem teljesült limit-belépő törlődik "
                         "(stop- és cél-lábbal együtt; alap: 90)")
    ap.add_argument("--veszt-szorzo", type=float, default=3.0)
    ap.add_argument("--cel-szorzo", type=float, default=4.0)
    ap.add_argument("--earnings-blackout", action="store_true", default=True)
    ap.add_argument("--blackout-orak", type=int, default=24)
    # 25 perc, mint az appban (2026-09-16: a 10 perces ablak egyetlen kihagyott köre
    # éjszakára bent hagyott egy pozíciót).
    ap.add_argument("--eod-perc", type=int, default=25,
                    help="Napvégi zárás ennyi perccel a piaczárás előtt (alap: 25)")
    ap.add_argument("--leallas-zaras-utan", action="store_true", dest="leallas_zaras_utan",
                    help="ÜTEMEZETT futáshoz: a tőzsdezárás után a runner magától kilép "
                         "(másnap az ütemező újraindítja)")
    ap.add_argument("--max-futas-ora", type=float, default=0.0, dest="max_futas_ora",
                    help="biztonsági korlát ütemezett futáshoz: ennyi óra után zárt piacon "
                         "kilép (pl. ünnepnapon, amikor a piac ki sem nyit); 0 = nincs korlát")
    ap.add_argument("--eroltet", action="store_true",
                    help="éles indulás akkor is, ha egy másik éles bot zárja friss "
                         "(NEM ajánlott: két éles bot duplán köt)")
    # --- OVERNIGHT / SWING TARTÁS (alapból KI; NEM visszamért üzemmód, gap-kockázat!) ---
    ap.add_argument("--overnight-tartas", action="store_true",
                    help="EOD-nál az erős NYERŐ részvény-pozíciókat overnight tartja (swing). Alap: KI.")
    ap.add_argument("--overnight-min-r", type=float, default=1.0,
                    help="ennyi R nyereség felett tartható overnight (alap: 1.0)")
    ap.add_argument("--overnight-max-napok", type=int, default=3,
                    help="max ennyi napig tartható egy pozíció (alap: 3)")
    ap.add_argument("--overnight-max-db", type=int, default=1,
                    help="max ennyi pozíció tartható egyszerre overnight (alap: 1)")
    ap.add_argument("--overnight-earnings-ora", type=int, default=48,
                    help="ha earnings ennyi órán belül van, NEM tartható overnight (alap: 48)")
    ap.add_argument("--live", action="store_true",
                    help="TÉNYLEGES (papír) megbízások. Nélküle dry-run: csak jelez.")
    args = ap.parse_args()

    eles = bool(args.live)
    args.alap_symbols = list(args.symbols)

    if not eles:
        # ══ DRY-RUN = CSAK OLVAS ══
        # Semmit nem módosít a brókernél (nincs megbízás, stop-mozgatás, zárás), és a
        # naplót KÜLÖN mappába írja (logs/dryrun) — így futhat az éles app MELLETT
        # összehasonlításra, anélkül hogy összekeverné annak naplóját, szívdobbanását
        # vagy pozíció-állapotát.
        import trade_logger
        trade_logger.LOG_DIR = os.path.join(trade_logger.LOG_DIR, "dryrun")
        args.no_stream = True
        print(f"💤 DRY-RUN: csak jelez. Napló: {trade_logger.LOG_DIR}")
    else:
        # ══ EGYPÉLDÁNYOS ÉLES-ZÁR ══ — két éles bot (app + runner) duplán kötne.
        masik = elz.masik_eles_bot()
        if masik and not args.eroltet:
            uz = (f"Már fut egy ÉLES bot ({masik.get('forras')}, PID {masik.get('pid')}, "
                  f"{masik.get('kor_mp', 0):.0f} mp-e frissített) — a runner NEM indul el. "
                  "Kapcsold ki az appban az éles végrehajtást, vagy zárd be az appot.")
            print(f"⛔ {uz}")
            log_error("ELES-ZAR", uz, throttle=False)
            notif.ertesit("⛔ A runner nem indult el", uz)
            return 3
        elz.frissit("runner")

    # Screener: a nap legaktívabb papírjai a fix lista MELLÉ (15 percenként frissül)
    screener_frissites(args)

    # WebSocket trade_updates stream: valós idejű kitöltés-értesítés.
    # Ez szünteti meg a "megbízás bement, de a pozíció még nem látszik" versenyhelyzetet.
    if not args.no_stream:
        # A stop ÚJRAHORGONYZÁSA a tényleges fill-árhoz — az app.py-val azonos
        # viselkedés. FONTOS: a `trailing_karbantartas` ezt NEM tudná pótolni,
        # mert az csak a NYERESÉG irányába mozdít; egy kedvezőtlen irányú
        # újrahorgonyzás enélkül némán elmaradna.
        tstream.set_stop_modosito(_stop_ujrahorgonyzas)
        if tstream.indit(paper=True):
            print("📡 trade_updates stream indul (valós idejű kitöltés-értesítés)")

    print(f"🤖 Runner indul — {args.symbols} | {args.timeframe} | "
          f"{'ÉLES (papír)' if eles else 'DRY-RUN'} | ciklus {args.interval}s")
    if eles:
        notif.ertesit("🤖 Runner elindult", f"{', '.join(args.symbols)} | éles")

    utolso_elemzes = 0.0
    utolso_screener = time.time()
    indulas = time.time()
    rezsim = macro_rezsim()
    rezsim_frissitve = time.time()
    napi = {"datum": None, "csucs": 0.0, "kilepett": False}   # profit-védő állapot
    eod_held = {"datum": None, "symbols": set()}              # overnight-bejelentés (spam ellen)
    eod_tartalek_nap = None                                   # tartalék-óra riasztás (naponta 1x)
    latta_nyitva = False
    portfolio_utolso = None
    kilepes_ok = None

    try:
        while True:
            most = time.time()
            # A BRÓKER ÓRÁJA: zaras_ts None = az óra NEM elérhető (hálózat/API).
            nyitva, zaras_ts = piac_nyitva()
            ora_elerheto = zaras_ts is not None
            latta_nyitva = latta_nyitva or nyitva
            # gyors kör: pozíciók + trailing + napvégi zárás
            nyitott = poziciok()

            if eles:
                elz.frissit("runner")
                if not nyitott.hiba:          # ismeretlen állapotnál nem takarítunk
                    pstate.tisztitas(set(nyitott.keys()))
                # SZÍVDOBBANÁS minden gyors körben (korábban csak elemzési körönként,
                # ~5 percenként — az a felügyelő 300 mp-es határán táncolt).
                heartbeat.ir(portfolio_ertek=portfolio_utolso, nyitott_poziciok=len(nyitott),
                             broker_ok=ora_elerheto and not nyitott.hiba,
                             piac_nyitva=(nyitva if ora_elerheto else None))

            # REST-REKONCILIÁCIÓ: a stream által (pl. zombi-kapcsolat miatt) kihagyott
            # kilépések pótlása + kényszerített újracsatlakozás. Throttle-olt (~45 mp).
            if not args.no_stream and not nyitott.hiba:
                try:
                    rekon.ellenoriz(trading, nyitott, paper=True)
                except Exception as e:
                    log_error("REKONCILIACIO", e)

            # --- NAPI PROFIT-VÉDŐ (trailing give-back) ---
            if not args.no_profit_vedelem:
                try:
                    _p, _bp, _le = szamla()
                    portfolio_utolso = _p
                    _pnl = _p - _le if _le > 0 else 0.0
                    _ma = pd.Timestamp.now().date()
                    if napi["datum"] != _ma:
                        napi.update(datum=_ma, csucs=_pnl, kilepett=False)
                    napi["csucs"] = max(napi["csucs"], _pnl)
                    from strategy import profit_vedelem_stop
                    _ki, _kuszob = profit_vedelem_stop(_pnl, napi["csucs"],
                                                       profit_aktivalasi_szint(_p, args),
                                                       args.profit_megtart)
                    if _ki and not napi["kilepett"] and not eles:
                        if nyitott:
                            print(f"  💤 [DRY-RUN] a profit-védő most zárna "
                                  f"(csúcs +${napi['csucs']:.0f}, most +${_pnl:.0f})")
                        napi["csucs"] = _pnl
                    elif _ki and not napi["kilepett"]:
                        for s in list(nyitott.keys()):
                            zaras(s, "profit-védő kiszállás")
                        nyitott = poziciok()
                        if args.profit_folytatas:
                            # ZÁR + ÚJRAÉLESÍT: a csúcs a mostani szintre áll, a nap MEGY tovább.
                            # Az újraélesítés akadályozza meg, hogy minden körben újra kioldjon (churn).
                            napi["csucs"] = _pnl
                            print(f"  🛡️ PROFIT-VÉDŐ: pozíciók zárva (+${_pnl:.0f} bebiztosítva), "
                                  f"csúcs újraélesítve — a nap FOLYTATÓDIK")
                            notif.ertesit("🛡️ Profit-védő zárás",
                                          f"Pozíciók zárva (+${_pnl:.0f}); a kereskedés folytatódik.")
                        else:
                            napi["kilepett"] = True
                            print(f"  🛡️ PROFIT-VÉDŐ: csúcs +${napi['csucs']:.0f}, "
                                  f"küszöb ${_kuszob:.0f}, most +${_pnl:.0f} — kiszállás + leállás")
                            notif.ertesit("🛡️ Profit-védő kiszállás",
                                          f"Napi csúcs +${napi['csucs']:.0f} alá esett — pozíciók zárva, ma nincs több belépés.")
                except Exception as e:
                    log_error("PROFIT-VEDELEM", e)

            # NEM TELJESÜLT BELÉPŐK — időkorlát (csak éles módban: dry-run nem ad be
            # megbízást). Valós eset: 2026-10-21 MSTR, lásd execution.elavult_belepok_torlese.
            if eles:
                try:
                    for t in ex.elavult_belepok_torlese(
                            trading, args.belepo_max_var,
                            ok=f"{args.belepo_max_var} mp alatt nem teljesült",
                            forras="runner"):
                        print(f"  ❎ {t['symbol']} belépő törölve — "
                              f"{args.belepo_max_var} mp alatt nem teljesült")
                        notif.ertesit(f"❎ Belépő törölve: {t['symbol']}",
                                      f"A limit-belépő {args.belepo_max_var} mp alatt nem "
                                      "teljesült — nem jött létre pozíció.")
                except Exception as e:
                    log_error("BELEPO-TORLES", e)

            # --- NAPVÉGI ABLAK — FAIL-CLOSED: ha a bróker órája nem elérhető, a
            # New York-i helyi órából becsülünk, és ezt HANGOSAN jelezzük. ---
            eod_most, hatra, eod_forras = napvegi_ablak(nyitva, zaras_ts, args.eod_perc)
            if eod_forras == "helyi_ora" and nyitott:
                _uz = (f"a bróker órája NEM elérhető — a napvégi zárás a HELYI órából becsülve "
                       f"({hatra:.0f} perc a feltételezett zárásig), {len(nyitott)} nyitott pozíció")
                print(f"  ⚠️ {_uz}")
                log_error("NAPVÉGI-ZÁRÁS", _uz)
                if eod_tartalek_nap != pd.Timestamp.now().date():
                    eod_tartalek_nap = pd.Timestamp.now().date()
                    notif.hiba("NAPVÉGI-ZÁRÁS", _uz)

            if eles and eod_most:
                # éjszakára függő belépő sem maradhat (pozíció NÉLKÜL is takarítunk)
                try:
                    for t in ex.elavult_belepok_torlese(trading, 0, ok="napvégi takarítás",
                                                        forras="runner"):
                        print(f"  🌙 {t['symbol']} függő belépő törölve (napvégi takarítás)")
                except Exception as e:
                    log_error("BELEPO-TORLES", e)

            if nyitott and eles:
                trailing_karbantartas(nyitott, args.trail_atr, True, args.sl_atr)
                if eod_most:
                    _ma = pd.Timestamp.now().date()
                    if eod_held["datum"] != _ma:
                        eod_held.update(datum=_ma, symbols=set())
                    held = 0
                    for s, p in list(nyitott.items()):
                        if cr.is_crypto(s):
                            continue      # kriptó 24/7 — nincs napvégi zárás
                        # OVERNIGHT: az erős nyerőt (max_db-ig) bent hagyjuk, a többit zárjuk
                        if args.overnight_tartas and held < args.overnight_max_db:
                            tart, indok = overnight_dontes(s, p, args)
                            if tart:
                                held += 1
                                if s not in eod_held["symbols"]:
                                    eod_held["symbols"].add(s)
                                    print(f"  🌙 OVERNIGHT tartás: {s} — {indok}")
                                    notif.ertesit(f"🌙 Overnight tartás: {s}", indok)
                                continue
                        zaras(s, "napvégi zárás")
            elif nyitott and eod_most and eod_held["datum"] != pd.Timestamp.now().date():
                eod_held["datum"] = pd.Timestamp.now().date()
                print(f"  💤 [DRY-RUN] napvégi zárás lenne most: {', '.join(nyitott)}")

            # --- ÜTEMEZETT FUTÁS: kilépés a tőzsdezárás után ---
            piac_biztosan_zarva = ((ora_elerheto and not nyitva) or
                                   (not ora_elerheto and _helyi_ora_zarasig() is None))
            if args.leallas_zaras_utan and latta_nyitva and ora_elerheto and not nyitva:
                kilepes_ok = "tőzsdezárás"
            elif (args.max_futas_ora and (most - indulas) > args.max_futas_ora * 3600
                  and piac_biztosan_zarva):
                kilepes_ok = f"elérte a {args.max_futas_ora:g} órás futási korlátot (zárt piac)"
            if kilepes_ok:
                bent = [s for s in poziciok() if not cr.is_crypto(s)] if eles else []
                if bent:
                    # A 2026-09-16-i tanulság: ez NEM maradhat néma.
                    _uz = (f"A PIAC BEZÁRT, de {len(bent)} részvény-pozíció NYITVA maradt: "
                           f"{', '.join(bent)}. Innentől csak a bróker-oldali (GTC) stop véd, "
                           "azt a nyitási gap átugorhatja. A runner kilép; holnap az ütemezett "
                           "indulás átveszi a pozíciót.")
                    print(f"  🚨 {_uz}")
                    log_error("NAPVÉGI-ZÁRÁS", _uz, throttle=False)
                    notif.hiba("NAPVÉGI-ZÁRÁS", _uz)
                break

            # makró rezsim frissítése félóránként
            if most - rezsim_frissitve > 1800:
                rezsim = macro_rezsim()
                rezsim_frissitve = most

            # screener-frissítés 15 percenként, nyitott piacon (mint az appban)
            if args.screener and nyitva and most - utolso_screener > 900:
                screener_frissites(args)
                utolso_screener = most

            # elemzési kör (a profit-védő kiszállás után ma már nincs új belépés)
            if most - utolso_elemzes >= args.interval:
                if napi.get("kilepett"):
                    print(f"[{pd.Timestamp.now():%H:%M:%S}] profit-védő aktív — ma nincs új belépés")
                else:
                    print(f"\n[{pd.Timestamp.now():%H:%M:%S}] elemzési kör "
                          f"(rezsim: {rezsim['rezsim']}, szorzó {rezsim['kockazat_szorzo']})")
                    try:
                        elemzesi_kor(args, rezsim)
                    except Exception as e:
                        # Egy hibás kör (pl. hálózati kiesés a számla-lekérésnél) NEM
                        # állíthatja meg a daemont: a pozíciókezelés és a napvégi zárás
                        # a gyors körben fut tovább.
                        print(f"  ⚠️ elemzési kör hiba: {e}")
                        log_error("ELEMZESI-KOR", f"{e}\n{traceback.format_exc()[:400]}")
                utolso_elemzes = time.time()

            time.sleep(args.gyors)
    except KeyboardInterrupt:
        kilepes_ok = "kézi leállítás (Ctrl+C)"

    print(f"\n👋 Runner leáll — {kilepes_ok}.")
    tstream.leallit()
    if eles:
        heartbeat.ir(portfolio_ertek=portfolio_utolso, statusz="leáll")
        elz.felold()
        notif.ertesit("👋 Runner leállt", f"Ok: {kilepes_ok}.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as _e:
        # VÁRATLAN ÖSSZEOMLÁS: ne vesszen el nyom nélkül (ütemezett futásnál nincs,
        # aki a konzolt nézze). Napló + értesítés, a zár elengedése, hibakód az
        # indító szkriptnek (az újraindítja). A szívdobbanást NEM állítjuk 'leáll'-ra:
        # elavul, és a felügyelő riaszt.
        _nyom = traceback.format_exc()
        print(_nyom, file=sys.stderr)
        try:
            log_error("RUNNER-OSSZEOMLAS", f"{_e}\n{_nyom[-1500:]}", throttle=False)
            notif.hiba("RUNNER", f"A runner váratlan hibával leállt: {_e}")
        except Exception:
            pass
        elz.felold()
        sys.exit(1)
