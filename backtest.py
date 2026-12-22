# backtest.py
# Determinisztikus, pontozó (konfluencia) stratégia backtestelése történelmi adaton.
# A belépési logika a strategy.py-ból jön — UGYANAZ fut itt, mint az élő app A ágában.
#
# Használat:
#   python backtest.py --symbol QQQ --days 365 --timeframe hour
#   python backtest.py --symbol QQQ --days 365 --min-score 5 --trail-atr 3 --max-bars 96
#
# Új kilépési szabályok a sima SL/TP mellett:
#   - Trailing stop (chandelier): a stop a csúcs mögött követi az árat (--trail-atr, 0 = ki)
#   - Breakeven: +1R elérésekor a stop a belépési árra ugrik (--no-breakeven kikapcsolja)
#   - Időalapú kilépés: max N gyertya pozícióban (--max-bars, 0 = ki)
#
# FONTOS: nem befektetési tanács. Használj walk-forward validációt: az adat egyik felén
# hangold a paramétereket (pl. --min-score), a másik, nem látott felén ellenőrizd.

import argparse
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame, TimeFrameUnit

from config import ALPACA_API_KEY, ALPACA_SECRET_KEY
from strategy import (add_indicators, score_entry, session_ok, atr_bracket,
                      pozicio_meret, blackout_aktiv, MAX_SCORE, NY_TZ)

BARS_PER_YEAR = {"day": 252, "hour": 252 * 6.5, "15min": 252 * 26, "minute": 252 * 6.5 * 60}


# ----------------------------------------------------------------------
# 1. ADATLEKÉRÉS
# ----------------------------------------------------------------------
def fetch_data(symbol, days, timeframe_str, end=None):
    """Historikus gyertyák. Az `end` megadásával csak a szükséges időszakot kérjük le
    (gyorsabb, és elkerüli az ingyenes csomag utolsó 15 percére vonatkozó korlátját).
    KRIPTÓ szimbólumot (BTC/USD) a crypto kliensre irányítjuk."""
    from crypto import is_crypto, fetch_crypto_bars
    if is_crypto(symbol):
        return fetch_crypto_bars(symbol, days, timeframe_str, end=end,
                                 api_key=ALPACA_API_KEY, secret_key=ALPACA_SECRET_KEY)
    tf = {"day": TimeFrame.Day, "hour": TimeFrame.Hour,
          "15min": TimeFrame(15, TimeFrameUnit.Minute),
          "5min": TimeFrame(5, TimeFrameUnit.Minute),
          "minute": TimeFrame.Minute}[timeframe_str]
    client = StockHistoricalDataClient(api_key=ALPACA_API_KEY, secret_key=ALPACA_SECRET_KEY)
    start = datetime.now() - timedelta(days=days)
    req = StockBarsRequest(symbol_or_symbols=symbol, timeframe=tf, start=start, end=end)
    df = client.get_stock_bars(req).df
    if df is None or df.empty:
        return pd.DataFrame()
    return df.reset_index()


# ----------------------------------------------------------------------
# 2. BACKTEST MOTOR (esemény-alapú, egy pozíció egyszerre)
# ----------------------------------------------------------------------
def backtest(df, capital=100_000.0, risk_pct=1.0, sl_atr=2.0, tp_atr=4.0,
             slippage_bps=5.0, allow_short=True, min_score=4,
             trail_atr=3.0, breakeven=True, max_bars=0,
             session_filter=False, napi_cel=0.0, napi_max_veszteseg=0.0,
             esemeny_datumok=None, blackout_orak=24, max_position_pct=25.0):
    df = add_indicators(df).dropna().reset_index(drop=True)
    if df.empty or len(df) < 3:
        return None

    cash = capital
    position = 0.0
    entry_price = stop = tp = entry_atr = 0.0
    bars_in_trade = 0
    extreme = 0.0  # long: legmagasabb close a pozíció alatt; short: legalacsonyabb
    slip = slippage_bps / 10_000.0

    # Napi limitekhez: melyik (New York-i) napon járunk, és mennyi volt a nap eleji equity
    aktualis_nap = None
    nap_eleji_equity = capital
    napi_stop_aktiv = False

    equity_curve, trades = [], []

    for i in range(len(df)):
        row = df.iloc[i]
        price = row["close"]

        # --- NAPVÁLTÁS követése (NY idő szerint) a napi profit/veszteség-limithez ---
        if napi_cel > 0 or napi_max_veszteseg > 0:
            ts = pd.Timestamp(row["timestamp"])
            if ts.tzinfo is None:
                ts = ts.tz_localize("UTC")
            nap = ts.tz_convert(NY_TZ).date()
            if nap != aktualis_nap:
                aktualis_nap = nap
                nap_eleji_equity = cash + position * price
                napi_stop_aktiv = False
            else:
                napi_pnl = (cash + position * price) - nap_eleji_equity
                if napi_cel > 0 and napi_pnl >= napi_cel:
                    napi_stop_aktiv = True   # cél megvan → ma már nincs új belépés
                elif napi_max_veszteseg > 0 and napi_pnl <= -napi_max_veszteseg:
                    napi_stop_aktiv = True   # veszteséglimit → ma már nincs új belépés

        # --- KILÉPÉS ellenőrzése ---
        if position != 0:
            bars_in_trade += 1
            exit_price, reason = None, None

            if position > 0:  # long
                if row["low"] <= stop:
                    exit_price, reason = stop, "SL/Trail"
                elif row["high"] >= tp:
                    exit_price, reason = tp, "TP"
            else:             # short
                if row["high"] >= stop:
                    exit_price, reason = stop, "SL/Trail"
                elif row["low"] <= tp:
                    exit_price, reason = tp, "TP"

            # Időalapú kilépés: túl régóta áll a pozíció
            if exit_price is None and max_bars > 0 and bars_in_trade >= max_bars:
                exit_price, reason = price, "IDŐ"

            if exit_price is not None:
                fill = exit_price * (1 - slip) if position > 0 else exit_price * (1 + slip)
                pnl = (fill - entry_price) * position
                cash += position * fill
                trades.append({"exit_time": row["timestamp"], "reason": reason,
                               "entry": entry_price, "exit": fill, "qty": position, "pnl": pnl})
                position = 0.0
            else:
                # --- STOP-KARBANTARTÁS a gyertya záróára alapján ---
                r_tav = sl_atr * entry_atr  # 1R = az eredeti stop-távolság
                if position > 0:
                    extreme = max(extreme, price)
                    if breakeven and price >= entry_price + r_tav:
                        stop = max(stop, entry_price)          # nyerőből ne legyen vesztő
                    if trail_atr > 0:
                        stop = max(stop, extreme - trail_atr * entry_atr)  # chandelier
                else:
                    extreme = min(extreme, price)
                    if breakeven and price <= entry_price - r_tav:
                        stop = min(stop, entry_price)
                    if trail_atr > 0:
                        stop = min(stop, extreme + trail_atr * entry_atr)

        # --- BELÉPÉS: pontozó rendszer a strategy.py-ból ---
        # Kemény szűrők: kereskedési idő-ablak + napi profit/veszteség-limit
        belepes_engedelyezve = not napi_stop_aktiv
        if belepes_engedelyezve and session_filter:
            belepes_engedelyezve = session_ok(row["timestamp"])
        if belepes_engedelyezve and esemeny_datumok:
            tiltva, _ = blackout_aktiv(row["timestamp"], esemeny_datumok,
                                       ora_elotte=blackout_orak)
            belepes_engedelyezve = not tiltva

        if position == 0 and i > 0 and belepes_engedelyezve:
            prev = df.iloc[i - 1]
            decision, _pont, _max, _reszlet = score_entry(prev, row, allow_short=allow_short,
                                                          min_score=min_score)
            if decision in ("VÉTEL", "ELADÁS"):
                atr = row["atr"]
                # KÖZÖS méretezés (strategy.pozicio_meret) — ugyanaz, mint élesben:
                # a kockázat-alapú méret ÉS a kitettség-limit közül a kisebbik.
                # Enélkül a backtest olyan pozíciókat venne, amiket élesben a
                # 25%-os limit levágna, és az eredmény szisztematikusan torzulna.
                qty, _kock, _max, _vagta = pozicio_meret(
                    cash, price, atr, risk_pct, sl_atr, max_position_pct)
                # A stop/cél a KÖZÖS függvényből (kerekítés is azonos az élővel).
                # Ha az árszinten nem képződik ÉRVÉNYES stop/cél (pl. magas ATR-ű
                # penny stock short-célja negatívba fordulna), atr_bracket (None,
                # None)-t ad -> NEM lépünk be. Enélkül a pozíció None stoppal
                # nyílna, és a következő gyertyánál elszállna a kilépés-ellenőrzés.
                # Ugyanaz a szabály, mint az élő pipeline-ban.
                stop, tp = atr_bracket(price, atr, decision, sl_atr=sl_atr, tp_atr=tp_atr)
                if qty >= 1 and stop is not None and tp is not None:
                    entry_atr = atr
                    bars_in_trade = 0
                    if decision == "VÉTEL":
                        fill = price * (1 + slip)
                        entry_price = fill
                        position = qty
                        cash -= qty * fill
                        extreme = price
                    else:
                        fill = price * (1 - slip)
                        entry_price = fill
                        position = -qty
                        cash += qty * fill
                        extreme = price

        equity_curve.append({"timestamp": row["timestamp"], "equity": cash + position * price})

    eq = pd.DataFrame(equity_curve)
    tr = pd.DataFrame(trades)
    metrics = compute_metrics(eq, tr, capital, timeframe_bars_per_year(df))
    return {"equity": eq, "trades": tr, "metrics": metrics}


# ----------------------------------------------------------------------
# 3. MÉRŐSZÁMOK
# ----------------------------------------------------------------------
def timeframe_bars_per_year(df):
    if len(df) < 3:
        return 252
    # MEDIÁN gyertyatávolság: az átlagot az éjszakák és hétvégék felhúzzák, így az órás
    # adat is "napinak" látszott, és az évesített Sharpe ~2,5-szer kisebb lett a valósnál.
    dt = df["timestamp"].diff().dt.total_seconds().median()
    if dt <= 60 * 5:
        return BARS_PER_YEAR["minute"]
    if dt <= 60 * 20:
        return BARS_PER_YEAR["15min"]
    if dt <= 60 * 90:
        return BARS_PER_YEAR["hour"]
    return BARS_PER_YEAR["day"]


def compute_metrics(eq, trades, capital, bars_per_year):
    final = eq["equity"].iloc[-1]
    total_return = final / capital - 1.0

    rets = eq["equity"].pct_change().dropna()
    sharpe = (rets.mean() / rets.std()) * np.sqrt(bars_per_year) if rets.std() > 0 else 0.0

    drawdown = eq["equity"] / eq["equity"].cummax() - 1.0
    max_dd = drawdown.min()

    n = len(trades)
    if n > 0:
        wins = trades[trades["pnl"] > 0]
        losses = trades[trades["pnl"] <= 0]
        win_rate = len(wins) / n
        gross_loss = -losses["pnl"].sum()
        profit_factor = (wins["pnl"].sum() / gross_loss) if gross_loss > 0 else float("inf")
        avg_win = wins["pnl"].mean() if len(wins) else 0.0
        avg_loss = losses["pnl"].mean() if len(losses) else 0.0
    else:
        win_rate = profit_factor = avg_win = avg_loss = 0.0

    return {
        "kezdo_toke": capital, "zaro_toke": final,
        "teljes_hozam_pct": total_return * 100, "sharpe": sharpe,
        "max_drawdown_pct": max_dd * 100, "trade_szam": n,
        "talalati_arany_pct": win_rate * 100, "profit_factor": profit_factor,
        "atlag_nyero": avg_win, "atlag_veszto": avg_loss,
    }


def print_report(symbol, m, min_score):
    print("\n" + "=" * 52)
    print(f"  BACKTEST EREDMÉNY — {symbol}  (min_score={min_score}/{MAX_SCORE})")
    print("=" * 52)
    print(f"  Kezdő tőke:          ${m['kezdo_toke']:>12,.2f}")
    print(f"  Záró tőke:           ${m['zaro_toke']:>12,.2f}")
    print(f"  Teljes hozam:        {m['teljes_hozam_pct']:>12.2f} %")
    print(f"  Sharpe-ráta (évesített): {m['sharpe']:>8.2f}")
    print(f"  Max. visszaesés:     {m['max_drawdown_pct']:>12.2f} %")
    print("-" * 52)
    print(f"  Trade-ek száma:      {m['trade_szam']:>12}")
    print(f"  Találati arány:      {m['talalati_arany_pct']:>12.2f} %")
    pf = m["profit_factor"]
    print(f"  Profit factor:       {pf:>12.2f}" if pf != float("inf") else f"  Profit factor:       {'inf':>12}")
    print(f"  Átlag nyerő trade:   ${m['atlag_nyero']:>12,.2f}")
    print(f"  Átlag vesztő trade:  ${m['atlag_veszto']:>12,.2f}")
    print("=" * 52)
    print("  Tipp: futtasd le több --min-score értékkel (3..6), és nézd, melyik")
    print("  ad jobb Sharpe/drawdown arányt — de a végső értéket walk-forward")
    print("  módon (nem látott időszakon) ellenőrizd.\n")


# ----------------------------------------------------------------------
# 4. BELÉPÉSI PONT
# ----------------------------------------------------------------------
def main():
    p = argparse.ArgumentParser(description="Pontozó stratégia backtestelése (Alpaca adaton).")
    p.add_argument("--symbol", default="QQQ")
    p.add_argument("--days", type=int, default=365)
    p.add_argument("--timeframe", default="hour", choices=["day", "hour", "15min", "minute"])
    p.add_argument("--capital", type=float, default=100_000.0)
    p.add_argument("--risk", type=float, default=1.0, help="Kockázat pozíciónként a tőke %-ában")
    p.add_argument("--sl-atr", type=float, default=2.0, help="Stop-loss ATR szorzó")
    p.add_argument("--tp-atr", type=float, default=4.0, help="Take-profit ATR szorzó")
    p.add_argument("--slippage-bps", type=float, default=5.0)
    p.add_argument("--max-position-pct", type=float, default=25.0,
                   help="Max. pozícióméret a tőke %%-ában (az élő app kitettség-limitje)")
    p.add_argument("--min-score", type=int, default=4, help=f"Belépési küszöb (1..{MAX_SCORE})")
    p.add_argument("--trail-atr", type=float, default=3.0, help="Trailing stop ATR szorzó (0 = ki)")
    p.add_argument("--no-breakeven", action="store_true", help="Breakeven-mozgatás kikapcsolása")
    p.add_argument("--max-bars", type=int, default=0, help="Időalapú kilépés N gyertya után (0 = ki)")
    p.add_argument("--no-short", action="store_true")
    p.add_argument("--session-filter", action="store_true",
                   help="Csak NY idő szerint 10:00–14:00 között enged belépést (daytrade)")
    p.add_argument("--napi-cel", type=float, default=0.0,
                   help="Napi profitcél USD-ben — elérése után aznap nincs új belépés (0 = ki)")
    p.add_argument("--napi-max-veszteseg", type=float, default=0.0,
                   help="Napi max veszteség USD-ben — elérése után aznap nincs új belépés (0 = ki)")
    p.add_argument("--earnings-blackout", action="store_true",
                   help="Earnings-esemény körül tiltja a belépést (Finnhub kulcs kell)")
    p.add_argument("--blackout-orak", type=int, default=24,
                   help="Hány órával az esemény előtt tiltson (alap: 24)")
    p.add_argument("--save", action="store_true", help="Equity görbe és trade-ek CSV mentése")
    args = p.parse_args()

    print(f"Adatok letöltése: {args.symbol} | {args.days} nap | {args.timeframe} gyertya...")
    df = fetch_data(args.symbol, args.days, args.timeframe)
    if df.empty:
        print("Nincs adat. Próbálj más terméket/időszakot (az ingyenes adat korlátozott lehet).")
        return

    esemenyek = []
    if args.earnings_blackout:
        try:
            from data_sources import earnings_datumok
            esemenyek = earnings_datumok(args.symbol, napok_elore=5, napok_vissza=args.days)
            print(f"Earnings-blackout: {len(esemenyek)} esemény betöltve "
                  f"({args.blackout_orak} óra tiltás).")
            if not esemenyek:
                print("  (Nincs esemény — hiányzó FINNHUB_API_KEY vagy nincs historikus adat.)")
        except Exception as e:
            print(f"  Esemény-betöltés sikertelen, blackout kihagyva: {e}")

    result = backtest(df, capital=args.capital, risk_pct=args.risk,
                      sl_atr=args.sl_atr, tp_atr=args.tp_atr,
                      slippage_bps=args.slippage_bps, allow_short=not args.no_short,
                      min_score=args.min_score, trail_atr=args.trail_atr,
                      breakeven=not args.no_breakeven, max_bars=args.max_bars,
                      session_filter=args.session_filter, napi_cel=args.napi_cel,
                      napi_max_veszteseg=args.napi_max_veszteseg,
                      esemeny_datumok=esemenyek, blackout_orak=args.blackout_orak,
                      max_position_pct=args.max_position_pct)
    if result is None:
        print("Nem volt elég adat az indikátorokhoz (az SMA200 + ATR percentilis ~300 gyertyát kér).")
        return

    print_report(args.symbol, result["metrics"], args.min_score)

    if args.save:
        result["equity"].to_csv(f"backtest_equity_{args.symbol}.csv", index=False)
        result["trades"].to_csv(f"backtest_trades_{args.symbol}.csv", index=False)
        print(f"Mentve: backtest_equity_{args.symbol}.csv, backtest_trades_{args.symbol}.csv")


if __name__ == "__main__":
    main()
