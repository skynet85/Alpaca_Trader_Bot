# backtest_variansok.py
# A stratégia-módosítási ötletek PORTFÓLIÓ-szintű összehasonlítása egyetlen futásban.
# Az adatot EGYSZER kéri le (2026-01-01-től), majd mindegyik variánst lefuttatja
# ugyanazon az adaton, és egy összehasonlító táblába gyűjti — így látszik,
# melyik módosítás javít és mennyit.
#
# HASZNÁLAT:  python kutatas/backtest_variansok.py
#
# VARIÁNSOK (mind portfólió: közös $100k, max 3 pozíció, valós limitek, jelöltszűrő):
#   0. Alap                     — a jelenlegi stratégia
#   1. Kriptó trend-szűrő       — kriptót csak emelkedő SMA200 felett
#   2. Kriptó kihagyva          — csak részvény
#   3. Napvégi zárás KI         — a nyerők kifutnak (órás)
#   4. min_score = 5            — kevesebb, jobb belépés
#   5. min_score = 6            — még szigorúbb
#   6. SL 1.5×ATR / TP 3×ATR    — szorosabb stop, közelebbi cél
#   7. Kombó                    — kriptó trend + min_score 5 + EOD ki + SL1.5/TP3
#   8. Napi gyertya             — külön napi adat (a napvégi zárás így nem vág)
#
# A múlt nem előrejelzés. Ez elemzés a hangoláshoz, nem tanács.

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
import time
import pandas as pd

from strategy import add_indicators
from backtest_portfolio import portfolio_backtest, SYMBOLS


def _adatok(timeframe, kezdo, napok):
    from backtest import fetch_data
    dfs = {}
    for s in SYMBOLS:
        print(f"    {s:9s} ...", end=" ", flush=True)
        try:
            df = fetch_data(s, napok, timeframe)
            if df is None or df.empty:
                print("⚠ nincs adat"); continue
            df = df.copy(); df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
            df = df[df["timestamp"] >= kezdo]
            dfs[s] = add_indicators(df)
            print(f"{len(dfs[s])} gyertya")
        except Exception as e:
            print(f"⚠ {str(e)[:35]}")
        time.sleep(0.25)
    return dfs


def _sor(nev, r):
    m = r["metrics"]
    return {"variáns": nev, "hozam_%": round(m["teljes_hozam_pct"], 2),
            "max_dd_%": round(m["max_drawdown_pct"], 2), "trade": m["trade_szam"],
            "találati_%": round(m["talalati_arany_pct"], 1),
            "profit_factor": round(m["profit_factor"], 2),
            "sharpe": round(m["sharpe"], 2),
            "záró_tőke_$": round(m["zaro_toke"], 0)}


def main():
    kezdo = pd.Timestamp("2026-01-01", tz="UTC")
    napok = (pd.Timestamp.now(tz="UTC") - kezdo).days + 5

    print("\n=== ÓRÁS adat lekérése (egyszer) ===")
    dfs_h = _adatok("hour", kezdo, napok)
    if not dfs_h:
        print("Nincs órás adat."); return

    # a variánsok: (név, kwargs a portfolio_backtest-hez)
    variansok = [
        ("0. Alap",                    dict()),
        ("1. Kriptó trend-szűrő",      dict(kripto_trend_szuro=True)),
        ("2. Kriptó kihagyva",         dict(kripto_kihagy=True)),
        ("3. Napvégi zárás KI",        dict(eod_zaras=False)),
        ("4. min_score = 5",           dict(min_score=5)),
        ("5. min_score = 6",           dict(min_score=6)),
        ("6. SL 1.5 / TP 3",           dict(sl_atr=1.5, tp_atr=3.0)),
        ("7. Kombó (régi)",            dict(kripto_trend_szuro=True, min_score=5,
                                            eod_zaras=False, sl_atr=1.5, tp_atr=3.0)),
        # --- a két legerősebb hatás EGYÜTT: min_score=6 + kriptó kezelése ---
        ("9. min6 + kriptó kihagyva",  dict(min_score=6, kripto_kihagy=True)),
        ("10. min6 + kriptó trend",    dict(min_score=6, kripto_trend_szuro=True)),
        ("11. min6 + kihagy + EOD ki", dict(min_score=6, kripto_kihagy=True, eod_zaras=False)),
    ]

    print("\n=== VARIÁNSOK futtatása az órás adaton ===")
    sorok = []
    for nev, kw in variansok:
        r = portfolio_backtest(dfs_h, **kw)
        if r:
            sorok.append(_sor(nev, r))
            print(f"  {nev:26s} hozam {sorok[-1]['hozam_%']:+7.2f}%  maxDD "
                  f"{sorok[-1]['max_dd_%']:6.1f}%  trade {sorok[-1]['trade']:3d}  PF {sorok[-1]['profit_factor']}")

    # napi gyertyás variáns (külön adat)
    print("\n=== NAPI adat lekérése (a napi-gyertya variánshoz) ===")
    dfs_d = _adatok("day", kezdo, napok)
    if dfs_d:
        r = portfolio_backtest(dfs_d, eod_zaras=False)   # napi gyertyán nincs értelmes EOD
        if r:
            sorok.append(_sor("8. Napi gyertya", r))
            print(f"  8. Napi gyertya            hozam {sorok[-1]['hozam_%']:+7.2f}%  "
                  f"maxDD {sorok[-1]['max_dd_%']:6.1f}%  trade {sorok[-1]['trade']:3d}")

    tabla = pd.DataFrame(sorok)
    tabla.to_csv("backtest_variansok_eredmeny.csv", index=False, encoding="utf-8-sig")

    print("\n" + "=" * 80)
    print("  VARIÁNS-ÖSSZEHASONLÍTÁS (portfólió, $100k, max 3 pozíció)")
    print("=" * 80)
    print(tabla.to_string(index=False))
    print("=" * 80)
    legjobb = tabla.loc[tabla["hozam_%"].idxmax()]
    print(f"  Legjobb hozam: {legjobb['variáns']} ({legjobb['hozam_%']:+.2f}%)")
    print("\n  ✔ mentve: backtest_variansok_eredmeny.csv")
    print("  A múlt nem előrejelzés. A számok hangoláshoz, nem éles döntéshez.\n")


if __name__ == "__main__":
    main()
