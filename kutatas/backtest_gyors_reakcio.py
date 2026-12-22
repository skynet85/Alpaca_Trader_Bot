# backtest_gyors_reakcio.py
# A "LAGGING INDIKÁTOR" KRITIKA KÖZVETLEN MÉRÉSE.
#
# A KRITIKA: "ezek nagy része késleltetett mutató — mire a jelzés felépül, az elmozdulás
# jelentős része már lezajlott." Ez TECHNIKAILAG IGAZ. A kérdés viszont az, hogy a
# késleltetés csökkentése JAVÍT-e az eredményen, vagy csak több téves jelzést hoz.
#
# Két, egymástól független módon lehet gyorsítani — mindkettőt mérjük:
#
#   1. GYORSABB PARAMÉTEREK: 12/26/9 helyett pl. 6/13/5. Ugyanaz a logika, rövidebb
#      átlagokkal -> hamarabb keresztez.
#   2. KORÁBBI TRIGGER: nem a tényleges kereszteződésre lépünk be, hanem a MACD-hisztogram
#      FORDULÁSÁRA (a különbség még negatív, de már nő). Ez tipikusan 1-3 gyertyával
#      előbb jelez, mint a kereszteződés.
#
# AMIT VÁRHATÓAN LÁTUNK (és ezért kell mérni): a gyorsítás TÖBB kötést hoz. Ha az él
# valódi, a többlet-kötés is nyereséges. Ha a jelenlegi lassúság valójában SZŰRŐ volt,
# akkor a gyorsítás rontani fog. Mindkét kimenetel hasznos válasz a kritikára.
#
# WALK-FORWARD: az össz-hozam félrevezető lehet, ezért szakaszonként is nézzük —
# egy variáns akkor komolyan veendő, ha a szakaszok TÖBBSÉGÉBEN jobb.
#
# HASZNÁLAT:  python kutatas/backtest_gyors_reakcio.py [--ablakok 4]
# A múlt nem előrejelzés; ez elemzés, nem tanács.

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
import argparse
import time
from functools import partial

import pandas as pd

from strategy import (add_indicators, score_entry, score_entry_gyors,
                      macd_parameterezve)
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
            df = df.copy()
            df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
            df = df[df["timestamp"] >= kezdo]
            dfs[s] = add_indicators(df)
            print(f"{len(dfs[s])} gyertya")
        except Exception as e:
            print(f"⚠ {str(e)[:35]}")
        time.sleep(0.25)
    return dfs


def _gyors_macd_oszlopok(dfs, gyors, lassu, jel):
    """Minden papírhoz kiszámolja a GYORS MACD-t külön oszlopnevekbe."""
    ki = {}
    for s, d in dfs.items():
        d2 = d.copy()
        m, j = macd_parameterezve(d2, gyors, lassu, jel)
        d2["macd_g"], d2["signal_g"] = m, j
        ki[s] = d2
    return ki


def _sor(nev, r):
    m = r["metrics"]
    return {"variáns": nev, "hozam_%": round(m["teljes_hozam_pct"], 2),
            "max_dd_%": round(m["max_drawdown_pct"], 2), "trade": m["trade_szam"],
            "találati_%": round(m["talalati_arany_pct"], 1),
            "profit_factor": round(m["profit_factor"], 2), "sharpe": round(m["sharpe"], 2)}


def _ablak_pnl(r, kezd, veg):
    tr = r["trades"]
    if tr is None or not len(tr):
        return 0.0, 0
    be = pd.to_datetime(tr["entry_time"], utc=True)
    a = tr[(be >= kezd) & (be <= veg)]
    return float(a["pnl"].sum()), len(a)


def main():
    ap = argparse.ArgumentParser(description="A késleltetés csökkentésének mérése.")
    ap.add_argument("--ablakok", type=int, default=4)
    ap.add_argument("--kezdet", default="2026-01-01")
    args = ap.parse_args()

    kezdo = pd.Timestamp(args.kezdet, tz="UTC")
    napok = (pd.Timestamp.now(tz="UTC") - kezdo).days + 5
    print("\n=== Órás adat lekérése (egyszer) ===")
    dfs = _adat(kezdo, napok)
    if not dfs:
        print("Nincs adat."); return

    # a gyors MACD-t előre kiszámoljuk, hogy a scorer csak olvassa
    dfs_g = _gyors_macd_oszlopok(dfs, 6, 13, 5)

    kozos = dict(min_score=6, kripto_trend_szuro=True, profit_vedelem=False)
    G = dict(macd_oszlop="macd_g", jel_oszlop="signal_g")

    variansok = [
        ("ALAP 12/26/9 kereszt", dfs,   dict(scorer=score_entry)),
        ("12/26/9 + hiszto-fordulás", dfs,
         dict(scorer=partial(score_entry_gyors, trigger="hiszto"))),
        ("GYORS 6/13/5 kereszt", dfs_g,
         dict(scorer=partial(score_entry_gyors, trigger="kereszt", **G))),
        ("GYORS 6/13/5 + hiszto", dfs_g,
         dict(scorer=partial(score_entry_gyors, trigger="hiszto", **G))),
    ]

    print("\n=== Teljes időszak ===")
    sorok, eredmenyek = [], {}
    for nev, adat, kw in variansok:
        r = portfolio_backtest(adat, **kozos, **kw)
        if not r:
            continue
        eredmenyek[nev] = r
        sorok.append(_sor(nev, r)); s = sorok[-1]
        print(f"  {nev:28s} hozam {s['hozam_%']:+7.2f}%  maxDD {s['max_dd_%']:6.1f}%  "
              f"trade {s['trade']:3d}  PF {s['profit_factor']}")

    if not sorok:
        print("Nem született eredmény."); return
    tabla = pd.DataFrame(sorok)
    tabla.to_csv("backtest_gyors_reakcio_eredmeny.csv", index=False, encoding="utf-8-sig")

    print("\n" + "=" * 96)
    print("  A KÉSLELTETÉS CSÖKKENTÉSÉNEK HATÁSA (min_score=6, kriptó trend BE, profit-védő KI)")
    print("=" * 96)
    print(tabla.to_string(index=False))
    print("=" * 96)

    alap = tabla.iloc[0]
    print(f"\n  Alap: {alap['hozam_%']:+.2f}%, {alap['trade']} kötés")
    for _, r in tabla.iloc[1:].iterrows():
        dh = r["hozam_%"] - alap["hozam_%"]
        dt = r["trade"] - alap["trade"]
        if dh > 0.5:
            v = "JAVÍT — a korábbi belépés itt tényleg ért valamit"
        elif dh < -0.5:
            v = "RONT — a 'lassúság' valójában SZŰRŐ volt (a korai jelzések tévesek)"
        else:
            v = "semleges"
        print(f"    {r['variáns']:28s} Δhozam {dh:+6.2f}%  Δkötés {dt:+4d}  -> {v}")

    # --- walk-forward: szakaszonként is kitart-e? ---
    veg_ts = max(d["timestamp"].max() for d in dfs.values())
    hatarok = pd.date_range(kezdo, veg_ts, periods=args.ablakok + 1)
    print("\n" + "=" * 96)
    print(f"  WALK-FORWARD — {args.ablakok} szakasz (csak az adott szakaszban NYÍLT kötések)")
    print("=" * 96)
    alap_nev = variansok[0][0]
    fej = f"  {'szakasz':<22}" + "".join(f"{n[:20]:>22}" for n in eredmenyek)
    print(fej)
    gyoztes = {n: 0 for n in eredmenyek if n != alap_nev}
    for i in range(args.ablakok):
        k, v = hatarok[i], hatarok[i + 1]
        sor = f"  {str(k.date())+'→'+str(v.date()):<22}"
        alap_pnl, _ = _ablak_pnl(eredmenyek[alap_nev], k, v)
        for nev, r in eredmenyek.items():
            pnl, db = _ablak_pnl(r, k, v)
            sor += f"{pnl:>15,.0f} ({db:2d})"
            if nev != alap_nev and pnl > alap_pnl:
                gyoztes[nev] += 1
        print(sor)
    print("\n  Hány szakaszban verte az ALAP-ot:")
    for n, db in gyoztes.items():
        itelet = ("KONZISZTENS" if db >= args.ablakok - args.ablakok // 4
                  else "vegyes" if db > args.ablakok / 2 else "NEM tart ki")
        print(f"    {n:28s} {db}/{args.ablakok}  -> {itelet}")

    print("\n  ✔ mentve: backtest_gyors_reakcio_eredmeny.csv")
    print("\n  ÉRTELMEZÉS: ha a gyorsabb variánsok ROSSZABBAK, az nem a kritika cáfolata —")
    print("  azt jelenti, hogy ebben a rendszerben a késleltetés SZŰRŐKÉNT is működik:")
    print("  a lassabb megerősítés kiszűri a téves fordulatokat. Ez legitim válasz.")
    print("  A múlt nem előrejelzés; ez elemzés, nem tanács.\n")


if __name__ == "__main__":
    main()
