# walkforward.py
# WALK-FORWARD VALIDÁCIÓ — a túlillesztés (overfitting) elleni fő eszköz.
#
# A PROBLÉMA: ha a teljes historikus adaton keresed a legjobb paramétert (pl. min_score),
# akkor a múltra illesztesz. A szép backtest ilyenkor önámítás — élesben szétesik.
#
# A MEGOLDÁS: az adatot egymást követő szakaszokra bontjuk. Minden szakaszban
#   1. a TANÍTÓ ablakon megkeressük a legjobb paramétert (in-sample, IS),
#   2. és a KÖVETKEZŐ, NEM LÁTOTT ablakon mérjük vele az eredményt (out-of-sample, OOS).
# Csak az OOS eredmény mond bármit a jövőbeli teljesítményről.
#
# ÉRTELMEZÉS: ha az IS eredmény jó, de az OOS gyenge/negatív -> túlillesztés,
# a stratégia nem általánosít. Ha az OOS is stabil -> van esély valódi edge-re.
#
# Használat:
#   python kutatas/walkforward.py --symbol QQQ --days 365
#   python kutatas/walkforward.py --symbol QQQ --days 720 --train 1000 --test 300 --metric sharpe
#
# Nem befektetési tanács.

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
import argparse

import numpy as np
import pandas as pd

from backtest import backtest, fetch_data
from strategy import MAX_SCORE

# Az indikátorokhoz szükséges bemelegítés (SMA200 + 100 gyertyás ATR-percentilis)
WARMUP = 300


def _metrika(eredmeny, nev):
    if eredmeny is None:
        return None
    m = eredmeny["metrics"]
    if m["trade_szam"] == 0:
        return None
    if nev == "sharpe":
        return m["sharpe"]
    if nev == "hozam":
        return m["teljes_hozam_pct"]
    if nev == "pf":
        pf = m["profit_factor"]
        return 10.0 if pf == float("inf") else pf
    return m["sharpe"]


def optimalizal(df_resz, parameterek, metrika, **kozos):
    """A tanító ablakon végigpróbálja a paramétereket. Visszaad: (legjobb_param, IS_ertek)."""
    legjobb, legjobb_ertek = None, -np.inf
    for p in parameterek:
        try:
            r = backtest(df_resz, **p, **kozos)
        except Exception:
            continue
        ertek = _metrika(r, metrika)
        if ertek is not None and ertek > legjobb_ertek:
            legjobb, legjobb_ertek = p, ertek
    return legjobb, (legjobb_ertek if legjobb else None)


def walkforward(df, train_bars, test_bars, parameterek, metrika="sharpe", **kozos):
    """Gördülő tanító/teszt ablakok. Visszaad: (fold-lista, összesített OOS trade-ek)."""
    foldok = []
    oos_trades = []
    n = len(df)
    start = WARMUP

    while start + train_bars + test_bars <= n:
        tr_a, tr_b = start, start + train_bars
        te_a, te_b = tr_b, tr_b + test_bars

        # A szeletekhez mindig adunk bemelegítést, hogy az indikátorok érvényesek legyenek
        train_df = df.iloc[tr_a - WARMUP:tr_b].reset_index(drop=True)
        test_df = df.iloc[te_a - WARMUP:te_b].reset_index(drop=True)

        best, is_ertek = optimalizal(train_df, parameterek, metrika, **kozos)
        if best is None:
            start += test_bars
            continue

        r_oos = backtest(test_df, **best, **kozos)
        oos_ertek = _metrika(r_oos, metrika)
        m = r_oos["metrics"] if r_oos else None

        foldok.append({
            "fold": len(foldok) + 1,
            "tanito": f"{tr_a}-{tr_b}", "teszt": f"{te_a}-{te_b}",
            "param": best,
            "IS": is_ertek,
            "OOS": oos_ertek,
            "OOS_trade": m["trade_szam"] if m else 0,
            "OOS_hozam": m["teljes_hozam_pct"] if m else 0.0,
            "OOS_maxDD": m["max_drawdown_pct"] if m else 0.0,
        })
        if r_oos is not None and not r_oos["trades"].empty:
            oos_trades.append(r_oos["trades"])

        start += test_bars  # gördülés

    return foldok, (pd.concat(oos_trades, ignore_index=True) if oos_trades else pd.DataFrame())


def riport(foldok, oos_trades, metrika):
    print("\n" + "=" * 78)
    print("  WALK-FORWARD EREDMÉNY")
    print("=" * 78)
    if not foldok:
        print("  Nem volt elég adat egyetlen teljes tanító+teszt ablakhoz sem.")
        print(f"  Kell: {WARMUP} bemelegítés + tanító + teszt gyertya. Növeld a --days értéket,")
        print("  vagy csökkentsd a --train / --test méretet.")
        return

    print(f"\n{'Fold':<5}{'Paraméterek':<28}{'IS ' + metrika:>12}{'OOS ' + metrika:>12}"
          f"{'OOS trade':>11}{'OOS hozam%':>12}{'OOS maxDD%':>12}")
    print("-" * 78)
    for f in foldok:
        p = ", ".join(f"{k}={v}" for k, v in f["param"].items())
        is_e = f"{f['IS']:.2f}" if f["IS"] is not None else "n/a"
        oos_e = f"{f['OOS']:.2f}" if f["OOS"] is not None else "n/a"
        print(f"{f['fold']:<5}{p:<28}{is_e:>12}{oos_e:>12}"
              f"{f['OOS_trade']:>11}{f['OOS_hozam']:>12.2f}{f['OOS_maxDD']:>12.2f}")

    is_ertekek = [f["IS"] for f in foldok if f["IS"] is not None]
    oos_ertekek = [f["OOS"] for f in foldok if f["OOS"] is not None]
    oos_hozamok = [f["OOS_hozam"] for f in foldok]
    oos_trade_ossz = sum(f["OOS_trade"] for f in foldok)

    print("\n" + "-" * 78)
    print(f"  Átlagos IS  {metrika}: {np.mean(is_ertekek):+.3f}" if is_ertekek else "  IS: n/a")
    print(f"  Átlagos OOS {metrika}: {np.mean(oos_ertekek):+.3f}" if oos_ertekek else "  OOS: n/a")
    print(f"  OOS hozamok összege: {sum(oos_hozamok):+.2f}%   |   Összes OOS trade: {oos_trade_ossz}")
    if oos_ertekek:
        nyeresekes_foldok = sum(1 for h in oos_hozamok if h > 0)
        print(f"  Nyereséges foldok: {nyeresekes_foldok}/{len(foldok)}")

    # Paraméter-stabilitás: ugrál-e a "legjobb" beállítás foldról foldra?
    kulcsok = foldok[0]["param"].keys()
    print("\n  Paraméter-stabilitás (ha ugrál, az túlillesztésre utal):")
    for k in kulcsok:
        ertekek = [f["param"][k] for f in foldok]
        egyedi = sorted(set(ertekek))
        print(f"     {k}: {ertekek}  -> {len(egyedi)} különböző érték")

    # VERDIKT
    print("\n" + "=" * 78)
    print("  VERDIKT")
    print("=" * 78)
    if not oos_ertekek:
        print("  Nem volt értékelhető OOS eredmény (túl kevés trade).")
    else:
        atlag_is, atlag_oos = np.mean(is_ertekek), np.mean(oos_ertekek)
        if atlag_oos <= 0:
            print("  ❌ Az OOS eredmény NEM pozitív — a stratégia nem általánosít.")
            print("     Ne kereskedj vele élesben. A szép IS eredmény túlillesztés.")
        elif atlag_oos < atlag_is * 0.5:
            print("  ⚠️ Az OOS jóval gyengébb az IS-nél (romlás > 50%) — erős túlillesztés-gyanú.")
            print("     Egyszerűsíts (kevesebb paraméter), vagy növeld a tanító ablakot.")
        else:
            print("  ✅ Az OOS eredmény pozitív és arányban van az IS-sel — ez a jó eset.")
            print("     Ez NEM garancia, csak azt jelenti, hogy nem triviálisan túlillesztett.")
        if oos_trade_ossz < 30:
            print(f"\n  ⚠️ Kevés OOS trade ({oos_trade_ossz}) — 30 alatt az eredmény nagyrészt véletlen.")
    print()


def main():
    p = argparse.ArgumentParser(description="Walk-forward validáció a túlillesztés ellenőrzésére.")
    p.add_argument("--symbol", default="QQQ")
    p.add_argument("--days", type=int, default=365)
    p.add_argument("--timeframe", default="hour", choices=["day", "hour", "15min", "minute"])
    p.add_argument("--train", type=int, default=1000, help="Tanító ablak gyertyában")
    p.add_argument("--test", type=int, default=300, help="Teszt ablak gyertyában")
    p.add_argument("--metric", default="sharpe", choices=["sharpe", "hozam", "pf"])
    p.add_argument("--capital", type=float, default=100_000.0)
    p.add_argument("--risk", type=float, default=1.0)
    p.add_argument("--slippage-bps", type=float, default=5.0)
    p.add_argument("--no-short", action="store_true")
    p.add_argument("--grid-atr", action="store_true",
                   help="A stop/cél ATR-szorzókat is optimalizálja (lassabb, nagyobb túlillesztés-kockázat)")
    args = p.parse_args()

    print(f"Adatok letöltése: {args.symbol} | {args.days} nap | {args.timeframe} gyertya...")
    df = fetch_data(args.symbol, args.days, args.timeframe)
    if df.empty:
        print("Nincs adat. Próbálj más terméket/időszakot.")
        return
    print(f"Betöltve: {len(df)} gyertya. Bemelegítés: {WARMUP}, tanító: {args.train}, teszt: {args.test}")

    # Paraméterrács — szándékosan SZŰK, mert minden extra paraméter növeli a túlillesztést
    parameterek = [{"min_score": s} for s in range(3, MAX_SCORE + 1)]
    if args.grid_atr:
        parameterek = [{"min_score": s, "sl_atr": sl, "tp_atr": tp}
                       for s in range(3, MAX_SCORE + 1)
                       for sl in (1.5, 2.0, 3.0)
                       for tp in (3.0, 4.0, 6.0)]
    print(f"Paraméter-kombinációk foldonként: {len(parameterek)}")

    kozos = dict(capital=args.capital, risk_pct=args.risk, slippage_bps=args.slippage_bps,
                 allow_short=not args.no_short)

    foldok, oos_trades = walkforward(df, args.train, args.test, parameterek, args.metric, **kozos)
    riport(foldok, oos_trades, args.metric)

    if not oos_trades.empty:
        oos_trades.to_csv(f"walkforward_oos_trades_{args.symbol}.csv", index=False)
        print(f"  OOS trade-ek mentve: walkforward_oos_trades_{args.symbol}.csv\n")


if __name__ == "__main__":
    main()
