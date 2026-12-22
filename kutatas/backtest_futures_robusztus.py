# backtest_futures_robusztus.py
# PHASE 1b — BÁRMELY intraday stratégia KEMÉNY tesztje, mielőtt bárhol pénzt kockáztatnánk.
#
# A backtest_futures.py egy gyors screener (nyers él). Ez a szkript a kiválasztott
# stratégiát próbálja MEGTÖRNI három módon — ez dönti el, valódi-e az él:
#
#   [1] WALK-FORWARD  — in-sample (első 60%) vs out-of-sample (utolsó 40%):
#                       tartja-e az él a "nem látott" szakaszon? (túlillesztés-teszt)
#   [2] KOCKÁZAT-SWEEP — milyen risk%-nál megy át a prop-preseteken (főleg a 6% DD-n)?
#   [3] (VWAP-reverzióhoz) TREND-SZŰRŐ — er-max opcióval, ha megadod.
#
# HASZNÁLAT:
#   python kutatas/backtest_futures_robusztus.py --strategia momentum
#   python kutatas/backtest_futures_robusztus.py --strategia orb
#   python kutatas/backtest_futures_robusztus.py --strategia vwap --er-max 0.5
#
# DÖNTÉS: ha az OOS átlag-R > 0 (az él nem tűnik el) ÉS van olyan risk, ahol a szigorú
# 6% DD-s preset ✅ — akkor érdemes a Phase 2. Különben nem. A múlt nem előrejelzés.

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
import argparse
import time
from functools import partial

import pandas as pd

from strategy import NY_TZ
import strategiak_intraday as si
from backtest_futures import futtat, _metrikak, _rth
from backtest_prop_eval import napi_bontas, prop_ertekeles

PROXIK = ["SPY", "QQQ"]

# Rövid CLI-alias -> a STRATEGIAK teljes kulcsa
ALIASOK = {
    "orb": "ORB (opening range)",
    "momentum": "Momentum (Donchian+VWAP)",
    "vwap": "VWAP-reverzió",
    "trendorb": "Trend-ORB (Zarattini)",
    "pullback": "Trend-pullback (VWAP)",
}


def _szakasz(df, lo, hi):
    """Időrendi szelet: a teljes időtartam [lo, hi) hányada (walk-forward).
    A záró szeletnél (hi>=1.0) a felső határ is beleértendő, hogy az utolsó bar
    ne essen ki — így IS+OOS pontosan lefedi a teljes adatot."""
    if not len(df):
        return df
    t = pd.to_datetime(df["timestamp"], utc=True)
    t0 = t.min(); span = t.max() - t0
    also = t >= t0 + span * lo
    felso = (t <= t0 + span * hi) if hi >= 1.0 else (t < t0 + span * hi)
    return df[also & felso].reset_index(drop=True)


def _kereskedett_napok(eqdf):
    if not len(eqdf):
        return 0
    return pd.to_datetime(eqdf["timestamp"], utc=True).dt.tz_convert(NY_TZ).dt.date.nunique()


def main():
    ap = argparse.ArgumentParser(description="Intraday stratégia robusztusság-teszt (Phase 1b).")
    ap.add_argument("--strategia", default="momentum", choices=list(ALIASOK),
                    help="melyik stratégiát törjük meg (alap: momentum)")
    ap.add_argument("--kezdet", default="2026-01-01")
    ap.add_argument("--timeframe", default="5min", choices=["5min", "15min"])
    ap.add_argument("--toke", type=float, default=50_000.0)
    ap.add_argument("--er-max", type=float, default=None, dest="er_max",
                    help="csak VWAP-reverzióhoz: trend-szűrő efficiency-ratio küszöb")
    ap.add_argument("--koltseg-r", type=float, default=0.05, dest="koltseg_r")
    args = ap.parse_args()

    kulcs = ALIASOK[args.strategia]
    fv = si.STRATEGIAK[kulcs]
    if args.strategia == "vwap" and args.er_max is not None:
        fv = partial(si.vwap_reverzio, er_max=args.er_max)
        kulcs += f" (trend-szűrő ER>{args.er_max})"

    from backtest import fetch_data
    kezdo = pd.Timestamp(args.kezdet, tz="UTC")
    napok = (pd.Timestamp.now(tz="UTC") - kezdo).days + 5

    print(f"\nROBUSZTUSSÁG — «{kulcs}» — {args.kezdet}-tól, {args.timeframe} bar, ${args.toke:,.0f}")
    adat = {}
    for s in PROXIK:
        print(f"  {s:5s} adat ...", end=" ", flush=True)
        try:
            df = fetch_data(s, napok, args.timeframe)
            if df is None or df.empty:
                print("⚠ nincs adat"); continue
            df = df.copy(); df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
            adat[s] = _rth(df[df["timestamp"] >= kezdo])
            print(f"{len(adat[s])} RTH bar")
        except Exception as e:
            print(f"⚠ {str(e)[:45]}")
        time.sleep(0.3)
    if not adat:
        print("\nNincs adat."); return

    # [1] WALK-FORWARD
    print("\n" + "=" * 80)
    print("  [1] WALK-FORWARD (risk 0.5%/trade) — tartja-e az él az OOS-szakaszon?")
    print(f"  {'proxy':5s} {'szakasz':9s} {'trade':>6s} {'talál%':>7s} {'átlagR':>7s} "
          f"{'PF':>5s} {'hozam%':>7s} {'maxDD%':>7s}")
    print("-" * 80)
    wf = []
    for proxy, df in adat.items():
        for szak_nev, d in [("teljes", df), ("IS 60%", _szakasz(df, 0.0, 0.6)),
                            ("OOS 40%", _szakasz(df, 0.6, 1.0))]:
            eq, Rs = futtat(d, fv, args.toke, 0.5, args.koltseg_r)
            m = _metrikak(Rs, eq, args.toke)
            if not m:
                print(f"  {proxy:5s} {szak_nev:9s}   nincs trade"); continue
            print(f"  {proxy:5s} {szak_nev:9s} {m['n']:6d} {m['winrate']:6.1f}% {m['avgR']:+6.2f} "
                  f"{m['pf']:5.2f} {m['total']:+6.1f}% {m['maxdd']:6.1f}%")
            wf.append({"proxy": proxy, "szakasz": szak_nev, **m})
        print("-" * 80)

    # [2] KOCKÁZAT-SWEEP a prop-preseteken
    print("=" * 80)
    print("  [2] KOCKÁZAT-SWEEP a prop-preseteken (teljes periódus)")
    print(f"  {'proxy':5s} {'risk%':>6s} {'hozam%':>7s} {'maxDD%':>7s}  "
          f"{'SoloClash':16s} {'Szigorú(6%DD)':14s}")
    print("-" * 80)
    ikon = {"ÁTMEGY": "✅", "BUKIK": "❌", "NEM TELJESÍTI": "⏳"}
    sweep = []
    for proxy, df in adat.items():
        for risk in [0.3, 0.5, 0.75, 1.0]:
            eq, Rs = futtat(df, fv, args.toke, risk, args.koltseg_r)
            m = _metrikak(Rs, eq, args.toke)
            if not m:
                continue
            napi = napi_bontas(eq, args.toke); kn = _kereskedett_napok(eq)
            solo = prop_ertekeles(napi, args.toke, 8, 6, 4, 50, 2, kn)
            szig = prop_ertekeles(napi, args.toke, 10, 6, 4, 40, 3, kn)
            print(f"  {proxy:5s} {risk:5.2f}% {m['total']:+6.1f}% {m['maxdd']:6.1f}%  "
                  f"{ikon.get(solo['eredmeny'],'?')} {solo['eredmeny']:14s} "
                  f"{ikon.get(szig['eredmeny'],'?')} {szig['eredmeny']:12s}")
            sweep.append({"proxy": proxy, "risk_pct": risk, "hozam_pct": round(m["total"], 2),
                          "maxdd_pct": round(m["maxdd"], 2), "soloclash": solo["eredmeny"],
                          "szigoru": szig["eredmeny"]})
    print("=" * 80)

    pd.DataFrame(wf).to_csv("backtest_futures_robusztus_wf.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(sweep).to_csv("backtest_futures_robusztus_sweep.csv", index=False, encoding="utf-8-sig")
    print("\n  ✔ mentve: backtest_futures_robusztus_wf.csv, backtest_futures_robusztus_sweep.csv")
    print("  DÖNTÉS: (1) OOS 40% átlag-R > 0 MINDKÉT proxin, ÉS (2) van risk, ahol a")
    print("  szigorú 6% DD ✅ valódi (pozitív) hozammal. Ha nem, az él nem elég. A múlt nem jóslat.\n")


if __name__ == "__main__":
    main()
