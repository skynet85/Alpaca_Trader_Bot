# backtest_futures.py
# NAPON BELÜLI index-futures stratégia-KUTATÁS — van-e egyáltalán él, és átmenne-e prop-evalon?
#
# Az ES/NQ ~0,99 korrelációval követi az S&P 500-at (SPY) / Nasdaq-100-at (QQQ),
# ezért a stratégia ÉLÉT a proxyn mérjük — amit Alpacáról le tudsz kérni. Új
# futures-adat/bróker CSAK a live fázishoz kell (ha lesz mit élesíteni).
#
# MÓDSZER (R-alapú, kontraktus-agnosztikus — így tisztán az ÉL látszik):
#   - minden trade-et a stop-távolság = 1R egységben mérünk,
#   - a $ P/L = (R − költség) × (a mindenkori equity risk%-a),
#   - napon belül lapos (EOD-zárás), egyszerre egy pozíció.
# Az így kapott $ equity-görbét a prop-eval szabályokon (backtest_prop_eval) értékeljük.
#
# HASZNÁLAT:
#   python kutatas/backtest_futures.py
#   python kutatas/backtest_futures.py --toke 50000 --risk 0.5 --kezdet 2026-01-01
#
# FIGYELEM: ez KUTATÁS, nem előrejelzés és nem tanács. Az intraday nyitott-pozíciós
# kilengést trade-szinten közelítjük (finomabb bar-ral pontosítható). A múlt nem jóslat.

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
import argparse
import time

import numpy as np
import pandas as pd

from strategy import NY_TZ
from strategiak_intraday import STRATEGIAK
from backtest_prop_eval import napi_bontas, prop_ertekeles, PRESETEK

PROXIK = ["SPY", "QQQ"]


def _rth(df):
    """Csak a fő szakasz (RTH, 09:30–16:00 ET) — a nyitás/zárás előtti zajt kihagyjuk."""
    t = pd.to_datetime(df["timestamp"], utc=True).dt.tz_convert(NY_TZ)
    perc = t.dt.hour * 60 + t.dt.minute
    return df[(perc >= 570) & (perc < 960)].reset_index(drop=True)


def _napokra(df):
    t = pd.to_datetime(df["timestamp"], utc=True).dt.tz_convert(NY_TZ)
    for nap, idx in df.groupby(t.dt.date).groups.items():
        yield nap, df.loc[idx].reset_index(drop=True)


def _szimulal_nap(d, jelek):
    """Egy nap: bar-ról bar-ra kilépés (stop/cél), EOD-zárás, egyszerre egy pozíció.
    Visszaad: trade-ek listája R-multiplikátorral."""
    trades = []
    i_szabad = 0
    for jel in jelek:
        if jel["i"] < i_szabad:
            continue
        be, stop, cel, irany = jel["belep"], jel["stop"], jel["cel"], jel["irany"]
        R0 = abs(be - stop)
        if R0 <= 0:
            continue
        exit_ar = exit_i = None
        for j in range(jel["i"] + 1, len(d)):
            hi = float(d["high"].iloc[j]); lo = float(d["low"].iloc[j])
            if irany == "long":
                if lo <= stop: exit_ar, exit_i = stop, j; break
                if cel is not None and hi >= cel: exit_ar, exit_i = cel, j; break
            else:
                if hi >= stop: exit_ar, exit_i = stop, j; break
                if cel is not None and lo <= cel: exit_ar, exit_i = cel, j; break
        if exit_ar is None:                       # EOD-zárás az utolsó bar close-on
            exit_ar, exit_i = float(d["close"].iloc[-1]), len(d) - 1
        R = ((exit_ar - be) if irany == "long" else (be - exit_ar)) / R0
        trades.append({"exit_time": d["timestamp"].iloc[exit_i], "R": R})
        i_szabad = exit_i + 1
    return trades


def futtat(df, strat_fv, account, risk_pct, koltseg_R):
    """Végigfuttatja a stratégiát a teljes (RTH) adaton, R-alapú $ equity-görbét ad."""
    osszes = []
    for _nap, d in _napokra(df):
        if len(d) >= 6:
            osszes += _szimulal_nap(d, strat_fv(d))
    osszes.sort(key=lambda t: t["exit_time"])
    eq = account
    sor = []
    Rs = []
    for t in osszes:
        kock = eq * risk_pct / 100.0
        eq += (t["R"] - koltseg_R) * kock         # költség: a kockázat töredéke (jutalék+csúszás)
        sor.append({"timestamp": t["exit_time"], "equity": eq})
        Rs.append(t["R"])
    return pd.DataFrame(sor), np.array(Rs)


def _metrikak(Rs, eqdf, account):
    if len(Rs) == 0:
        return None
    wins = Rs[Rs > 0]; losses = Rs[Rs <= 0]
    pf = wins.sum() / -losses.sum() if losses.sum() < 0 else float("inf")
    total = (eqdf["equity"].iloc[-1] / account - 1) * 100 if len(eqdf) else 0.0
    dd = (eqdf["equity"] / eqdf["equity"].cummax() - 1).min() * 100 if len(eqdf) else 0.0
    return dict(n=len(Rs), winrate=(Rs > 0).mean() * 100, avgR=float(Rs.mean()),
                pf=(pf if pf != float("inf") else 999.0), total=total, maxdd=dd)


def main():
    ap = argparse.ArgumentParser(description="Intraday index-futures stratégia-kutatás proxyn.")
    ap.add_argument("--kezdet", default="2026-01-01")
    ap.add_argument("--toke", type=float, default=50_000.0)
    ap.add_argument("--risk", type=float, default=0.5, help="kockázat trade-enként, %% (alap 0.5)")
    ap.add_argument("--koltseg-r", type=float, default=0.05, dest="koltseg_r",
                    help="körüljárási költség a kockázat arányában (alap 0.05 = 5%%)")
    ap.add_argument("--timeframe", default="5min", choices=["5min", "15min"],
                    help="bar-felbontás (alap 5min — ez a valósabb mérce)")
    ap.add_argument("--proxik", nargs="+", default=PROXIK)
    args = ap.parse_args()

    from backtest import fetch_data
    kezdo = pd.Timestamp(args.kezdet, tz="UTC")
    napok = (pd.Timestamp.now(tz="UTC") - kezdo).days + 5

    print(f"\nINTRADAY FUTURES-KUTATÁS — {args.kezdet}-tól, ${args.toke:,.0f} számla, "
          f"risk {args.risk}%/trade, {args.timeframe} bar")
    adat = {}
    for s in args.proxik:
        print(f"  {s:5s} adat ...", end=" ", flush=True)
        try:
            df = fetch_data(s, napok, args.timeframe)
            if df is None or df.empty:
                print("⚠ nincs adat"); continue
            df = df.copy(); df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
            df = _rth(df[df["timestamp"] >= kezdo])
            adat[s] = df
            print(f"{len(df)} RTH bar")
        except Exception as e:
            print(f"⚠ {str(e)[:40]}")
        time.sleep(0.3)
    if not adat:
        print("\nNincs adat."); return

    print("\n" + "=" * 82)
    print(f"  {'proxy / stratégia':30s} {'trade':>6s} {'talál%':>7s} {'átlagR':>7s} "
          f"{'PF':>5s} {'hozam%':>7s} {'maxDD%':>7s}")
    print("-" * 82)
    osszes_sor = []
    prop_sorok = []
    for proxy, df in adat.items():
        for nev, fv in STRATEGIAK.items():
            eqdf, Rs = futtat(df, fv, args.toke, args.risk, args.koltseg_r)
            m = _metrikak(Rs, eqdf, args.toke)
            if not m:
                print(f"  {proxy+' · '+nev:30s}   nincs trade"); continue
            print(f"  {proxy+' · '+nev:30s} {m['n']:6d} {m['winrate']:6.1f}% {m['avgR']:+6.2f} "
                  f"{m['pf']:5.2f} {m['total']:+6.1f}% {m['maxdd']:6.1f}%")
            osszes_sor.append({"proxy": proxy, "strategia": nev, **m})
            # PROP-EVAL: az adott stratégia $ görbéje a preseteken
            napi = napi_bontas(eqdf, args.toke)
            be = pd.to_datetime([t for t in eqdf["timestamp"]], utc=True)
            ker_napok = pd.Series(be).dt.tz_convert(NY_TZ).dt.date.nunique() if len(eqdf) else 0
            for pnev, cel, dd, napi_v, konz, minn in PRESETEK:
                v = prop_ertekeles(napi, args.toke, cel, dd, napi_v, konz, minn, ker_napok)
                prop_sorok.append({"proxy": proxy, "strategia": nev, "preset": pnev,
                                   "eredmeny": v["eredmeny"], "napok": v["napok"], "ok": v["ok"]})
    print("=" * 82)

    # PROP-EVAL összegzés: stratégiánként hány preset menne át
    print("\n  PROP-EVAL: melyik (proxy·stratégia) mit teljesít a 4 preseten")
    print("-" * 82)
    pr = pd.DataFrame(prop_sorok)
    if len(pr):
        for (proxy, strat), g in pr.groupby(["proxy", "strategia"]):
            jelek = "  ".join(f"{r.preset.split()[0]}:{ {'ÁTMEGY':'✅','BUKIK':'❌','NEM TELJESÍTI':'⏳'}.get(r.eredmeny,'?') }"
                               for r in g.itertuples())
            print(f"  {proxy+' · '+strat:30s} {jelek}")
    print("=" * 82)

    pd.DataFrame(osszes_sor).to_csv("backtest_futures_metrikak.csv", index=False, encoding="utf-8-sig")
    if len(pr):
        pr.to_csv("backtest_futures_prop.csv", index=False, encoding="utf-8-sig")
    print("\n  ✔ mentve: backtest_futures_metrikak.csv, backtest_futures_prop.csv")
    print("  Olvasat: átlagR>0 és PF>1.3 = van nyers él. Ha egy sor sem ÁTMEGY egy preseten")
    print("  sem, az intraday index-él (ezen a felbontáson) nem elég egy prophoz — akkor")
    print("  finomabb bar, más piac vagy más stratégia a következő lépés. A múlt nem jóslat.\n")


if __name__ == "__main__":
    main()
