# backtest_overnight.py
# AZ OVERNIGHT TARTÁS ÚJRAMÉRÉSE — most már rendesen.
#
# ELŐZMÉNY ÉS ÖNKRITIKA: a szkript korábbi változata azt a következtetést adta, hogy az
# overnight tartás HATÁSTALAN. Ez a következtetés MÓDSZERTANI HIBÁN alapult: mind a négy
# vizsgált beállítás legalább 1R nyereséget követelt a napvégi tartáshoz. Egy külső
# átolvasás (2026-08-22) mutatott rá, hogy ez körkörös:
#
#     „Az overnight tartást azzal az indoklással kapcsoltad ki, hogy a nyertesek
#      napközben elérik a célt. Ha valójában ritkán érik el, akkor az overnight
#      nem hatástalan, csak sosem kapott esélyt."
#
# A kilépés-elemzés (elemzes_kilepesek.py) igazolta őket: 69 részvény-kötésből 54 (78%)
# NAPVÉGI ZÁRÁSSAL jön ki, és ezek közül mindössze 4 volt 1R felett. Vagyis a régi teszt
# gyakorlatilag azt mérte, hogy „ha szinte soha nem tartunk, akkor nem változik semmi".
#
# EZ A VÁLTOZAT VÉGIGSÖPRI A KÜSZÖBÖT (0R-től 1R-ig), variálja a pozíciószámot és a
# tartási napokat, KÜLÖN SZÁMOLJA a gap-kilépéseket (ez az overnight valódi kockázata),
# és walk-forwarddal ellenőrzi, hogy a nyertes beállítás nem egyetlen szakaszból jön-e.
#
# FONTOS KORLÁT: a szimulációban NINCS earnings-adat, ezért a sim NEM kerüli el a
# gyorsjelentéseket (az éles bot igen). Ez az overnight ellen torzít — vagyis ha itt
# javít, élesben legalább ennyire kellene.
#
# HASZNÁLAT:  python kutatas/backtest_overnight.py [--ablakok 4]
# A múlt nem előrejelzés; ez elemzés, nem tanács.

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
import argparse
import time

import pandas as pd

from strategy import add_indicators, score_entry_iranyos, NY_TZ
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


def _overnight_db(tr):
    """Hány kötés tartott át legalább egy éjszakát (a NY-nap eltér)?"""
    if tr is None or not len(tr):
        return 0
    be = pd.to_datetime(tr["entry_time"], utc=True).dt.tz_convert(NY_TZ).dt.date
    ki = pd.to_datetime(tr["exit_time"], utc=True).dt.tz_convert(NY_TZ).dt.date
    return int((ki != be).sum())


def _sor(nev, r):
    m, tr = r["metrics"], r["trades"]
    gap = 0
    if tr is not None and len(tr) and "reason" in tr.columns:
        gap = int(tr["reason"].astype(str).str.startswith("GAP").sum())
    return {
        "beállítás": nev,
        "hozam_%": round(m["teljes_hozam_pct"], 2),
        "max_dd_%": round(m["max_drawdown_pct"], 2),
        "trade": m["trade_szam"],
        "overnight": _overnight_db(tr),
        "GAP-kilépés": gap,
        "találat_%": round(m["talalati_arany_pct"], 1),
        "PF": round(m["profit_factor"], 2),
    }


def _ablak_pnl(r, kezd, veg):
    tr = r["trades"]
    if tr is None or not len(tr):
        return 0.0
    be = pd.to_datetime(tr["entry_time"], utc=True)
    return float(tr[(be >= kezd) & (be <= veg)]["pnl"].sum())


def main():
    ap = argparse.ArgumentParser(description="Az overnight tartás rendes újramérése.")
    ap.add_argument("--ablakok", type=int, default=4)
    ap.add_argument("--kezdet", default="2026-01-01")
    args = ap.parse_args()

    kezdo = pd.Timestamp(args.kezdet, tz="UTC")
    napok = (pd.Timestamp.now(tz="UTC") - kezdo).days + 5
    print("\n=== Órás adat lekérése (egyszer) ===")
    dfs = _adat(kezdo, napok)
    if not dfs:
        print("Nincs adat."); return

    # az ÉLES beállítás (kapu + 2/3), hogy a mérés a valóban futtatott rendszerre vonatkozzon
    kozos = dict(min_score=2, scorer=score_entry_iranyos,
                 kripto_trend_szuro=True, profit_vedelem=False)

    # A KÜSZÖB-SÖPRÉS a lényeg: a régi teszt csak az utolsó sort mérte (1R), ezért lett no-op.
    beallitasok = [
        ("ALAP — napvégi zárás",          dict(overnight_tartas=False)),
        ("bármely nyereség (0R) / 3nap / 1db",
         dict(overnight_tartas=True, overnight_min_r=0.0, overnight_max_napok=3, overnight_max_db=1)),
        ("0,25R / 3nap / 1db",
         dict(overnight_tartas=True, overnight_min_r=0.25, overnight_max_napok=3, overnight_max_db=1)),
        ("0,5R / 3nap / 1db",
         dict(overnight_tartas=True, overnight_min_r=0.5, overnight_max_napok=3, overnight_max_db=1)),
        ("1,0R / 3nap / 1db  (a RÉGI teszt)",
         dict(overnight_tartas=True, overnight_min_r=1.0, overnight_max_napok=3, overnight_max_db=1)),
        ("0,25R / 3nap / 3db  (több pozíció)",
         dict(overnight_tartas=True, overnight_min_r=0.25, overnight_max_napok=3, overnight_max_db=3)),
        ("0,25R / 5nap / 3db  (hosszabb tartás)",
         dict(overnight_tartas=True, overnight_min_r=0.25, overnight_max_napok=5, overnight_max_db=3)),
    ]

    print("\n=== Futtatás ===")
    sorok, eredmenyek = [], {}
    for nev, kw in beallitasok:
        r = portfolio_backtest(dfs, **kozos, **kw)
        if not r:
            continue
        eredmenyek[nev] = r
        sorok.append(_sor(nev, r)); s = sorok[-1]
        print(f"  {nev:38s} hozam {s['hozam_%']:+7.2f}%  maxDD {s['max_dd_%']:6.1f}%  "
              f"trade {s['trade']:3d}  overnight {s['overnight']:3d}  GAP {s['GAP-kilépés']:2d}  PF {s['PF']}")

    if not sorok:
        print("Nem született eredmény."); return
    tabla = pd.DataFrame(sorok)
    tabla.to_csv("backtest_overnight_eredmeny.csv", index=False, encoding="utf-8-sig")

    print("\n" + "=" * 104)
    print("  OVERNIGHT TARTÁS — küszöb-söprés (éles beállítás: kapu+2/3, kriptó trend BE, profit-védő KI)")
    print("=" * 104)
    print(tabla.to_string(index=False))
    print("=" * 104)

    alap = tabla.iloc[0]
    print(f"\n  Alap (napvégi zárás): hozam {alap['hozam_%']:+.2f}%, maxDD {alap['max_dd_%']:.1f}%, "
          f"{alap['trade']} kötés")
    print("\n  Ítélet beállításonként:")
    for _, r in tabla.iloc[1:].iterrows():
        dh = r["hozam_%"] - alap["hozam_%"]
        dd = r["max_dd_%"] - alap["max_dd_%"]
        if r["overnight"] <= alap["overnight"]:
            v = "NEM AKTIVÁLÓDOTT (a küszöb túl szigorú) — nem is mérünk vele semmit"
        elif dh > 0.5 and dd >= -1.0:
            v = "JAVÍT (több hozam, nem nagyobb drawdown)"
        elif dh > 0.5:
            v = "több hozam, DE nagyobb drawdown — mérlegelendő"
        elif dh < -0.5:
            v = "RONT — az éjszakai kockázat többe kerül, mint amennyit hoz"
        else:
            v = "semleges"
        print(f"    {r['beállítás']:38s} Δhozam {dh:+6.2f}%  ΔmaxDD {dd:+6.1f}%  "
              f"({r['overnight']:3d} overnight, {r['GAP-kilépés']:2d} gap) -> {v}")

    # --- walk-forward MINDEN aktivált variánsra ---
    # MÓDSZERTANI JAVÍTÁS: a korábbi változat CSAK a legmagasabb hozamú variánst vitte
    # walk-forwardra. Ez a lehető legrosszabb választás robusztusság-ellenőrzéshez:
    # hat próbálkozásból a maximumot kiválasztani pont az, ami túlilleszt (a legjobb
    # eredmény részben szerencse). Ezért MINDEGYIKET végigmérjük, és az dönt, melyik
    # KONZISZTENS — nem az, melyik hozta a legtöbbet összesítve.
    jelolt = tabla.iloc[1:]
    jelolt = jelolt[jelolt["overnight"] > alap["overnight"]]
    if len(jelolt):
        veg_ts_all = max(d["timestamp"].max() for d in dfs.values())
        hat_all = pd.date_range(kezdo, veg_ts_all, periods=args.ablakok + 1)
        print("\n" + "=" * 104)
        print(f"  WALK-FORWARD — MINDEN aktivált variáns vs ALAP, {args.ablakok} szakasz")
        print("=" * 104)
        osszes = []
        for nev in jelolt["beállítás"]:
            gy = 0
            reszek = []
            for i in range(args.ablakok):
                k, v = hat_all[i], hat_all[i + 1]
                a_p = _ablak_pnl(eredmenyek[alap["beállítás"]], k, v)
                b_p = _ablak_pnl(eredmenyek[nev], k, v)
                gy += int(b_p > a_p)
                reszek.append(b_p - a_p)
            # a legnagyobb egyedi szakasz-előny aránya: ha ez dominál, koncentrált a haszon
            ossz_delta = sum(reszek)
            legnagyobb = max(reszek) if reszek else 0
            koncentracio = (legnagyobb / ossz_delta * 100) if ossz_delta > 0 else float("nan")
            osszes.append({"beállítás": nev, "nyert_szakasz": f"{gy}/{args.ablakok}",
                           "össz_Δ": round(ossz_delta, 0),
                           "legnagyobb_szakasz_Δ": round(legnagyobb, 0),
                           "koncentráció_%": (round(koncentracio, 0)
                                              if koncentracio == koncentracio else "–")})
            print(f"    {nev:38s} {gy}/{args.ablakok} szakasz  össz Δ {ossz_delta:+10,.0f}  "
                  f"legnagyobb szakasz Δ {legnagyobb:+10,.0f}"
                  + (f"  ({koncentracio:.0f}%)" if koncentracio == koncentracio else ""))
        pd.DataFrame(osszes).to_csv("backtest_overnight_walkforward.csv",
                                    index=False, encoding="utf-8-sig")
        print("\n  A 'koncentráció' azt mutatja, hogy az össz-előny hány százaléka jön a")
        print("  LEGJOBB EGYETLEN szakaszból. 70% felett az előny egy időszak műterméke,")
        print("  nem stabil tulajdonság — akkor sem, ha az összesített szám szép.")
        print("  ✔ mentve: backtest_overnight_walkforward.csv")

        legjobb = jelolt.loc[jelolt["hozam_%"].idxmax(), "beállítás"]
        print("\n" + "=" * 104)
        print(f"  RÉSZLETEK — '{legjobb}' (a legmagasabb hozamú) vs ALAP")
        print("=" * 104)
        veg_ts = max(d["timestamp"].max() for d in dfs.values())
        hatarok = pd.date_range(kezdo, veg_ts, periods=args.ablakok + 1)
        nyert = 0
        wf_sorok = []
        for i in range(args.ablakok):
            k, v = hatarok[i], hatarok[i + 1]
            a_pnl = _ablak_pnl(eredmenyek[alap["beállítás"]], k, v)
            b_pnl = _ablak_pnl(eredmenyek[legjobb], k, v)
            jobb = b_pnl > a_pnl
            nyert += int(jobb)
            wf_sorok.append({"szakasz": f"{k.date()}→{v.date()}",
                             "ALAP_pnl": round(a_pnl, 0),
                             "overnight_pnl": round(b_pnl, 0),
                             "gyoztes": "overnight" if jobb else "ALAP"})
            print(f"    {str(k.date())}→{str(v.date())}   ALAP {a_pnl:+10,.0f}   "
                  f"overnight {b_pnl:+10,.0f}   {'overnight' if jobb else 'ALAP'}")
        print(f"\n  Az overnight {nyert}/{args.ablakok} szakaszban verte az alapot.")
        # A walk-forward EREDMÉNYE IS FÁJLBA MEGY — ez a döntő rész, ne kelljen
        # a konzolról visszamásolni.
        wf = pd.DataFrame(wf_sorok)
        wf.loc[len(wf)] = {"szakasz": f"ÖSSZEGZÉS ({legjobb})",
                           "ALAP_pnl": "", "overnight_pnl": "",
                           "gyoztes": f"overnight {nyert}/{args.ablakok} szakaszban jobb"}
        # KÜLÖN FÁJL! Korábban ez ugyanarra a névre írt, mint a fenti összesítő,
        # és FELÜLÍRTA azt — a konzolon mindkettő látszott, a fájlban csak ez maradt.
        wf.to_csv("backtest_overnight_wf_reszletek.csv", index=False, encoding="utf-8-sig")
        print("  ✔ mentve: backtest_overnight_wf_reszletek.csv (szakaszonkénti részletek)")
        if nyert >= args.ablakok - args.ablakok // 4:
            print("  -> KONZISZTENS. Érdemes tovább vizsgálni (előbb papír-számlán).")
        elif nyert > args.ablakok / 2:
            print("  -> VEGYES: az össz-előny meglehet, de nem tart ki minden szakaszban.")
        else:
            print("  -> NEM tart ki. A napvégi zárás marad.")
    else:
        print("\n  ⚠ EGYIK küszöb sem aktivált több overnight tartást, mint az alap.")
        print("    Ez azt jelenti, hogy a kötések a nap végén jellemzően VESZTESÉGBEN vannak,")
        print("    tehát még a 0R-es küszöb sem enged tartást. Ilyenkor az overnight kérdés")
        print("    nem a küszöbön múlik, hanem azon, hogy a rendszer napon belül nem termel")
        print("    elég nyitott nyereséget.")

    print("\n  ✔ mentve: backtest_overnight_eredmeny.csv")
    print("\n  A GAP-kilépés oszlop az overnight VALÓDI kockázata: ott a nyitó ár átugrotta")
    print("  a stopot, tehát rosszabb áron szálltunk ki, mint amit terveztünk.")
    print("  A sim NEM kerüli az earningset (nincs adat) — ez az overnight ELLEN torzít.")
    print("  A múlt nem előrejelzés; ez elemzés, nem tanács.\n")


if __name__ == "__main__":
    main()
