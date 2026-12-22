# backtest_portfolio.py
# PORTFÓLIÓ-szintű visszamérés: EGY számla, közös tőke, a valós limitekkel —
# a tegnap (2026-07-22) jelzett papírokon, 2026-01-01-től.
#
# Miben más, mint a backtest_tegnapi.py (papíronkénti):
#   - EGY tőke ($100k), a papírok OSZTOZNAK rajta
#   - egyszerre max. N párhuzamos pozíció (alap: 3)
#   - napi veszteség/profit stop (strategy.napi_limitek) — a nap hátralévő
#     részében nincs új belépés, ha elértük
#   - korrelációs szűrő: egy csoportból egyszerre max. 1 pozíció
#   - session-szűrő (részvény: NY 10:00–14:00) + napvégi zárás
#   - a méret a MINDENKORI equity 1%-a, a szabad készpénzre vágva
# Ez sokkal közelebb áll ahhoz, amit ÉLESBEN látnál, mint 14 különálló futás.
#
# HASZNÁLAT:
#   python kutatas/backtest_portfolio.py
#   python kutatas/backtest_portfolio.py --max-poz 3 --kezdet 2026-01-01 --min-score 4
#
# A szimulációs mag (portfolio_backtest) TISZTA: nincs benne Alpaca. Az
# adatlekérés (main) a meglévő backtest.fetch_data-t hívja.
#
# A múltbeli teljesítmény nem előrejelzés. Ez elemzés, nem tanács.

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
import argparse
import time

import numpy as np
import pandas as pd

from strategy import (add_indicators, score_entry, atr_bracket, pozicio_meret,
                      uj_trailing_stop, napi_limitek, korrelacios_konfliktus,
                      session_ok, profit_vedelem_stop,
                      tarthato_overnight, NY_TZ)
from assets import KORRELACIOS_CSOPORTOK
import jeloltek as jlt


SYMBOLS = [
    "QQQ", "AMD", "INTC", "SMCI", "SNDK", "SNXX", "SOXL", "SPCX", "SKHY", "INLF", "ZCMD",
    "ETH/USD", "ADA/USD", "LDO/USD", "YFI/USD",
]


def _is_crypto(s):
    return "/" in s


def portfolio_backtest(dfs, capital=100_000.0, risk_pct=1.0, sl_atr=2.0, tp_atr=4.0,
                       trail_atr=3.0, breakeven=True, min_score=4, max_poz=3,
                       max_position_pct=25.0, slippage_bps=5.0,
                       session_filter=True, eod_zaras=True, korrelacio=True,
                       napi_limit=True, veszteseg_szorzo=3.0, cel_szorzo=4.0,
                       jelolt_szuro=True, min_forgalom_m=20.0, max_atr_pct=4.0, min_ar=5.0,
                       kripto_kihagy=False, kripto_trend_szuro=False,
                       belepes_kezdes=None, belepes_veg=None,
                       profit_vedelem=False, profit_aktivalas=150.0, profit_megtart_pct=50.0,
                       overnight_tartas=False, overnight_min_r=1.0, overnight_max_napok=3,
                       overnight_max_db=1, scorer=None):
    """
    dfs: {symbol: DataFrame}  — mindegyik add_indicators UTÁN, 'timestamp' oszloppal.
    scorer: cserélhető belépési pontozó (prev, row, allow_short, min_score) ->
            (dontes, pont, max, reszletek). Alap: strategy.score_entry. A
            score_entry_iranyos (kapu+irányos modell) is beköthető rajta keresztül.
    Visszaad: {'equity': DataFrame, 'trades': DataFrame, 'metrics': dict}
    """
    if scorer is None:
        scorer = score_entry
    slip = slippage_bps / 10_000.0

    # --- ESEMÉNY-IDŐVONAL: (timestamp, symbol, i) minden gyertyára, időrendben ---
    esemenyek = []
    valid = {}
    for s, df in dfs.items():
        if df is None or df.empty or len(df) < 210:
            continue
        d = df.dropna().reset_index(drop=True)
        d["timestamp"] = pd.to_datetime(d["timestamp"], utc=True)
        valid[s] = d
        for i in range(1, len(d)):
            esemenyek.append((d["timestamp"].iloc[i], s, i))
    esemenyek.sort(key=lambda e: e[0])
    if not esemenyek:
        return None

    # a részvények utolsó napi gyertyája (EOD záráshoz): (symbol, NY-nap) -> utolsó i
    utolso_napi = {}
    for s, d in valid.items():
        if _is_crypto(s):
            continue
        ny = d["timestamp"].dt.tz_convert(NY_TZ)
        for i, nap in enumerate(ny.dt.date):
            utolso_napi[(s, nap)] = i

    cash = capital
    poz = {}                       # symbol -> dict(qty, entry, stop, tp, entry_atr, extreme, oldal, bars)
    trades = []
    equity_gorbe = []

    ar_most = {}                   # symbol -> utolsó ismert ár (equity-hez)
    nap = None
    nap_eleji_equity = capital
    nap_leallt = False
    napi_csucs = 0.0               # a nap eddigi legjobb P/L (a profit-védőhöz)

    def equity_ertek():
        return cash + sum(p["qty"] * ar_most.get(s, p["entry"]) for s, p in poz.items())

    for ts, s, i in esemenyek:
        d = valid[s]
        row = d.iloc[i]
        prev = d.iloc[i - 1]
        price = float(row["close"])
        ar_most[s] = price
        ny = ts.tz_convert(NY_TZ)

        # --- NAPVÁLTÁS (NY) → napi limit + profit-védő nullázás ---
        akt_nap = ny.date()
        if akt_nap != nap:
            nap = akt_nap
            nap_eleji_equity = equity_ertek()
            nap_leallt = False
            napi_csucs = 0.0
        else:
            napi_pnl = equity_ertek() - nap_eleji_equity
            napi_csucs = max(napi_csucs, napi_pnl)
            if napi_limit:
                lim = napi_limitek(nap_eleji_equity, risk_pct, veszteseg_szorzo, cel_szorzo)
                if napi_pnl <= -lim["napi_max_veszteseg"] or napi_pnl >= lim["napi_cel"]:
                    nap_leallt = True
            # NAPI PROFIT-VÉDŐ: a csúcs alá esve zár + leáll aznapra
            if profit_vedelem and not nap_leallt:
                ki, _kuszob = profit_vedelem_stop(napi_pnl, napi_csucs,
                                                  profit_aktivalas, profit_megtart_pct)
                if ki:
                    for sym in list(poz.keys()):
                        pp = poz[sym]
                        ear = ar_most.get(sym, pp["entry"])
                        fill = ear * (1 - slip) if pp["qty"] > 0 else ear * (1 + slip)
                        pnl = (fill - pp["entry"]) * pp["qty"]
                        cash += pp["qty"] * fill
                        trades.append({"entry_time": pp["entry_time"], "exit_time": ts,
                                       "symbol": sym, "reason": "profit-védő",
                                       "entry": pp["entry"], "exit": fill,
                                       "qty": pp["qty"], "pnl": pnl,
                                       "max_r": round(pp.get("max_r", 0.0), 3),
                                       "eredeti_stop": pp.get("eredeti_stop"),
                                       "vegso_stop": pp.get("stop"),
                                       "bars": pp.get("bars", 0)})
                        del poz[sym]
                    nap_leallt = True

        # --- NYITOTT POZÍCIÓ kezelése ezen a papíron ---
        if s in poz:
            p = poz[s]
            p["bars"] += 1
            kilep_ar = kilep_ok = None
            o = float(row["open"])

            # MFE (maximum favourable excursion) R-ben: meddig jutott a kötés a
            # NEKÜNK kedvező irányban? Ebből derül ki, hány kötés érintette az 1R
            # szintet (a breakeven-ugrás helye) és hány ért a cél közelébe.
            R1 = p["sl_atr_tav"]
            if R1 > 0:
                kedvezo = ((float(row["high"]) - p["entry"]) if p["qty"] > 0
                           else (p["entry"] - float(row["low"])))
                p["max_r"] = max(p.get("max_r", 0.0), kedvezo / R1)
            if p["qty"] > 0:      # long
                if overnight_tartas and o <= p["stop"]:
                    kilep_ar, kilep_ok = o, "GAP-SL"          # nyitás a stop ALATT (éjszakai gap)
                elif float(row["low"]) <= p["stop"]:
                    kilep_ar, kilep_ok = p["stop"], "SL/Trail"
                elif p["tp"] and overnight_tartas and o >= p["tp"]:
                    kilep_ar, kilep_ok = o, "GAP-TP"
                elif p["tp"] and float(row["high"]) >= p["tp"]:
                    kilep_ar, kilep_ok = p["tp"], "TP"
            else:                 # short
                if overnight_tartas and o >= p["stop"]:
                    kilep_ar, kilep_ok = o, "GAP-SL"
                elif float(row["high"]) >= p["stop"]:
                    kilep_ar, kilep_ok = p["stop"], "SL/Trail"
                elif p["tp"] and overnight_tartas and o <= p["tp"]:
                    kilep_ar, kilep_ok = o, "GAP-TP"
                elif p["tp"] and float(row["low"]) <= p["tp"]:
                    kilep_ar, kilep_ok = p["tp"], "TP"

            # napvégi zárás (részvény) — VAGY overnight tartás, ha a szabály engedi
            if kilep_ar is None and eod_zaras and not _is_crypto(s) and utolso_napi.get((s, akt_nap)) == i:
                tartsuk = False
                if overnight_tartas:
                    R1 = sl_atr * p["entry_atr"]
                    nyr = (((price - p["entry"]) if p["qty"] > 0 else (p["entry"] - price)) / R1) if R1 > 0 else 0.0
                    try:
                        napok = (akt_nap - p["entry_time"].tz_convert(NY_TZ).date()).days
                    except Exception:
                        napok = 0
                    # earnings-adat nincs a backtestben -> earnings_kozel=False (KONZERVATÍV: a sim NEM
                    # kerüli az earningset, tehát ha valami, ALÁbecsüli az overnight-előnyt az éles bothoz képest)
                    tart_ok, _ = tarthato_overnight(nyr, False, napok, min_nyereseg_r=overnight_min_r,
                                                    max_napok=overnight_max_napok)
                    mar_tartott = sum(1 for k, pp in poz.items() if pp.get("overnight") and k != s)
                    tartsuk = tart_ok and (p.get("overnight") or mar_tartott < overnight_max_db)
                if tartsuk:
                    p["overnight"] = True          # tartjuk overnight (nem zárunk)
                else:
                    kilep_ar, kilep_ok = price, "EOD"

            if kilep_ar is not None:
                # ── A "SL/Trail" gyűjtőnév FELBONTÁSA ──
                # Külső átolvasás hívta fel rá a figyelmet: a régi napló egyetlen
                # kategóriába tette a tervezett stopot, a breakeven-ugrást és a
                # chandelier-trailinget. Így nem lehetett eldönteni, hogy a trailing
                # ad-e egyáltalán értéket, és hogy a breakeven mennyi 2R-esből csinál
                # nullát. Most a stop HELYE dönti el, melyik kategória.
                if kilep_ok == "SL/Trail":
                    eredeti = p.get("eredeti_stop")
                    tav = abs(p["stop"] - p["entry"])
                    tick = max(p["entry"] * 1e-4, 0.01)
                    if eredeti is not None and abs(p["stop"] - eredeti) <= tick:
                        kilep_ok = "SL"                      # a stop nem mozdult
                    elif tav <= tick:
                        kilep_ok = "BE"                      # breakeven-ugrás fogta meg
                    elif ((p["stop"] > p["entry"]) if p["qty"] > 0
                          else (p["stop"] < p["entry"])):
                        kilep_ok = "TRAIL-NYERŐ"             # nyereséget zárt le
                    else:
                        kilep_ok = "TRAIL-VESZTES"           # mozdult, de még veszteségben
                fill = kilep_ar * (1 - slip) if p["qty"] > 0 else kilep_ar * (1 + slip)
                pnl = (fill - p["entry"]) * p["qty"]
                cash += p["qty"] * fill
                trades.append({"entry_time": p["entry_time"], "exit_time": ts, "symbol": s,
                               "reason": kilep_ok, "entry": p["entry"], "exit": fill,
                               "qty": p["qty"], "pnl": pnl,
                               "max_r": round(p.get("max_r", 0.0), 3),
                               "eredeti_stop": p.get("eredeti_stop"),
                               "vegso_stop": p["stop"], "bars": p["bars"]})
                del poz[s]
            else:
                # trailing stop
                uj = uj_trailing_stop(p["oldal"], p["entry"], p["entry_atr"], price,
                                      p["stop"], trail_atr=trail_atr, breakeven=breakeven,
                                      sl_atr=sl_atr, crypto=_is_crypto(s))
                if uj is not None:
                    p["stop"] = uj

        # --- BELÉPÉS ezen a papíron ---
        # BELÉPÉSI IDŐABLAK (walk-forward): csak a megadott tartományban nyitunk.
        # A tartományon kívül a meglévő pozíciók kezelése (exit) tovább fut.
        ablakban = ((belepes_kezdes is None or ts >= belepes_kezdes)
                    and (belepes_veg is None or ts <= belepes_veg))
        if (s not in poz and not nap_leallt and len(poz) < max_poz and ablakban):
            enged = True
            # KRIPTÓ KIHAGYÁSA teljesen (a kriptó long-only, eső piacon strukturálisan veszít)
            if kripto_kihagy and _is_crypto(s):
                enged = False
            if enged and session_filter and not _is_crypto(s) and not session_ok(ts):
                enged = False
            if enged and korrelacio and korrelacios_konfliktus(
                    s, set(poz.keys()), KORRELACIOS_CSOPORTOK)[0]:
                enged = False
            if enged:
                decision, pont, _mx, _r = scorer(
                    prev, row, allow_short=(not _is_crypto(s)), min_score=min_score)
                # KRIPTÓ TREND-SZŰRŐ: kriptót CSAK emelkedő SMA200 felett veszünk.
                # A kriptó long-only; ha az ár az emelkedő 200-as átlag alatt van,
                # az downtrend -> nem lépünk be (a fő veszteségforrás kiszűrése).
                if kripto_trend_szuro and _is_crypto(s) and decision == "VÉTEL":
                    sma200 = row.get("sma200")
                    sma200_elozo = prev.get("sma200")
                    if not (sma200 == sma200 and price > sma200 and
                            sma200_elozo == sma200_elozo and sma200 > sma200_elozo):
                        decision = "KIVÁRÁS"
                # JELÖLTSZŰRŐ — ugyanaz, mint élesben: kereskedhető-e a papír?
                # (Enélkül a backtest olyan neveket kereskedne, amiket a live
                #  soha — pl. ZCMD/INLF penny stock — és torzítaná az eredményt.)
                if decision in ("VÉTEL", "ELADÁS") and jelolt_szuro:
                    kr = _is_crypto(s)
                    metr = jlt.metrikak(s, price, volumen=float(row["volume"]),
                                        atr=float(row["atr"]), shortable=(not kr))
                    kuszob = (jlt.kripto_kuszobok() if kr else jlt.Kuszobok(
                        min_bar_forgalom=min_forgalom_m * 1e6,
                        max_atr_pct=max_atr_pct, min_ar=min_ar))
                    if not jlt.megfelel(metr, kuszob, irany=decision)[0]:
                        decision = "KIVÁRÁS"
                if decision in ("VÉTEL", "ELADÁS"):
                    atr = float(row["atr"])
                    stop, tp = atr_bracket(price, atr, decision, sl_atr=sl_atr, tp_atr=tp_atr)
                    if stop is not None and tp is not None:
                        # méret a MINDENKORI equity alapján, a szabad készpénzre vágva
                        eq = equity_ertek()
                        qty, _k, _m, _v = pozicio_meret(eq, price, atr, risk_pct, sl_atr,
                                                        max_position_pct)
                        # ne költsünk többet, mint a szabad készpénz
                        max_qty_cash = cash / (price * (1 + slip)) if price > 0 else 0
                        qty = min(qty, max_qty_cash)
                        if not _is_crypto(s):
                            qty = float(int(qty))
                        if qty > 0:
                            if decision == "VÉTEL":
                                fill = price * (1 + slip); cash -= qty * fill; q = qty
                            else:
                                fill = price * (1 - slip); cash += qty * fill; q = -qty
                            poz[s] = {"qty": q, "entry": fill, "stop": stop, "tp": tp,
                                      "entry_atr": atr, "extreme": price, "entry_time": ts,
                                      "oldal": "long" if q > 0 else "short", "bars": 0,
                                      # a kilépés-osztályozáshoz és az R-számításhoz
                                      "eredeti_stop": stop, "sl_atr_tav": sl_atr * atr,
                                      "max_r": 0.0}

        equity_gorbe.append({"timestamp": ts, "equity": equity_ertek()})

    eq = pd.DataFrame(equity_gorbe)
    tr = pd.DataFrame(trades)
    return {"equity": eq, "trades": tr, "metrics": _metrikak(eq, tr, capital)}


def _metrikak(eq, tr, capital):
    final = eq["equity"].iloc[-1] if len(eq) else capital
    total_return = final / capital - 1.0
    rets = eq["equity"].pct_change().dropna() if len(eq) else pd.Series(dtype=float)
    # órás -> évesített Sharpe (közelítés)
    sharpe = (rets.mean() / rets.std()) * np.sqrt(252 * 6.5) if len(rets) and rets.std() > 0 else 0.0
    dd = (eq["equity"] / eq["equity"].cummax() - 1.0) if len(eq) else pd.Series([0.0])
    n = len(tr)
    if n:
        wins = tr[tr["pnl"] > 0]; losses = tr[tr["pnl"] <= 0]
        wr = len(wins) / n
        gl = -losses["pnl"].sum()
        pf = (wins["pnl"].sum() / gl) if gl > 0 else float("inf")
    else:
        wr = pf = 0.0
    return {"kezdo_toke": capital, "zaro_toke": final, "teljes_hozam_pct": total_return * 100,
            "sharpe": sharpe, "max_drawdown_pct": dd.min() * 100, "trade_szam": n,
            "talalati_arany_pct": wr * 100,
            "profit_factor": pf if pf != float("inf") else 999.0}


def main():
    p = argparse.ArgumentParser(description="Portfólió-szintű visszamérés a tegnapi papírokon.")
    p.add_argument("--kezdet", default="2026-01-01")
    p.add_argument("--timeframe", default="hour", choices=["hour", "day", "15min"])
    p.add_argument("--max-poz", type=int, default=3, dest="max_poz")
    p.add_argument("--min-score", type=int, default=4, dest="min_score")
    p.add_argument("--toke", type=float, default=100_000.0)
    p.add_argument("--no-session", action="store_true")
    p.add_argument("--no-eod", action="store_true")
    p.add_argument("--no-jeloltszuro", action="store_true",
                   help="a likviditási jelöltszűrő kikapcsolása (nem ajánlott)")
    args = p.parse_args()

    from backtest import fetch_data           # lusta import: csak itt kell az Alpaca
    kezdo = pd.Timestamp(args.kezdet, tz="UTC")
    napok = (pd.Timestamp.now(tz="UTC") - kezdo).days + 5

    print(f"\nPortfólió-visszamérés — {args.kezdet}-tól, {args.timeframe} gyertya, "
          f"max. {args.max_poz} párhuzamos pozíció, min_score={args.min_score}")
    print(f"{len(SYMBOLS)} papír. Adatlekérés...\n")

    dfs = {}
    for s in SYMBOLS:
        print(f"  {s:9s} ...", end=" ", flush=True)
        try:
            df = fetch_data(s, napok, args.timeframe)
            if df is None or df.empty:
                print("⚠ nincs adat"); continue
            df = df.copy(); df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
            df = df[df["timestamp"] >= kezdo]
            df = add_indicators(df)
            dfs[s] = df
            print(f"{len(df)} gyertya")
        except Exception as e:
            print(f"⚠ {str(e)[:40]}")
        time.sleep(0.3)

    if not dfs:
        print("\nNincs adat egyetlen papírra sem."); return

    r = portfolio_backtest(
        dfs, capital=args.toke, min_score=args.min_score, max_poz=args.max_poz,
        session_filter=(not args.no_session), eod_zaras=(not args.no_eod),
        jelolt_szuro=(not args.no_jeloltszuro))
    m = r["metrics"]; tr = r["trades"]

    print("\n" + "=" * 62)
    print("  PORTFÓLIÓ-EREDMÉNY (egy számla, közös tőke)")
    print("=" * 62)
    print(f"  kezdő tőke        : ${m['kezdo_toke']:,.0f}")
    print(f"  záró tőke         : ${m['zaro_toke']:,.0f}")
    print(f"  TELJES HOZAM      : {m['teljes_hozam_pct']:+.2f}%")
    print(f"  max drawdown      : {m['max_drawdown_pct']:.2f}%")
    print(f"  Sharpe (évesített): {m['sharpe']:.2f}")
    print(f"  trade-ek száma    : {m['trade_szam']}")
    print(f"  találati arány    : {m['talalati_arany_pct']:.1f}%")
    print(f"  profit factor     : {m['profit_factor']:.2f}")
    if len(tr):
        print("\n  Trade-ek papíronként:")
        g = tr.groupby("symbol")["pnl"].agg(["count", "sum"]).sort_values("sum", ascending=False)
        for s, sor in g.iterrows():
            print(f"    {s:9s} {int(sor['count']):3d} trade, összesen ${sor['sum']:+,.0f}")
    print("=" * 62)

    if len(r["equity"]):
        r["equity"].to_csv("backtest_portfolio_equity.csv", index=False)
    if len(tr):
        tr.to_csv("backtest_portfolio_trades.csv", index=False)
    print("\n  ✔ mentve: backtest_portfolio_equity.csv, backtest_portfolio_trades.csv")
    print("\n  Ez portfólió-szintű: közös tőke, max. párhuzamos pozíció, napi limitek,")
    print("  korreláció, session + napvégi zárás. A múlt nem előrejelzés.\n")


if __name__ == "__main__":
    main()
