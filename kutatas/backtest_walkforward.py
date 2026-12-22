# backtest_walkforward.py
# WALK-FORWARD VALIDÁCIÓ: valóban él-e a min_score=6, vagy csak a teljes
# időszakra illesztett szerencse?
#
# Két teszt (portfólió, a bevezetett konfiggal: kriptó trend-szűrő BE):
#
#  A) ROBUSZTUSSÁG-MÁTRIX — az időszakot N egyenlő ablakra osztjuk, és MINDEN
#     ablakon MINDEN min_score-t (1..6) lefuttatunk. Ha a min_score=6 ablakról
#     ablakra a legjobbak közt van, az él valódi; ha csak a teljes időszakon
#     nyert, az túlillesztés.
#
#  B) ANCHORED WALK-FORWARD — az adat első felén megkeressük az OPTIMÁLIS
#     min_score-t (in-sample = "amit láttunk"), majd azt a NEM LÁTOTT második
#     félen alkalmazzuk (out-of-sample). Az OOS-eredmény az őszinte "működött-e
#     volna a jövőn" szám. Összevetjük a fix min_score=6 OOS-teljesítményével.
#
# HASZNÁLAT:  python kutatas/backtest_walkforward.py
# A múlt nem előrejelzés. Ez robusztusság-ellenőrzés, nem éles döntés.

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


def _hozam(dfs, min_score, kezdes=None, veg=None):
    r = portfolio_backtest(dfs, min_score=min_score, kripto_trend_szuro=True,
                           belepes_kezdes=kezdes, belepes_veg=veg)
    return r["metrics"] if r else None


def _hatarok(dfs):
    tsk = pd.concat([d["timestamp"] for d in dfs.values()])
    return tsk.min(), tsk.max()


def main():
    kezdo = pd.Timestamp("2026-01-01", tz="UTC")
    napok = (pd.Timestamp.now(tz="UTC") - kezdo).days + 5
    print("\n=== Órás adat lekérése (egyszer) ===")
    dfs = _adat(kezdo, napok)
    if not dfs:
        print("Nincs adat."); return

    t0, t1 = _hatarok(dfs)
    print(f"\nIdőszak: {t0.date()} → {t1.date()}")

    # ---------- A) ROBUSZTUSSÁG-MÁTRIX ----------
    N = 3
    hatarok = [t0 + (t1 - t0) * i / N for i in range(N + 1)]
    print(f"\n=== A) ROBUSZTUSSÁG-MÁTRIX — {N} ablak × min_score 1..6 (hozam %) ===")
    fejlec = "  ablak (időszak)          " + "".join(f"  ms={m}" for m in range(1, 7))
    print(fejlec)
    matrix = []
    for i in range(N):
        k, v = hatarok[i], hatarok[i + 1]
        sor = {"ablak": f"{k.date()}–{v.date()}"}
        cellak = []
        for m in range(1, 7):
            mt = _hozam(dfs, m, kezdes=k, veg=v)
            h = mt["teljes_hozam_pct"] if mt else 0.0
            sor[f"ms{m}"] = round(h, 2); cellak.append(f"{h:+6.1f}")
        matrix.append(sor)
        print(f"  {sor['ablak']:24s}" + "".join(f"  {c}" for c in cellak))

    # melyik min_score nyert hány ablakban?
    gyoztesek = {}
    for sor in matrix:
        best = max(range(1, 7), key=lambda m: sor[f"ms{m}"])
        gyoztesek[best] = gyoztesek.get(best, 0) + 1
    print(f"\n  Ablakonkénti győztes min_score: {gyoztesek}")

    # ---------- B) ANCHORED WALK-FORWARD ----------
    mid = t0 + (t1 - t0) * 0.55
    print(f"\n=== B) ANCHORED WALK-FORWARD (vágás: {mid.date()}) ===")
    print("  In-sample (első 55%) — az optimális min_score keresése:")
    is_eredm = {}
    for m in range(1, 7):
        mt = _hozam(dfs, m, kezdes=t0, veg=mid)
        is_eredm[m] = mt["teljes_hozam_pct"] if mt else 0.0
        print(f"    min_score={m}: {is_eredm[m]:+.2f}%")
    opt = max(is_eredm, key=is_eredm.get)
    print(f"  -> IS-optimális: min_score={opt}")

    print("\n  Out-of-sample (utolsó 45%, NEM LÁTOTT):")
    oos_opt = _hozam(dfs, opt, kezdes=mid, veg=t1)
    oos_6 = _hozam(dfs, 6, kezdes=mid, veg=t1)
    print(f"    IS-optimális (min_score={opt}) OOS hozama : {oos_opt['teljes_hozam_pct']:+.2f}%  "
          f"(maxDD {oos_opt['max_drawdown_pct']:.1f}%, {oos_opt['trade_szam']} trade)")
    print(f"    Fix min_score=6            OOS hozama     : {oos_6['teljes_hozam_pct']:+.2f}%  "
          f"(maxDD {oos_6['max_drawdown_pct']:.1f}%, {oos_6['trade_szam']} trade)")

    # ---------- VERDIKT ----------
    print("\n" + "=" * 66)
    hatos_jo = gyoztesek.get(6, 0) >= 1 and oos_6["teljes_hozam_pct"] > 0
    if opt == 6 and oos_6["teljes_hozam_pct"] > 0:
        print("  VERDIKT: a min_score=6 az IS-en is optimális ÉS az OOS-en is pozitív")
        print("  -> az él robusztusnak tűnik ezen a mintán.")
    elif oos_6["teljes_hozam_pct"] > 0:
        print("  VERDIKT: a min_score=6 OOS-en pozitív, de nem minden ablakban a legjobb")
        print("  -> valószínűleg valódi él, de óvatos pozícióméret ajánlott.")
    else:
        print("  VERDIKT: a min_score=6 OOS-en NEM pozitív")
        print("  -> a teljes időszaki +4,4% részben túlillesztés lehet. NE élesíts hangolás nélkül.")
    print("  FIGYELEM: kevés trade, egyetlen 6,5 hónapos minta. A múlt nem előrejelzés.")
    print("=" * 66)

    pd.DataFrame(matrix).to_csv("backtest_walkforward_matrix.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame([{"teszt": "IS-optimum min_score", "érték": opt},
                  {"teszt": f"OOS hozam (ms={opt})", "érték": round(oos_opt["teljes_hozam_pct"], 2)},
                  {"teszt": "OOS hozam (ms=6)", "érték": round(oos_6["teljes_hozam_pct"], 2)}]
                 ).to_csv("backtest_walkforward_oos.csv", index=False, encoding="utf-8-sig")
    print("\n  ✔ mentve: backtest_walkforward_matrix.csv, backtest_walkforward_oos.csv\n")


if __name__ == "__main__":
    main()
