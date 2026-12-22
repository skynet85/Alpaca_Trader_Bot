# backtest_profit_vedelem.py
# A NAPI PROFIT-VÉDŐ (trailing give-back) hatásának mérése valós adaton.
#
# A kérdés: a profit-védő JAVÍT vagy RONT? Megvéd a visszaeséstől (kisebb
# drawdown), de le is vághat egy jó napot (kisebb hozam). Ez a szkript a
# BEVEZETETT konfiguráción (min_score=6, kriptó trend-szűrő) futtatja végig a
# 2026-01-01-től máig tartó időszakot, több profit-védő beállítással, és
# összeveti — hogy ne tippből, hanem ADATBÓL állítsuk a küszöböt.
#
# HASZNÁLAT:  python kutatas/backtest_profit_vedelem.py
#
# FONTOS: a backtest $100k tőkén fut — pont mint a paper-számlád —, ezért a
# $150 aktiválás / 50% megtartás közvetlenül a live beállításodat méri.
# A múlt nem előrejelzés.

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
import time
import pandas as pd

from strategy import add_indicators
from backtest_portfolio import portfolio_backtest, SYMBOLS


def _adat(kezdo, napok):
    from backtest import fetch_data
    dfs = {}
    for s in SYMBOLS:
        print(f"    {s:9s} ...", end=" ", flush=True)
        try:
            df = fetch_data(s, napok, "hour")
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


def _pv_zarasok(r):
    tr = r["trades"]
    return sum(1 for _, t in tr.iterrows() if t.get("reason") == "profit-védő") if len(tr) else 0


def _sor(nev, r):
    m = r["metrics"]
    return {"beállítás": nev, "hozam_%": round(m["teljes_hozam_pct"], 2),
            "max_dd_%": round(m["max_drawdown_pct"], 2), "trade": m["trade_szam"],
            "profit_védő_zárás": _pv_zarasok(r),
            "találati_%": round(m["talalati_arany_pct"], 1),
            "sharpe": round(m["sharpe"], 2)}


def main():
    kezdo = pd.Timestamp("2026-01-01", tz="UTC")
    napok = (pd.Timestamp.now(tz="UTC") - kezdo).days + 5
    print("\n=== Órás adat lekérése (egyszer) ===")
    dfs = _adat(kezdo, napok)
    if not dfs:
        print("Nincs adat."); return

    # a BEVEZETETT konfiguráció + a profit-védő különböző beállításai
    kozos = dict(min_score=6, kripto_trend_szuro=True)
    beallitasok = [
        ("Profit-védő KI (alap)",      dict(profit_vedelem=False)),
        ("aktiv $150 / megtart 50%",   dict(profit_vedelem=True, profit_aktivalas=150, profit_megtart_pct=50)),
        ("aktiv $100 / megtart 60%",   dict(profit_vedelem=True, profit_aktivalas=100, profit_megtart_pct=60)),
        ("aktiv $250 / megtart 40%",   dict(profit_vedelem=True, profit_aktivalas=250, profit_megtart_pct=40)),
        ("aktiv $150 / megtart 70%",   dict(profit_vedelem=True, profit_aktivalas=150, profit_megtart_pct=70)),
        ("aktiv $300 / megtart 50%",   dict(profit_vedelem=True, profit_aktivalas=300, profit_megtart_pct=50)),
    ]

    print("\n=== Futtatás ===")
    sorok = []
    for nev, kw in beallitasok:
        r = portfolio_backtest(dfs, **kozos, **kw)
        if r:
            sorok.append(_sor(nev, r))
            s = sorok[-1]
            print(f"  {nev:26s} hozam {s['hozam_%']:+7.2f}%  maxDD {s['max_dd_%']:6.1f}%  "
                  f"trade {s['trade']:3d}  pv-zárás {s['profit_védő_zárás']}")

    tabla = pd.DataFrame(sorok)
    tabla.to_csv("backtest_profit_vedelem_eredmeny.csv", index=False, encoding="utf-8-sig")

    print("\n" + "=" * 78)
    print("  PROFIT-VÉDŐ HATÁSA (portfólió, $100k, min_score=6 + kriptó trend)")
    print("=" * 78)
    print(tabla.to_string(index=False))
    print("=" * 78)

    alap = tabla.iloc[0]
    print(f"\n  Alap (védő nélkül): hozam {alap['hozam_%']:+.2f}%, maxDD {alap['max_dd_%']:.1f}%")
    print("  Ítélet beállításonként (a hozam-ÉS-drawdown együtt számít):")
    for _, r in tabla.iloc[1:].iterrows():
        dh = r["hozam_%"] - alap["hozam_%"]
        dd = r["max_dd_%"] - alap["max_dd_%"]     # kevésbé negatív = jobb
        if dh >= -0.5 and dd > 0.5:
            v = "JAVÍT (kisebb drawdown, alig kevesebb hozam)"
        elif dh > 0:
            v = "JAVÍT (nagyobb hozam is)"
        elif dh < -1.0:
            v = "RONT (a hozamot érdemben levágja)"
        else:
            v = "semleges/vegyes"
        print(f"    {r['beállítás']:26s} Δhozam {dh:+5.2f}%  ΔmaxDD {dd:+5.1f}%  -> {v}")
    print("\n  ✔ mentve: backtest_profit_vedelem_eredmeny.csv")
    print("  Ha egyik sem javít érdemben, a profit-védő inkább pszichológiai kényelem,")
    print("  mint statisztikai él — de akkor is jogos, ha a visszaesést nehéz elviselni.\n")


if __name__ == "__main__":
    main()
