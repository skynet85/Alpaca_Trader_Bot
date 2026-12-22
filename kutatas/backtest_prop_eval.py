# backtest_prop_eval.py
# PROP-ÉRTÉKELÉS SZIMULÁTOR — átmenne-e a stratégiánk egy prop cég kihívásán?
#
# A kérdés nem az, hogy "nyerő-e a stratégia", hanem hogy egy PROP CÉG SZABÁLYAI
# közt átmenne-e az értékelésen (evalon):
#   - PROFITCÉL:        el kell érni X%-ot (pl. +8%)
#   - MAX DRAWDOWN:     nem eshet a csúcs alá Y%-nál többet (pl. 6%, nap végi)
#   - NAPI VESZTESÉG:   egyetlen nap sem bukhat Z%-nál többet (pl. 4%)
#   - KONZISZTENCIA:    egyetlen nap se adja a teljes profit >K%-át (SoloClash: 50%)
#   - MIN. NAPOK:       legalább N kereskedési nap kell (SoloClash: 2)
# Az eval AKKOR sikeres, ha a profitcélt eléri MIELŐTT bármelyik szabályt sérti.
#
# A stratégia a BEVEZETETT konfiguráción fut (min_score=6, kriptó trend-szűrő,
# profit-védő KI — a visszamérés szerint az ront). A tőke a PROP SZÁMLA mérete
# (alap: $50k), így a méretezés is a valós evalt tükrözi.
#
# HASZNÁLAT:
#   python kutatas/backtest_prop_eval.py
#   python kutatas/backtest_prop_eval.py --toke 100000 --kezdet 2026-01-01
#
# FONTOS: az adatlekérés a valós Alpaca-adatot használja (a gépeden fut). A múlt
# nem előrejelzés — ez elemzés, nem tanács, és nem is prop-ajánlás.

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
import argparse
import time

import pandas as pd

from strategy import add_indicators, NY_TZ
from backtest_portfolio import portfolio_backtest

# Likvid, valóban kereskedhető univerzum — NEM a penny-stockos visszamérő-lista.
# Ez tükrözi, mit kereskedne a bot egy funded számlán.
PROP_SYMBOLS = [
    "QQQ", "SPY", "IWM", "DIA",
    "AAPL", "MSFT", "NVDA", "AMD", "MU", "TSLA", "GOOGL", "META", "AMZN", "NFLX",
    "ETH/USD", "BTC/USD", "SOL/USD",
]

# Tipikus prop-értékelési szabálykészletek (a valós cégek nagyjából ezek körül mozognak).
# cel/max_dd/napi/konzisztencia %-ban, min_napok darabban.
PRESETEK = [
    # nev,                    cel,  max_dd, napi, konzisztencia, min_napok
    ("Laza 2-fázis",          8.0,  12.0,   6.0,   0.0,           2),
    ("Tipikus 2-fázis",       8.0,  10.0,   5.0,   0.0,           3),
    ("SoloClash-szerű (EOD)", 8.0,   6.0,   4.0,  50.0,           2),
    ("Szigorú 1-fázis",      10.0,   6.0,   4.0,  40.0,           3),
]


def napi_bontas(equity_df, capital):
    """Az esemény-szintű equity-görbéből NAPI (NY) összesítés: nyitó/záró/min/max,
    napi P/L és kumulált P/L. Ez a prop-szabályok kiértékelésének alapja."""
    e = equity_df.copy()
    e["nap"] = pd.to_datetime(e["timestamp"], utc=True).dt.tz_convert(NY_TZ).dt.date
    g = e.groupby("nap")["equity"].agg(nyito="first", zaro="last", low="min", high="max").reset_index()
    g["bazis"] = g["zaro"].shift(1).fillna(capital)     # a nap kiinduló egyenlege = előző záró
    g["napi_pnl"] = g["zaro"] - g["bazis"]
    g["napi_low_pnl"] = g["low"] - g["bazis"]           # intraday legrosszabb a naphoz képest
    g["kum_pnl"] = g["zaro"] - capital
    return g


def prop_ertekeles(napi, capital, cel_pct, max_dd_pct, napi_veszt_pct,
                   konzisztencia_pct, min_napok, kereskedett_napok):
    """Napi bontás -> ÁTMEGY/BUKIK. Időrendben lépked; az első döntő esemény számít."""
    cel = capital * cel_pct / 100.0
    max_dd = capital * max_dd_pct / 100.0
    napi_veszt = capital * napi_veszt_pct / 100.0

    csucs_eod = capital           # a legmagasabb NAP VÉGI egyenleg (EOD-drawdownhoz)
    for n, sor in enumerate(napi.itertuples(index=False), start=1):
        # 1) NAPI VESZTESÉG-LIMIT — intraday mélypont a nap bázisához képest
        if napi_veszt_pct > 0 and sor.napi_low_pnl <= -napi_veszt:
            return {"eredmeny": "BUKIK", "ok": "napi veszteséglimit",
                    "nap": str(sor.nap), "napok": n,
                    "reszlet": f"aznap intraday {sor.napi_low_pnl:+,.0f}$ (limit -{napi_veszt:,.0f}$)"}
        # 2) MAX DRAWDOWN — intraday mélypont a legmagasabb nap végi csúcshoz képest
        if max_dd_pct > 0 and sor.low <= csucs_eod - max_dd:
            return {"eredmeny": "BUKIK", "ok": "max drawdown",
                    "nap": str(sor.nap), "napok": n,
                    "reszlet": f"equity {sor.low:,.0f}$ < csúcs {csucs_eod:,.0f}$ − {max_dd:,.0f}$"}
        # 3) PROFITCÉL — nap végi kumulált a cél felett + min. napok + konzisztencia
        if sor.kum_pnl >= cel and n >= min_napok and kereskedett_napok >= min_napok:
            # konzisztencia: a legjobb egyetlen nap nem lehet a teljes profit >K%-a
            eddig = napi.iloc[:n]
            legjobb_nap = eddig["napi_pnl"].max()
            ossz = eddig["kum_pnl"].iloc[-1]
            arany = (legjobb_nap / ossz * 100) if ossz > 0 else 0.0
            if konzisztencia_pct > 0 and arany > konzisztencia_pct:
                continue        # túl egyenetlen — még nem érvényes teljesítés, kell több nap
            return {"eredmeny": "ÁTMEGY", "ok": "profitcél elérve",
                    "nap": str(sor.nap), "napok": n,
                    "reszlet": f"kum {sor.kum_pnl:+,.0f}$ (cél {cel:,.0f}$), "
                               f"legjobb nap a profit {arany:.0f}%-a"}
        # nap végi csúcs frissítése (EOD-drawdown vonal csak nap végén lép feljebb)
        csucs_eod = max(csucs_eod, sor.zaro)

    # végigért, cél nélkül
    veg_kum = napi["kum_pnl"].iloc[-1] if len(napi) else 0.0
    return {"eredmeny": "NEM TELJESÍTI", "ok": "túl lassú (a cél nem teljesült a periódusban)",
            "nap": "-", "napok": len(napi),
            "reszlet": f"záró kumulált {veg_kum:+,.0f}$ (cél {cel:,.0f}$ lett volna)"}


def main():
    ap = argparse.ArgumentParser(description="Prop-értékelés szimulátor a bevezetett stratégián.")
    ap.add_argument("--kezdet", default="2026-01-01")
    ap.add_argument("--timeframe", default="hour", choices=["hour", "15min"])
    ap.add_argument("--toke", type=float, default=50_000.0, help="prop számla mérete (alap: 50000)")
    ap.add_argument("--min-score", type=int, default=6)
    args = ap.parse_args()

    from backtest import fetch_data
    kezdo = pd.Timestamp(args.kezdet, tz="UTC")
    napok = (pd.Timestamp.now(tz="UTC") - kezdo).days + 5

    print(f"\nPROP-EVAL — {args.kezdet}-tól, ${args.toke:,.0f} számla, {args.timeframe} gyertya")
    print(f"{len(PROP_SYMBOLS)} likvid papír. Adatlekérés...\n")
    dfs = {}
    for s in PROP_SYMBOLS:
        print(f"  {s:9s} ...", end=" ", flush=True)
        try:
            df = fetch_data(s, napok, args.timeframe)
            if df is None or df.empty:
                print("⚠ nincs adat"); continue
            df = df.copy(); df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
            df = df[df["timestamp"] >= kezdo]
            dfs[s] = add_indicators(df)
            print(f"{len(dfs[s])} gyertya")
        except Exception as e:
            print(f"⚠ {str(e)[:40]}")
        time.sleep(0.3)
    if not dfs:
        print("\nNincs adat."); return

    # A BEVEZETETT konfiguráció: min_score=6, kriptó trend-szűrő BE, profit-védő KI.
    r = portfolio_backtest(dfs, capital=args.toke, min_score=args.min_score,
                           kripto_trend_szuro=True, profit_vedelem=False)
    if not r or not len(r["equity"]):
        print("Nincs equity-görbe."); return

    napi = napi_bontas(r["equity"], args.toke)
    tr = r["trades"]
    kereskedett_napok = 0
    if len(tr):
        be = pd.to_datetime(tr["entry_time"], utc=True).dt.tz_convert(NY_TZ).dt.date
        kereskedett_napok = be.nunique()
    m = r["metrics"]

    print("\n" + "=" * 74)
    print(f"  STRATÉGIA a perióduson: hozam {m['teljes_hozam_pct']:+.2f}%, "
          f"maxDD {m['max_drawdown_pct']:.2f}%, {m['trade_szam']} trade, "
          f"{kereskedett_napok} kereskedési nap")
    print("=" * 74)
    print(f"  {'szabálykészlet':24s} {'cél':>5s} {'maxDD':>6s} {'napi':>5s} {'konz':>5s}  EREDMÉNY")
    print("-" * 74)
    sorok = []
    for nev, cel, dd, napi_v, konz, minn in PRESETEK:
        v = prop_ertekeles(napi, args.toke, cel, dd, napi_v, konz, minn, kereskedett_napok)
        jel = {"ÁTMEGY": "✅", "BUKIK": "❌", "NEM TELJESÍTI": "⏳"}.get(v["eredmeny"], "?")
        print(f"  {nev:24s} {cel:4.0f}% {dd:5.0f}% {napi_v:4.0f}% {konz:4.0f}%  "
              f"{jel} {v['eredmeny']}  ({v['ok']}, {v['napok']} nap)")
        print(f"       └ {v['reszlet']}")
        sorok.append({"szabalykeszlet": nev, "cel_pct": cel, "max_dd_pct": dd,
                      "napi_veszt_pct": napi_v, "konzisztencia_pct": konz,
                      "eredmeny": v["eredmeny"], "ok": v["ok"], "nap": v["nap"],
                      "napok": v["napok"], "reszlet": v["reszlet"]})
    print("=" * 74)

    pd.DataFrame(sorok).to_csv("backtest_prop_eval_eredmeny.csv", index=False, encoding="utf-8-sig")
    napi.to_csv("backtest_prop_eval_napi.csv", index=False, encoding="utf-8-sig")
    print("\n  ✔ mentve: backtest_prop_eval_eredmeny.csv, backtest_prop_eval_napi.csv")
    print("  Emlékeztető: a legtöbb prop-cél (+8%) gyors elérést vár. Ha a stratégia")
    print("  'NEM TELJESÍTI', az azt jelenti, hogy az éle túl lassú egy ilyen evalhoz —")
    print("  nem feltétlenül rossz stratégia, csak más a feladatprofil. A múlt nem jóslat.\n")


if __name__ == "__main__":
    main()
