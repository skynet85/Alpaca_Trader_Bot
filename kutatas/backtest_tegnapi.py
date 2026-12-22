# backtest_tegnapi.py
# A JELENLEGI stratégia visszamérése a TEGNAP (2026-07-22) jelzett papírokon,
# valós historikus adaton 2026-01-01-től napjainkig.
#
# A stratégia UGYANAZ, mint az élő A ág: a belépés a strategy.score_entry
# pontozója, a méretezés/stop/cél a közös strategy függvényekből, a kilépés
# trailing stop + breakeven (backtest.py). Ez tehát nem egy külön modell,
# hanem az éles logika visszamérése.
#
# HASZNÁLAT:
#   python kutatas/backtest_tegnapi.py
#   python kutatas/backtest_tegnapi.py --kezdet 2026-01-01 --timeframe hour --min-score 4
#
# KIMENET: konzol-táblázat + backtest_tegnapi_eredmeny.csv (+ .xlsx ha van openpyxl).
#
# FONTOS ÉRTELMEZÉSI KORLÁTOK:
#  - PAPÍRONKÉNT külön backtest, mindegyik a teljes tőkével ($100k). Ez a
#    stratégia papíronkénti viselkedését mutatja, NEM egy portfóliót (a napi
#    max. 3 párhuzamos pozíció és a tőkemegosztás itt nincs modellezve).
#  - Tegnap ezek közül ténylegesen CSAK a QQQ nyílt meg; a többi jelzést kapott,
#    de a szűrők/limitek kizárták. A visszamérés azt mutatja, mi lett VOLNA, ha
#    a stratégia szabadon kereskedhetett volna mindegyiken az egész időszakban.
#  - A múltbeli teljesítmény nem előrejelzés. Ez elemzés, nem tanács.

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
import argparse
import time

import pandas as pd

from backtest import fetch_data, backtest
from crypto import is_crypto


# A 2026-07-22-én irányjelzést kapott papírok (a logs/trades_A.csv-ből).
SYMBOLS = [
    "QQQ", "AMD", "INTC", "SMCI", "SNDK", "SNXX", "SOXL", "SPCX", "SKHY", "INLF", "ZCMD",
    "ETH/USD", "ADA/USD", "LDO/USD", "YFI/USD",
]
VEGREHAJTVA = {"QQQ"}          # tegnap ténylegesen ez az egy nyílt meg


def egy_papir(symbol, kezdo_datum, napok, args):
    """Egy papír backtestje. Visszaad: sor-dict, vagy hibás sor."""
    try:
        df = fetch_data(symbol, napok, args.timeframe)
    except Exception as e:
        return {"symbol": symbol, "hiba": f"lekérés: {str(e)[:40]}"}
    if df is None or df.empty:
        return {"symbol": symbol, "hiba": "nincs adat"}

    df = df.copy()
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    df = df[df["timestamp"] >= kezdo_datum].reset_index(drop=True)
    if len(df) < 210:
        return {"symbol": symbol, "hiba": f"kevés gyertya ({len(df)})"}

    kr = is_crypto(symbol)
    r = backtest(
        df, capital=args.toke, risk_pct=args.risk_pct,
        sl_atr=args.sl_atr, tp_atr=args.tp_atr,
        allow_short=(not kr),                 # kriptó: csak long
        min_score=args.min_score, trail_atr=args.trail_atr, breakeven=True,
        max_position_pct=args.max_position_pct,
        session_filter=(args.session and not kr))
    if r is None:
        return {"symbol": symbol, "hiba": "backtest üres"}

    m = r["metrics"]
    pf = m["profit_factor"]
    return {
        "symbol": symbol,
        "típus": "kriptó" if kr else "részvény",
        "tegnap": "VÉGREHAJTVA" if symbol in VEGREHAJTVA else "csak jelzés",
        "trade": int(m["trade_szam"]),
        "hozam_%": round(m["teljes_hozam_pct"], 2),
        "záró_tőke_$": round(m["zaro_toke"], 0),
        "találati_%": round(m["talalati_arany_pct"], 1),
        "profit_factor": (round(pf, 2) if pf != float("inf") else 999.0),
        "sharpe": round(m["sharpe"], 2),
        "max_dd_%": round(m["max_drawdown_pct"], 2),
    }


def main():
    p = argparse.ArgumentParser(description="A jelenlegi stratégia visszamérése a tegnapi papírokon.")
    p.add_argument("--kezdet", default="2026-01-01")
    p.add_argument("--timeframe", default="hour", choices=["hour", "day", "15min"])
    p.add_argument("--min-score", type=int, default=4, dest="min_score")
    p.add_argument("--sl-atr", type=float, default=2.0, dest="sl_atr")
    p.add_argument("--tp-atr", type=float, default=4.0, dest="tp_atr")
    p.add_argument("--trail-atr", type=float, default=3.0, dest="trail_atr")
    p.add_argument("--risk-pct", type=float, default=1.0, dest="risk_pct")
    p.add_argument("--max-position-pct", type=float, default=25.0, dest="max_position_pct")
    p.add_argument("--toke", type=float, default=100_000.0)
    p.add_argument("--session", action="store_true", help="részvényre a NY session-szűrő is")
    args = p.parse_args()

    kezdo_datum = pd.Timestamp(args.kezdet, tz="UTC")
    napok = (pd.Timestamp.now(tz="UTC") - kezdo_datum).days + 5

    print(f"\nA jelenlegi stratégia visszamérése — {args.kezdet}-tól, "
          f"{args.timeframe} gyertya, min_score={args.min_score}, "
          f"SL={args.sl_atr}×ATR TP={args.tp_atr}×ATR trail={args.trail_atr}×ATR")
    print(f"{len(SYMBOLS)} papír (tegnap jelzést kapott). Adatlekérés...\n")

    sorok = []
    for s in SYMBOLS:
        print(f"  {s:9s} ...", end=" ", flush=True)
        sor = egy_papir(s, kezdo_datum, napok, args)
        if "hiba" in sor:
            print(f"⚠ {sor['hiba']}")
        else:
            print(f"{sor['trade']:3d} trade, hozam {sor['hozam_%']:+.2f}%")
        sorok.append(sor)
        time.sleep(0.3)          # kímélje az API-t

    tabla = pd.DataFrame([s for s in sorok if "hiba" not in s])
    hibasok = [s for s in sorok if "hiba" in s]

    if tabla.empty:
        print("\nEgyetlen papírra sem sikerült backtestet futtatni.")
        if hibasok:
            print("Hibák:", {s["symbol"]: s["hiba"] for s in hibasok})
        return

    tabla = tabla.sort_values("hozam_%", ascending=False).reset_index(drop=True)

    # --- ÖSSZEGZŐ SOR: ha minden papírra egyenlő tőkét tettünk volna ---
    atlag_hozam = tabla["hozam_%"].mean()
    ossz_trade = int(tabla["trade"].sum())
    sulyozott_talalati = ((tabla["találati_%"] * tabla["trade"]).sum() / ossz_trade
                          if ossz_trade else 0)
    nyero_papir = int((tabla["hozam_%"] > 0).sum())

    print("\n" + "=" * 78)
    print("  EREDMÉNY — papíronként (mind $100k-ról, önállóan)")
    print("=" * 78)
    print(tabla.to_string(index=False))
    print("-" * 78)
    print(f"  ÁTLAGOS hozam papíronként : {atlag_hozam:+.2f}%")
    print(f"  nyereséges papír          : {nyero_papir}/{len(tabla)}")
    print(f"  összes trade              : {ossz_trade}")
    print(f"  súlyozott találati arány  : {sulyozott_talalati:.1f}%")
    if hibasok:
        print(f"  kihagyva (nincs adat)     : {', '.join(s['symbol'] for s in hibasok)}")
    print("=" * 78)

    tabla.to_csv("backtest_tegnapi_eredmeny.csv", index=False, encoding="utf-8-sig")
    print("\n  ✔ mentve: backtest_tegnapi_eredmeny.csv")
    try:
        tabla.to_excel("backtest_tegnapi_eredmeny.xlsx", index=False)
        print("  ✔ mentve: backtest_tegnapi_eredmeny.xlsx")
    except Exception:
        print("  (xlsx kihagyva — 'pip install openpyxl' ha kell Excel is)")

    print("\n  FIGYELEM: papíronkénti, önálló backtest (nem portfólió). Tegnap "
          "ezekből ténylegesen csak a QQQ nyílt meg. A múlt nem előrejelzés.\n")


if __name__ == "__main__":
    main()
