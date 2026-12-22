# backtest_parok.py
# PAIRS / STAT-ARB backtest — market-neutral, ezért STRUKTURÁLISAN alacsony drawdown.
#
# A pár spreadje (logA − béta·logB) átlaghoz húz. z>be -> short spread, z<-be -> long
# spread, kilépés |z|<ki (reverzió) vagy |z|>stop (divergencia). Dollár-semleges.
#
# UGYANAZ A SZIGORÚ MÉRCE, mint eddig:
#   - WALK-FORWARD: teljes / IS 60% / OOS 40% — tartja-e az él a nem látott szakaszon?
#   - VALÓS KÖLTSÉG: 4 láb körüljárási költsége (nyitás+zárás, két-két láb).
#   - PÁRONKÉNTI bontás: nem egy-két pár hordja-e az egészet (törékenység-teszt)?
#   - PROP-EVAL: az alacsony DD elég-e egy prop-limithez (a fő kérdés)?
#
# DAILY adat kell, több ÉV (a gördülő béta + walk-forward miatt). Ezért a --kezdet
# alapból 2023 — így ~2,5 év napi gyertya. A múlt nem előrejelzés; ez kutatás.
#
# HASZNÁLAT:
#   python kutatas/backtest_parok.py
#   python kutatas/backtest_parok.py --kezdet 2022-01-01 --be 2.0 --ki 0.5

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
import argparse
import time

import numpy as np
import pandas as pd

from parok import PAROK, hedge_ratio, spread_z, felezesi_ido, korrelacio
from backtest_prop_eval import napi_bontas, prop_ertekeles


def par_backtest(a, b, beta_ablak=60, z_ablak=20, be=2.0, ki=0.5, stop=3.5, koltseg_bps=5.0):
    """Egy pár z-reverzió backtestje. a,b: napi záróárak (azonos hosszú np.array).
    Visszaad: napi frakcionális P/L (dollár-semleges notionalra) + trade-lista."""
    la = np.log(np.asarray(a, float)); lb = np.log(np.asarray(b, float))
    n = len(la)
    pnl = np.zeros(n)
    poz = 0; belepes_i = None; acc = 0.0
    trades = []
    koltseg = koltseg_bps / 1e4 * 2                 # két láb per nyitás/zárás
    for t in range(beta_ablak + z_ablak, n):
        beta = hedge_ratio(la[t - beta_ablak:t], lb[t - beta_ablak:t])
        spread = la[:t + 1] - beta * lb[:t + 1]
        z = spread_z(spread, z_ablak)
        if poz != 0:
            step = poz * (spread[t] - spread[t - 1])
            pnl[t] += step; acc += step
            if abs(z) < ki or abs(z) > stop:
                pnl[t] -= koltseg; acc -= koltseg
                trades.append({"be_i": belepes_i, "ki_i": t, "poz": poz,
                               "ok": "reverzió" if abs(z) < ki else "stop", "pnl": acc})
                poz = 0; belepes_i = None; acc = 0.0
        if poz == 0:
            if z > be:
                poz = -1; belepes_i = t; pnl[t] -= koltseg; acc = -koltseg
            elif z < -be:
                poz = +1; belepes_i = t; pnl[t] -= koltseg; acc = -koltseg
    return pnl, trades


def _metrikak(equity, toke, trade_pnls):
    ret = equity.pct_change().dropna()
    sharpe = (ret.mean() / ret.std() * np.sqrt(252)) if len(ret) and ret.std() > 0 else 0.0
    total = equity.iloc[-1] / toke - 1.0 if len(equity) else 0.0
    dd = (equity / equity.cummax() - 1.0).min() if len(equity) else 0.0
    n = len(trade_pnls)
    wr = (np.array(trade_pnls) > 0).mean() * 100 if n else 0.0
    return {"sharpe": sharpe, "total": total * 100, "maxdd": dd * 100,
            "trade": n, "winrate": wr}


def _portfolio(px, parok, toke, **kw):
    """Végigfuttatja a párokat a px (dátum×szimbólum záróár) kereten. Visszaad:
    equity (Series), portfólió-metrikák, páronkénti sorok."""
    par_seriesek = []; par_sorok = []; ossz_trade_pnl = []
    for A, B in parok:
        if A not in px.columns or B not in px.columns:
            continue
        sub = px[[A, B]].dropna()
        if len(sub) < kw.get("beta_ablak", 60) + kw.get("z_ablak", 20) + 20:
            continue
        pnl, trades = par_backtest(sub[A].values, sub[B].values, **kw)
        s = pd.Series(pnl, index=sub.index)
        par_seriesek.append(s)
        tp = [t["pnl"] for t in trades]
        ossz_trade_pnl += tp
        hl = felezesi_ido((np.log(sub[A].values) - np.log(sub[B].values)))
        par_sorok.append({"par": f"{A}/{B}", "korr": round(korrelacio(sub[A].values, sub[B].values), 2),
                          "felido_nap": round(hl, 1) if hl else None, "trade": len(trades),
                          "pnl_frac_%": round(sum(tp) * 100, 2),
                          "talalat_%": round((np.array(tp) > 0).mean() * 100, 0) if tp else 0})
    if not par_seriesek:
        return None, None, par_sorok
    port_ret = pd.concat(par_seriesek, axis=1).mean(axis=1).sort_index()   # egyenlő súly
    equity = toke * (1 + port_ret).cumprod()
    return equity, _metrikak(equity, toke, ossz_trade_pnl), par_sorok


def main():
    ap = argparse.ArgumentParser(description="Pairs / stat-arb backtest (market-neutral).")
    ap.add_argument("--kezdet", default="2023-01-01")
    ap.add_argument("--toke", type=float, default=50_000.0)
    ap.add_argument("--be", type=float, default=2.0, help="belépő z-küszöb")
    ap.add_argument("--ki", type=float, default=0.5, help="kilépő z-küszöb (reverzió)")
    ap.add_argument("--stop", type=float, default=3.5, help="stop z-küszöb (divergencia)")
    ap.add_argument("--koltseg-bps", type=float, default=5.0, dest="koltseg_bps")
    args = ap.parse_args()

    from backtest import fetch_data
    kezdo = pd.Timestamp(args.kezdet, tz="UTC")
    napok = (pd.Timestamp.now(tz="UTC") - kezdo).days + 5
    szimbolumok = sorted({s for par in PAROK for s in par})

    print(f"\nPAIRS / STAT-ARB — {args.kezdet}-tól, napi gyertya, ${args.toke:,.0f}, "
          f"z be/ki/stop = {args.be}/{args.ki}/{args.stop}")
    print(f"{len(szimbolumok)} szimbólum, {len(PAROK)} pár. Adatlekérés...")
    zarok = {}
    for s in szimbolumok:
        try:
            df = fetch_data(s, napok, "day")
            if df is None or df.empty:
                print(f"  {s:5s} ⚠ nincs adat"); continue
            d = pd.to_datetime(df["timestamp"], utc=True).dt.date
            ser = pd.Series(df["close"].values, index=d)
            zarok[s] = ser[~ser.index.duplicated(keep="last")]
        except Exception as e:
            print(f"  {s:5s} ⚠ {str(e)[:35]}")
        time.sleep(0.2)
    if len(zarok) < 2:
        print("Nincs elég adat."); return
    px = pd.DataFrame(zarok).sort_index()
    px = px[px.index >= kezdo.date()]

    kw = dict(be=args.be, ki=args.ki, stop=args.stop, koltseg_bps=args.koltseg_bps)

    # WALK-FORWARD: teljes / IS 60% / OOS 40%
    idx = px.index
    vago = idx[int(len(idx) * 0.6)]
    szeletek = [("teljes", px), ("IS 60%", px[px.index <= vago]), ("OOS 40%", px[px.index > vago])]

    print("\n" + "=" * 74)
    print("  WALK-FORWARD (portfólió, egyenlő súly a párokon)")
    print(f"  {'szakasz':9s} {'Sharpe':>7s} {'hozam%':>8s} {'maxDD%':>7s} {'trade':>6s} {'talál%':>7s}")
    print("-" * 74)
    equity_teljes = None; par_sorok_teljes = None
    for nev, keret in szeletek:
        equity, m, par_sorok = _portfolio(keret, PAROK, args.toke, **kw)
        if m is None:
            print(f"  {nev:9s}   nincs elég adat"); continue
        print(f"  {nev:9s} {m['sharpe']:7.2f} {m['total']:+7.2f}% {m['maxdd']:6.1f}% "
              f"{m['trade']:6d} {m['winrate']:6.0f}%")
        if nev == "teljes":
            equity_teljes = equity; par_sorok_teljes = par_sorok
    print("=" * 74)

    # PÁRONKÉNTI bontás (teljes)
    if par_sorok_teljes:
        print("\n  PÁRONKÉNT (teljes időszak) — nem 1-2 pár hordja-e az egészet?")
        pt = pd.DataFrame(par_sorok_teljes).sort_values("pnl_frac_%", ascending=False)
        print(pt.to_string(index=False))
        pt.to_csv("backtest_parok_paronkent.csv", index=False, encoding="utf-8-sig")

    # PROP-EVAL az alacsony DD-jű portfólión
    if equity_teljes is not None and len(equity_teljes):
        eqdf = pd.DataFrame({"timestamp": [pd.Timestamp(d).tz_localize("UTC") + pd.Timedelta(hours=20)
                                           for d in equity_teljes.index],
                             "equity": equity_teljes.values})
        napi = napi_bontas(eqdf, args.toke)
        kn = len(napi)
        print("\n  PROP-EVAL (a market-neutral portfólión):")
        for nev, cel, dd, nv, konz, minn in [("SoloClash-szerű", 8, 6, 4, 50, 2),
                                             ("Szigorú 1-fázis", 10, 6, 4, 40, 3),
                                             ("Laza (cél 5%)", 5, 6, 3, 0, 3)]:
            v = prop_ertekeles(napi, args.toke, cel, dd, nv, konz, minn, kn)
            ik = {"ÁTMEGY": "✅", "BUKIK": "❌", "NEM TELJESÍTI": "⏳"}.get(v["eredmeny"], "?")
            print(f"    {nev:16s} {ik} {v['eredmeny']:14s} ({v['ok']})")
        eqdf.to_csv("backtest_parok_equity.csv", index=False, encoding="utf-8-sig")

    print("\n  ✔ mentve: backtest_parok_equity.csv, backtest_parok_paronkent.csv")
    print("  DÖNTÉS: (1) OOS Sharpe pozitív és a hozam nem tűnik el, (2) NEM 1-2 pár hordja")
    print("  az egészet, (3) a maxDD tényleg alacsony. Ha igen, van egy védhető, alacsony-DD")
    print("  jelöltünk — talán nem prop-gyors, de valódi. A múlt nem előrejelzés.\n")


if __name__ == "__main__":
    main()
