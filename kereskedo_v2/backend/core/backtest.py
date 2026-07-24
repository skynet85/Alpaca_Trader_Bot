# core/backtest.py
# A pontozó (konfluencia) stratégia backtestje — a v1 backtest.py TISZTA magja.
# Az adatlekérést (fetch_data, alpaca) ELHAGYTUK: a bar-okat a hívó adja
# (a szerverben az app.marketdata). Így a modul alpaca nélkül is importálható.

import numpy as np
import pandas as pd

from core.strategy import (add_indicators, score_entry, session_ok, atr_bracket,
                           pozicio_meret, blackout_aktiv, MAX_SCORE, NY_TZ)

BARS_PER_YEAR = {"day": 252, "hour": 252 * 6.5, "15min": 252 * 26, "minute": 252 * 6.5 * 60}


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
                # A stop/cél a KÖZÖS függvényből. Ha az árszinten nem képződik
                # ÉRVÉNYES stop/cél (pl. magas ATR-ű penny stock short-célja
                # negatívba fordulna), atr_bracket (None, None)-t ad -> NEM
                # lépünk be (különben None stoppal nyílna, és a kilépés-ellenőrzés
                # elszállna). Ugyanaz a szabály, mint az élő pipeline-ban.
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
    dt = (df["timestamp"].iloc[-1] - df["timestamp"].iloc[0]).total_seconds() / max(len(df) - 1, 1)
    if dt <= 60 * 5:
        return BARS_PER_YEAR["minute"]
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
