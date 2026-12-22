# backtest_konfluencia_wf.py
# WALK-FORWARD a "kapu + 2/3 irány" vs a jelenlegi "6/6" párra.
#
# MIÉRT: a backtest_konfluencia.py egyetlen IN-SAMPLE futáson azt mutatta, hogy a peer
# architektúrája (iránytalan jelek KAPUnak, csak az irányos jelek szavaznak, és elég 2/3)
# jobb: +6.3% vs +1.15%, PF 1.34 vs 1.09, ~duplázott kötésszám. DE egyetlen futás lehet
# egyetlen szerencsés időszak műterméke — pont ezen buktak el a futures/pairs próbák
# (szép IS, majd OOS-en megfordult). Ez a szkript a kérdést dönti el:
#
#   A "kapu + 2/3" előny KITART-e időben, vagy egy-két ablak hordozza?
#
# HOGYAN: az évet SZEKVENCIÁLIS, NEM ÁTFEDŐ ablakokra vágjuk (alap: 4). Minden ablakban
# CSAK az adott ablakban NYÍLT trade-eket mérjük (a portfolio_backtest belepes_kezdes/veg
# paramétere pontosan ezt adja: a tartományon KÍVÜL nincs új belépés, de a meglévők
# kezelése tovább fut). Ablakonként összevetjük a két beállítást, és megnézzük, HÁNY
# ablakban veri a 2/3 a 6/6-ot — ez a robusztusság mércéje, nem az össz-hozam.
#
# HASZNÁLAT:  python kutatas/backtest_konfluencia_wf.py [--ablakok 4]
# A múlt nem előrejelzés; ez elemzés, nem tanács.

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
import argparse
import time
from functools import partial

import pandas as pd

from strategy import add_indicators, score_entry, score_entry_iranyos, score_entry_auto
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


def _ablak_metrika(r, kezd, veg, capital):
    """Az adott ablakban NYÍLT trade-ekből számolt metrika (nem a teljes equity-görbéből)."""
    tr = r["trades"]
    if tr is None or not len(tr):
        return dict(trade=0, pnl=0.0, hozam_pct=0.0, talalati_pct=0.0, profit_factor=0.0)
    be = pd.to_datetime(tr["entry_time"], utc=True)
    ablak = tr[(be >= kezd) & (be <= veg)]
    n = len(ablak)
    if not n:
        return dict(trade=0, pnl=0.0, hozam_pct=0.0, talalati_pct=0.0, profit_factor=0.0)
    pnl = float(ablak["pnl"].sum())
    wins = ablak[ablak["pnl"] > 0]["pnl"].sum()
    loss = -ablak[ablak["pnl"] <= 0]["pnl"].sum()
    pf = (wins / loss) if loss > 0 else 999.0
    return dict(trade=n, pnl=pnl, hozam_pct=pnl / capital * 100,
                talalati_pct=len(ablak[ablak["pnl"] > 0]) / n * 100, profit_factor=pf)


def main():
    ap = argparse.ArgumentParser(description="Walk-forward: kapu+2/3 vs 6/6.")
    ap.add_argument("--ablakok", type=int, default=4)
    ap.add_argument("--kezdet", default="2026-01-01")
    args = ap.parse_args()

    capital = 100_000.0
    kezdo = pd.Timestamp(args.kezdet, tz="UTC")
    napok = (pd.Timestamp.now(tz="UTC") - kezdo).days + 5
    print("\n=== Órás adat lekérése (egyszer) ===")
    dfs = _adat(kezdo, napok)
    if not dfs:
        print("Nincs adat."); return

    # az adat tényleges vége (az utolsó gyertya) — ehhez igazítjuk az ablakhatárokat
    veg_ts = max(df["timestamp"].max() for df in dfs.values())
    hatarok = pd.date_range(kezdo, veg_ts, periods=args.ablakok + 1)
    ablakok = [(hatarok[i], hatarok[i + 1]) for i in range(args.ablakok)]

    kozos = dict(kripto_trend_szuro=True, profit_vedelem=False)
    beallitasok = [
        ("6/6 ALAP",         dict(min_score=6, scorer=score_entry)),
        ("Kapu + 2/3 irány", dict(min_score=2, scorer=score_entry_iranyos)),
        ("Auto rezsim",      dict(min_score=2, scorer=partial(score_entry_auto,
                                  rezsim_adx_kuszob=25.0, strict_min_score=6))),
    ]
    ALAP = "6/6 ALAP"

    print(f"\n=== Walk-forward: {args.ablakok} szekvenciális ablak ===")
    # minden beállításra EGYSZER futtatunk ablakonként (belepes_kezdes/veg korlátozza a belépést)
    eredmeny = {nev: [] for nev, _ in beallitasok}
    for ai, (kezd, veg) in enumerate(ablakok, 1):
        print(f"\n  Ablak {ai}: {kezd.date()} → {veg.date()}")
        for nev, kw in beallitasok:
            r = portfolio_backtest(dfs, **kozos, **kw, belepes_kezdes=kezd, belepes_veg=veg)
            m = _ablak_metrika(r, kezd, veg, capital) if r else dict(trade=0, pnl=0.0, hozam_pct=0.0, talalati_pct=0.0, profit_factor=0.0)
            eredmeny[nev].append(m)
            print(f"    {nev:18s} hozam {m['hozam_pct']:+6.2f}%  trade {m['trade']:3d}  "
                  f"találat {m['talalati_pct']:4.1f}%  PF {m['profit_factor']:.2f}")

    # kihívók = az ALAP-on kívüli beállítások
    kihivok = [nev for nev, _ in beallitasok if nev != ALAP]

    # --- ÖSSZEVETÉS ablakonként (minden kihívó az ALAP-hoz mérve) ---
    sorok = []
    veri = {k: 0 for k in kihivok}
    for ai in range(args.ablakok):
        a = eredmeny[ALAP][ai]
        sor = {"ablak": ai + 1, "6/6_hozam_%": round(a["hozam_pct"], 2), "6/6_trade": a["trade"]}
        for k in kihivok:
            b = eredmeny[k][ai]
            jobb = b["hozam_pct"] > a["hozam_pct"]
            veri[k] += int(jobb)
            sor[f"{k}_hozam_%"] = round(b["hozam_pct"], 2)
            sor[f"{k}_trade"] = b["trade"]
            sor[f"{k}_veri"] = "IGEN" if jobb else "nem"
        sorok.append(sor)
    tabla = pd.DataFrame(sorok)
    tabla.to_csv("backtest_konfluencia_wf_eredmeny.csv", index=False, encoding="utf-8-sig")

    print("\n" + "=" * 100)
    print("  WALK-FORWARD — kihívók vs 6/6, ablakonként (csak az ablakban NYÍLT trade-ek)")
    print("=" * 100)
    print(tabla.to_string(index=False))
    print("=" * 100)

    # összesített (minden ablak trade-jeit egyben)
    def ossz(nev):
        ms = eredmeny[nev]
        return sum(m["hozam_pct"] for m in ms), sum(m["trade"] for m in ms)
    a_h, a_t = ossz(ALAP)
    print(f"\n  Összesített (ablakok összege): 6/6 ALAP {a_h:+.2f}% / {a_t} trade")
    for k in kihivok:
        k_h, k_t = ossz(k)
        print(f"    {k:20s} {k_h:+.2f}% / {k_t:3d} trade   |   {veri[k]}/{args.ablakok} ablakban veri a 6/6-ot", end="")
        if veri[k] >= args.ablakok - (args.ablakok // 4) and k_h > a_h:
            print("  -> KONZISZTENS előny")
        elif k_h > a_h:
            print("  -> VEGYES (össz-előny, de nem minden ablakban) — óvatosan")
        else:
            print("  -> NEM tart ki (a 6/6 marad)")
    print("\n  Megjegyzés: az 'Auto rezsim' cél az, hogy a 2/3 előnyét MEGTARTSA trendben, de az")
    print("  oldalazó ablakokban NE bukjon többet a 6/6-nál — a fenti 'veri' oszlop mutatja, sikerült-e.")
    print("\n  ✔ mentve: backtest_konfluencia_wf_eredmeny.csv")
    print("  Emlékeztető: kevés ablak + kis mintaszám -> a PF zajos. Ez irány, nem bizonyíték.")
    print("  A múlt nem előrejelzés; ez elemzés, nem tanács.\n")


if __name__ == "__main__":
    main()
