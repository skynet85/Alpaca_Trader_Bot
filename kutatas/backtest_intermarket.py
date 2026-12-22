# backtest_intermarket.py
# AZ INTERMARKET ÖTLET MÉRÉSE — van-e benne EGYÁLTALÁN érték a mi rendszerünkben?
#
# A KÉRDÉS: a belépés pillanatában fennálló INTERMARKET ÁLLAPOT (risk-on / risk-off)
# összefügg-e a trade KIMENETELÉVEL? Ha igen, van mit szűrni. Ha nem, akkor nálunk
# ez az információ nem hasznosul — és ezt jobb MOST megtudni, mint egy féléves
# élesítés után.
#
# MÓDSZER (két, egymást ellenőrző lépés):
#   1. DIAGNÓZIS: lefuttatjuk a jelenlegi stratégiát, minden trade belépési idejéhez
#      megkeressük a KORABBI (look-ahead nélküli) intermarket állapotot, majd
#      kvantilisekre bontva megnézzük az átlagos eredményt és találati arányt.
#      Ha nincs monoton összefüggés, az ötlet nálunk nem működik.
#   2. SZŰRŐ-TESZT: újrafuttatjuk a backtestet úgy, hogy a legrosszabbnak talált
#      rezsimben NEM lépünk be — és összevetjük az alapesettel.
#
# BUKTATÓ, AMIT KEZELÜNK: az 1. lépés ugyanazon az adaton keresi a "legrosszabb"
# sávot, amin a 2. lépés mér. Ez önmagában TÚLILLESZTÉS. Ezért a szkript az
# időszakot KETTÉVÁGJA: az első felén keresi a szabályt, a MÁSODIK felén ellenőrzi.
# Csak az számít, ami a második felén is működik.
#
# HASZNÁLAT:  python kutatas/backtest_intermarket.py
# A múlt nem előrejelzés; ez elemzés, nem tanács.

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
import time

import numpy as np
import pandas as pd

import intermarket as im
from strategy import add_indicators
from backtest_portfolio import portfolio_backtest, SYMBOLS


def _adat(symbols, kezdo, napok, cimke):
    from backtest import fetch_data
    dfs = {}
    print(f"\n=== {cimke} ===")
    for s in symbols:
        print(f"    {s:9s} ...", end=" ", flush=True)
        try:
            df = fetch_data(s, napok, "hour")
            if df is None or df.empty:
                print("⚠ nincs adat"); continue
            df = df.copy()
            df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
            df = df[df["timestamp"] >= kezdo]
            dfs[s] = df
            print(f"{len(df)} gyertya")
        except Exception as e:
            print(f"⚠ {str(e)[:35]}")
        time.sleep(0.25)
    return dfs


def _trade_r(tr, sl_atr=2.0):
    """A trade eredménye R-ben. Közelítés: a belépési kockázat a bekerülési
    összeg és a stop-táv szorzata — a trades tábla ezt közvetlenül nem tárolja,
    ezért a P/L-t a pozíció bekerülési értékére normáljuk, majd összevetjük.
    A RANGSOR szempontjából ez elegendő (a kvantilis-bontás relatív)."""
    ertek = (tr["entry"] * tr["qty"]).abs()
    return tr["pnl"] / ertek.replace(0, np.nan)


def _bontas(tr, oszlop, sávok=3):
    """Kvantilis-bontás: az adott intermarket jellemző szerint sávokra osztja a
    trade-eket, és sávonként mutatja az eredményt."""
    d = tr.dropna(subset=[oszlop]).copy()
    if len(d) < sávok * 4:
        return None
    try:
        d["sáv"] = pd.qcut(d[oszlop], sávok, labels=False, duplicates="drop")
    except ValueError:
        return None
    sorok = []
    for s, g in d.groupby("sáv"):
        sorok.append({
            "sáv": int(s),
            f"{oszlop}_tól": round(g[oszlop].min(), 3),
            f"{oszlop}_ig": round(g[oszlop].max(), 3),
            "trade": len(g),
            "átlag_R": round(g["R"].mean(), 4),
            "találat_%": round((g["pnl"] > 0).mean() * 100, 1),
            "össz_pnl": round(g["pnl"].sum(), 0),
        })
    return pd.DataFrame(sorok)


def main():
    kezdo = pd.Timestamp("2026-01-01", tz="UTC")
    napok = (pd.Timestamp.now(tz="UTC") - kezdo).days + 5

    # 1) a kereskedett papírok + a proxyk adata
    kereskedett = _adat(SYMBOLS, kezdo, napok, "Kereskedett termékek")
    if not kereskedett:
        print("Nincs adat a kereskedett termékekre."); return
    proxy_nyers = _adat(list(im.PROXIK.values()), kezdo, napok, "Intermarket proxyk (ETF)")
    if len(proxy_nyers) < 3:
        print("\n⚠ Túl kevés proxy-adat jött le — az elemzés nem megbízható."); return

    # kulcs -> DataFrame (a PROXIK szótár szerint visszafejtve)
    proxy_dfs = {k: proxy_nyers[t] for k, t in im.PROXIK.items() if t in proxy_nyers}
    print(f"\n  Elérhető proxyk: {', '.join(sorted(proxy_dfs))}")

    jell = im.jellemzok(proxy_dfs)
    if jell.empty:
        print("Nem sikerült intermarket jellemzőket számolni."); return

    # 2) alap-backtest a jelenlegi éles beállítással
    dfs_ind = {s: add_indicators(d) for s, d in kereskedett.items()}
    kozos = dict(min_score=6, kripto_trend_szuro=True, profit_vedelem=False)
    alap = portfolio_backtest(dfs_ind, **kozos)
    if not alap or not len(alap["trades"]):
        print("Az alap-backtest nem adott trade-et."); return
    tr = alap["trades"].copy()
    tr["entry_time"] = pd.to_datetime(tr["entry_time"], utc=True)
    tr["R"] = _trade_r(tr)

    # 3) minden trade-hez a BELÉPÉSKORI (múltbeli) intermarket állapot
    allapotok = [im.allapot_idopontban(jell, t) for t in tr["entry_time"]]
    tr["risk_on"] = [a.get("risk_on", np.nan) for a in allapotok]
    tr["rezsim"] = [a.get("rezsim", "ISMERETLEN") for a in allapotok]
    tr["korr_rk"] = [a.get("korr_reszveny_kotveny", np.nan) for a in allapotok]

    print("\n" + "=" * 88)
    print(f"  DIAGNÓZIS — {len(tr)} trade, alap hozam {alap['metrics']['teljes_hozam_pct']:+.2f}%")
    print("=" * 88)

    print("\n  Eredmény REZSIM szerint:")
    g = tr.groupby("rezsim").agg(trade=("pnl", "size"), átlag_R=("R", "mean"),
                                 találat=("pnl", lambda x: (x > 0).mean() * 100),
                                 össz_pnl=("pnl", "sum"))
    g["átlag_R"] = g["átlag_R"].round(4); g["találat"] = g["találat"].round(1)
    g["össz_pnl"] = g["össz_pnl"].round(0)
    print(g.to_string())

    for oszlop, nev in [("risk_on", "kockázatvállalási index"),
                        ("korr_rk", "részvény-kötvény korreláció")]:
        b = _bontas(tr, oszlop)
        print(f"\n  Eredmény a(z) {nev} sávjai szerint:")
        print("    (kevés trade -> nem értékelhető)" if b is None else b.to_string(index=False))

    # 4) SZŰRŐ-TESZT idő-felezéssel (a túlillesztés ellen)
    kozep = tr["entry_time"].min() + (tr["entry_time"].max() - tr["entry_time"].min()) / 2
    elso = tr[tr["entry_time"] <= kozep]
    masodik = tr[tr["entry_time"] > kozep]
    print("\n" + "=" * 88)
    print("  SZŰRŐ-TESZT (az első félidőn keressük a szabályt, a MÁSODIKON ellenőrizzük)")
    print("=" * 88)
    if len(elso) < 8 or len(masodik) < 8:
        print(f"  Túl kevés trade a kettévágáshoz ({len(elso)} / {len(masodik)}) — nem értékelhető.")
    else:
        # az első félidő legrosszabb rezsimje
        g1 = elso.groupby("rezsim")["R"].mean()
        legrosszabb = g1.idxmin()
        print(f"  Az 1. félidőben a leggyengébb rezsim: {legrosszabb} (átlag {g1.min():+.4f} R)")
        m_szurt = masodik[masodik["rezsim"] != legrosszabb]
        print(f"\n  A 2. félidő (ellenőrző) eredménye:")
        print(f"    minden trade      : {len(masodik):3d} trade, átlag {masodik['R'].mean():+.4f} R, "
              f"össz P/L {masodik['pnl'].sum():+,.0f}")
        print(f"    a rossz rezsim nélkül: {len(m_szurt):3d} trade, átlag "
              f"{(m_szurt['R'].mean() if len(m_szurt) else float('nan')):+.4f} R, "
              f"össz P/L {m_szurt['pnl'].sum():+,.0f}")
        javit = len(m_szurt) and m_szurt["pnl"].sum() > masodik["pnl"].sum()
        print("\n  ÍTÉLET: " + (
            "a szűrő a NEM LÁTOTT félidőn is javított — érdemes tovább vizsgálni."
            if javit else
            "a szűrő a nem látott félidőn NEM javított — nálunk ez az információ nem hasznosul."))

    tr.to_csv("backtest_intermarket_trades.csv", index=False, encoding="utf-8-sig")
    print("\n  ✔ mentve: backtest_intermarket_trades.csv")
    print("\n  Emlékeztető: kevés trade -> zajos következtetés. Az intermarket kapcsolatok")
    print("  ráadásul IDŐBEN VÁLTOZNAK (az olaj-CAD kapcsolat is szétesett már többször).")
    print("  A múlt nem előrejelzés; ez elemzés, nem tanács.\n")


if __name__ == "__main__":
    main()
