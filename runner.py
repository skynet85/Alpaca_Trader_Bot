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
import time
import traceback

import pandas as pd

from alpaca.trading.client import TradingClient
from alpaca.trading.requests import (MarketOrderRequest, TakeProfitRequest, StopLossRequest,
                                     GetOrdersRequest, ReplaceOrderRequest)
from alpaca.trading.enums import OrderSide, TimeInForce, OrderClass, QueryOrderStatus

from config import ALPACA_API_KEY, ALPACA_SECRET_KEY
from assets import TRADABLE_ASSETS, KORRELACIOS_CSOPORTOK
from backtest import fetch_data
from strategy import (add_indicators, session_ok, napi_limitek, uj_trailing_stop,
                      korrelacios_konfliktus, blackout_aktiv, NY_TZ)
from data_sources import macro_rezsim, earnings_datumok
from trade_logger import log_decision, log_equity, log_error
import position_state as pstate
import notifications as notif
import broker_info as binfo
import trade_stream as tstream
import pipeline as pl
import crypto as cr
import jeloltek as jlt

trading = TradingClient(api_key=ALPACA_API_KEY, secret_key=ALPACA_SECRET_KEY, paper=True)

LEZART_STATUSZOK = {"filled", "canceled", "expired", "rejected", "replaced", "done_for_day"}


# ----------------------------------------------------------------------
# BRÓKER-SEGÉDEK (az app.py-val azonos viselkedés, UI nélkül)
# ----------------------------------------------------------------------
def poziciok():
    try:
        return {p.symbol: p for p in trading.get_all_positions()}
    except Exception:
        return {}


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


def bracket_bekuld(symbol, dontes, qty, stop, tp):
    side = OrderSide.BUY if dontes == "VÉTEL" else OrderSide.SELL
    trading.submit_order(MarketOrderRequest(
        symbol=symbol, qty=qty, side=side, time_in_force=TimeInForce.DAY,
        order_class=OrderClass.BRACKET,
        take_profit=TakeProfitRequest(limit_price=tp),
        stop_loss=StopLossRequest(stop_price=stop)))


def zaras(symbol, ok):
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
                break
            except Exception:
                continue
        pstate.torol(symbol)
        notif.zaras(symbol, ok)
        print(f"  🔒 {symbol} zárva ({ok})")
    except Exception as e:
        log_error(symbol, f"runner zárás hiba: {e}")


def trailing_karbantartas(nyitott, trail_atr, breakeven, sl_atr):
    for symbol, p in nyitott.items():
        try:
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
            m = stop_megbizas(symbol)
            if m is not None:
                trading.replace_order_by_id(m.id, ReplaceOrderRequest(stop_price=uj))
                pstate.stop_frissites(symbol, uj)
                print(f"  🔒 {symbol} stop -> {uj}")
        except Exception as e:
            log_error(symbol, f"runner trailing hiba: {e}")


# ----------------------------------------------------------------------
# EGY ELEMZÉSI KÖR
# ----------------------------------------------------------------------
def elemzesi_kor(args, rezsim):
    portfolio, buying_power, last_equity = szamla()
    log_equity(portfolio, buying_power)
    napi_pnl = portfolio - last_equity if last_equity > 0 else 0.0

    lim = napi_limitek(portfolio, args.risk, args.veszt_szorzo, args.cel_szorzo)
    napi_stop = ((lim["napi_cel"] > 0 and napi_pnl >= lim["napi_cel"]) or
                 (lim["napi_max_veszteseg"] > 0 and napi_pnl <= -lim["napi_max_veszteseg"]))
    if napi_stop:
        print(f"  🛑 napi limit elérve (PnL ${napi_pnl:+,.2f}) — ma nincs új belépés")
        return

    nyitva, _ = piac_nyitva()
    session = session_ok(pd.Timestamp.now(tz="UTC"))
    if not (nyitva and session):
        print(f"  ⏰ piac/session zárva (nyitva={nyitva}, session={session})")
        return

    nyitott = poziciok()
    jeloltek = []
    for symbol in args.symbols:
        try:
            if symbol in nyitott:
                continue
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
                kripto_trend_szuro=not args.no_kripto_trend)

            jel = pl.szabaly_jel(df, symbol, p)
            if not jel.ervenyes:
                continue

            latest = jel.latest

            # JELÖLTSZŰRŐ — ugyanaz, mint az appban. Ha a headless futás más
            # jelöltekkel dolgozna, a két ág eredménye nem volna összemérhető.
            if not args.nincs_jeloltszuro:
                info = binfo.eszkoz_info(trading, symbol) if not jel.is_crypto else None
                metr = jlt.metrikak(
                    symbol, jel.ar, volumen=latest["volume"], atr=jel.atr,
                    tradable=(info is None or info.get("tradable", True)),
                    shortable=(False if jel.is_crypto else bool(info and info.get("shortable"))))
                kuszob = (jlt.kripto_kuszobok() if jel.is_crypto else jlt.Kuszobok(
                    min_bar_forgalom=args.min_forgalom * 1e6,
                    max_atr_pct=args.max_atr_pct, min_ar=args.min_ar))
                jok, jindok = jlt.megfelel(metr, kuszob, irany=jel.dontes)
                if not jok:
                    log_decision("A", symbol, jel.ar, "KIVÁRÁS", 0, None, None,
                                 vegrehajtva=False,
                                 megjegyzes=f"JELÖLTSZŰRŐ: {jindok}",
                                 pont=0, max_pont=jel.max_pont)
                    continue
            indik = {"rsi": latest["rsi"], "adx": latest["adx"], "atr": latest["atr"],
                     "atr_pct": latest["atr_pct"], "macd": latest["macd"],
                     "macd_signal": latest["signal"], "sma50": latest["sma50"],
                     "sma200": latest["sma200"], "volumen": latest["volume"],
                     "vol_atlag": latest["vol_sma20"]}

            if jel.dontes == "KIVÁRÁS":
                log_decision("A", symbol, jel.ar, "KIVÁRÁS",
                             pont=jel.pont, max_pont=jel.max_pont, indik=indik)
                continue

            # Earnings-blackout (kriptóra nem értelmezett)
            if args.earnings_blackout and not jel.is_crypto:
                tiltva, _ok = blackout_aktiv(pd.Timestamp.now(tz="UTC"),
                                             earnings_datumok(symbol), args.blackout_orak)
                if tiltva:
                    continue

            # LLM-vétó (opcionális — LM Studio kell hozzá)
            b_dontes = None
            if args.llm:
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

            # A döntés-napló SOSEM jelöl végrehajtást (azt csak a kiosztás teszi) —
            # különben a compare.py / attribution.py hamis trade-eket számolna.
            log_decision("A", symbol, jel.ar, d.dontes, d.qty, d.stop, d.tp,
                         vegrehajtva=False, megjegyzes=d.megjegyzes,
                         pont=jel.pont, max_pont=jel.max_pont, indik=indik)
            if pl.belepesre_kesz(d):
                jeloltek.append(dict(symbol=symbol, dontes=d.dontes, pont=jel.pont,
                                     maxp=jel.max_pont, ar=jel.ar, atr=jel.atr,
                                     stop=d.stop, tp=d.tp, qty=d.qty))
        except Exception as e:
            log_error(symbol, f"runner elemzés hiba: {e}\n{traceback.format_exc()[:400]}")

    # rangsoros kiosztás + korreláció-szűrő (mint élesben)
    jeloltek.sort(key=lambda j: (j["pont"], j["qty"] * j["ar"]), reverse=True)
    szabad = max(0, args.max_pozicio - len(nyitott))
    foglalt = set(nyitott.keys())
    for j in jeloltek:
        if szabad <= 0:
            break
        konfl, konfl_ok = korrelacios_konfliktus(j["symbol"], foglalt, KORRELACIOS_CSOPORTOK)
        if konfl:
            print(f"  ⛓️ {j['symbol']} kihagyva — {konfl_ok}")
            continue
        # eszköz-ellenőrzés (shortolható? kereskedhető?)
        eng, indok = binfo.belepes_engedelyezett(trading, j["symbol"], j["dontes"])
        if not eng:
            print(f"  🚷 {j['symbol']} kihagyva — {indok}")
            continue
        if not args.live:
            print(f"  💤 [DRY-RUN] {j['symbol']} {j['dontes']} {j['qty']} db @ ${j['ar']:.2f} "
                  f"({j['pont']}/{j['maxp']})")
            continue
        try:
            bracket_bekuld(j["symbol"], j["dontes"], j["qty"], j["stop"], j["tp"])
            pstate.belepes_mentese(j["symbol"], "long" if j["dontes"] == "VÉTEL" else "short",
                                   j["ar"], j["atr"], j["stop"])
            log_decision("A", j["symbol"], j["ar"], j["dontes"], j["qty"], j["stop"], j["tp"],
                         vegrehajtva=True, megjegyzes="runner", pont=j["pont"], max_pont=j["maxp"])
            notif.belepes(j["symbol"], j["dontes"], j["qty"], j["ar"], j["stop"], j["tp"], ag="A")
            print(f"  ✅ {j['symbol']} {j['dontes']} {j['qty']} db @ ${j['ar']:.2f}")
            szabad -= 1
            foglalt.add(j["symbol"])
        except Exception as e:
            log_error(j["symbol"], f"runner megbízás hiba: {e}")
            notif.hiba(j["symbol"], e)


def main():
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
    ap.add_argument("--no-stream", action="store_true",
                    help="A valós idejű trade_updates stream kikapcsolása")
    ap.add_argument("--timeframe", default="hour", choices=["hour", "15min"])
    ap.add_argument("--interval", type=int, default=300, help="Elemzési ciklus (mp)")
    ap.add_argument("--gyors", type=int, default=20, help="Pozíció-karbantartás (mp)")
    ap.add_argument("--min-score", type=int, default=6,
                    help="belépési pontszám-küszöb (a visszamérés szerint 6 a legjobb)")
    ap.add_argument("--no-kripto-trend", action="store_true",
                    help="a kriptó trend-szűrő kikapcsolása (alapból be: csak emelkedő SMA200 felett)")
    ap.add_argument("--veto-kuszob", type=int, default=5)
    ap.add_argument("--llm", action="store_true", help="LLM-vétó bekapcsolása (LM Studio kell)")
    ap.add_argument("--short", action="store_true", default=True)
    ap.add_argument("--risk", type=float, default=1.0)
    ap.add_argument("--sl-atr", type=float, default=2.0)
    ap.add_argument("--tp-atr", type=float, default=4.0)
    ap.add_argument("--trail-atr", type=float, default=3.0)
    ap.add_argument("--max-position-pct", type=float, default=25.0)
    ap.add_argument("--max-pozicio", type=int, default=3)
    ap.add_argument("--veszt-szorzo", type=float, default=3.0)
    ap.add_argument("--cel-szorzo", type=float, default=4.0)
    ap.add_argument("--earnings-blackout", action="store_true", default=True)
    ap.add_argument("--blackout-orak", type=int, default=24)
    ap.add_argument("--eod-perc", type=int, default=10, help="Napvégi zárás a piaczárás előtt")
    ap.add_argument("--live", action="store_true",
                    help="TÉNYLEGES (papír) megbízások. Nélküle dry-run: csak jelez.")
    args = ap.parse_args()

    # Screener: a nap legaktívabb papírjai a fix lista MELLÉ
    if args.screener:
        try:
            uj, _reszlet, kiszurt = binfo.screener_jeloltek(
                ALPACA_API_KEY, ALPACA_SECRET_KEY, trading, top=args.screener,
                szerint=args.screener_szerint, kizart=args.symbols)
            if uj:
                args.symbols = list(dict.fromkeys(list(args.symbols) + uj))
                print(f"📡 Screener hozzáadta: {', '.join(uj)}")
            else:
                print("📡 A screener nem adott vissza jelöltet.")
            if kiszurt:
                print(f"🚯 Screener kiszűrt {len(kiszurt)}: "
                      + ", ".join(f"{s} ({ok})" for s, ok in kiszurt[:8]))
        except Exception as e:
            print(f"📡 Screener hiba: {e}")

    # WebSocket trade_updates stream: valós idejű kitöltés-értesítés.
    # Ez szünteti meg a "megbízás bement, de a pozíció még nem látszik" versenyhelyzetet.
    if not args.no_stream:
        if tstream.indit(paper=True):
            print("📡 trade_updates stream indul (valós idejű kitöltés-értesítés)")

    print(f"🤖 Runner indul — {args.symbols} | {args.timeframe} | "
          f"{'ÉLES (papír)' if args.live else 'DRY-RUN'} | ciklus {args.interval}s")
    notif.ertesit("🤖 Runner elindult",
                  f"{', '.join(args.symbols)} | {'éles' if args.live else 'dry-run'}")

    utolso_elemzes = 0.0
    rezsim = macro_rezsim()
    rezsim_frissitve = time.time()

    try:
        while True:
            most = time.time()
            # gyors kör: pozíciók + trailing + napvégi zárás
            nyitott = poziciok()
            pstate.tisztitas(set(nyitott.keys()))
            if nyitott:
                trailing_karbantartas(nyitott, args.trail_atr, True, args.sl_atr)
                nyitva, zaras_ts = piac_nyitva()
                if nyitva and zaras_ts is not None:
                    z = zaras_ts if zaras_ts.tzinfo else zaras_ts.tz_localize("UTC")
                    hatra = (z - pd.Timestamp.now(tz="UTC")).total_seconds() / 60
                    if 0 <= hatra <= args.eod_perc:
                        print(f"  🌙 napvégi zárás ({hatra:.0f} perc a zárásig)")
                        for s in list(nyitott.keys()):
                            zaras(s, "napvégi zárás")

            # makró rezsim frissítése félóránként
            if most - rezsim_frissitve > 1800:
                rezsim = macro_rezsim()
                rezsim_frissitve = most

            # elemzési kör
            if most - utolso_elemzes >= args.interval:
                print(f"\n[{pd.Timestamp.now():%H:%M:%S}] elemzési kör "
                      f"(rezsim: {rezsim['rezsim']}, szorzó {rezsim['kockazat_szorzo']})")
                elemzesi_kor(args, rezsim)
                utolso_elemzes = time.time()

            time.sleep(args.gyors)
    except KeyboardInterrupt:
        print("\n👋 Runner leáll (Ctrl+C).")
        tstream.leallit()
        notif.ertesit("👋 Runner leállt", "Kézi leállítás.")


if __name__ == "__main__":
    main()
