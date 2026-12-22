# compare.py
# AZ A/B KÍSÉRLET KIÉRTÉKELÉSE — melyik ág hozott jobb döntéseket?
#
#   A ág = backtestelt pontozó szabály + LLM vétó
#   B ág = tiszta LLM-döntés
#
# Két szint:
#   1. STATISZTIKA (hálózat nélkül): döntés-eloszlás, egyetértési arány, kereszttábla,
#      pontszám-bontás, korlátozások okai.
#   2. SZIMULÁCIÓ (--simulate): minden belépési döntést előre játszik historikus
#      gyertyákon a naplózott stop/TP szintekkel, és R-többszörösben méri az eredményt.
#      Az R-alapú mérés teszi a két ágat összehasonlíthatóvá a pozícióméretüktől függetlenül.
#
# Használat:
#   python kutatas/compare.py
#   python kutatas/compare.py --simulate --timeframe hour --max-bars 48
#
# FONTOS: ez a DÖNTÉSEK minőségét méri, nem a tényleges számlaeredményt (élesben
# csak az egyik ág kereskedik). Nem befektetési tanács.

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
import argparse
from datetime import datetime

import pandas as pd

from trade_logger import load_trades

BELEPES = ("VÉTEL", "ELADÁS")


def _helyi_tz():
    """A naplók helyi idővel, időzóna nélkül készülnek — ezt a gép időzónájának vesszük."""
    return datetime.now().astimezone().tzinfo


def _utc(ts):
    ts = pd.Timestamp(ts)
    return ts.tz_localize(_helyi_tz()).tz_convert("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")


def tiszta_naplo(df):
    """Csak a valódi döntés-sorok (a STOP-MÓDOSÍTÁS bejegyzések nem döntések)."""
    if df.empty:
        return df
    df = df[df["dontes"] != "STOP-MÓDOSÍTÁS"].copy()
    df["idopont"] = pd.to_datetime(df["idopont"], errors="coerce")
    return df.dropna(subset=["idopont"]).sort_values("idopont")


# ----------------------------------------------------------------------
# 1. STATISZTIKA
# ----------------------------------------------------------------------
def statisztika(fa, fb):
    print("\n" + "=" * 64)
    print("  A/B DÖNTÉS-STATISZTIKA")
    print("=" * 64)

    for nev, df in [("A — Pontozó szabály + LLM vétó", fa), ("B — Tiszta LLM", fb)]:
        print(f"\n{nev}")
        if df.empty:
            print("   (nincs adat)")
            continue
        print(f"   Ciklusok: {len(df)} | Időszak: {df['idopont'].min():%Y-%m-%d %H:%M} "
              f"– {df['idopont'].max():%Y-%m-%d %H:%M}")
        eloszlas = df["dontes"].value_counts()
        for k, v in eloszlas.items():
            print(f"     {k:<12} {v:>5}  ({v / len(df) * 100:5.1f}%)")
        belepok = df[df["dontes"].isin(BELEPES)]
        print(f"   Belépési jelek: {len(belepok)}")
        if "vegrehajtva" in df.columns:
            vh = df[df["vegrehajtva"].astype(str).str.lower() == "true"]
            print(f"   Ténylegesen végrehajtva: {len(vh)}")

    # Pontszám-bontás (A ág)
    if not fa.empty and "pont" in fa.columns:
        pontos = fa[pd.to_numeric(fa["pont"], errors="coerce").notna()].copy()
        if not pontos.empty:
            pontos["pont"] = pontos["pont"].astype(float)
            print("\n  A ág — pontszám-eloszlás (hány szabály értett egyet):")
            for pont, csoport in pontos.groupby("pont"):
                belep = (csoport["dontes"].isin(BELEPES)).sum()
                print(f"     {int(pont)} pont: {len(csoport):>4} ciklus, ebből belépés: {belep}")

    # Korlátozások okai
    for nev, df in [("A", fa), ("B", fb)]:
        if df.empty or "megjegyzes" not in df.columns:
            continue
        okok = df["megjegyzes"].dropna().astype(str)
        okok = okok[okok.str.strip() != ""]
        if len(okok):
            print(f"\n  {nev} ág — leggyakoribb korlátozások/megjegyzések:")
            for ok, db in okok.value_counts().head(8).items():
                print(f"     {db:>4}× {ok[:70]}")

    # Egyetértés
    if not fa.empty and not fb.empty:
        osszevont = pd.merge_asof(
            fa[["idopont", "symbol", "dontes"]].sort_values("idopont"),
            fb[["idopont", "symbol", "dontes"]].sort_values("idopont"),
            on="idopont", by="symbol", direction="nearest",
            tolerance=pd.Timedelta("60s"), suffixes=("_A", "_B")).dropna(subset=["dontes_B"])
        if len(osszevont):
            egyezes = (osszevont["dontes_A"] == osszevont["dontes_B"]).mean() * 100
            print(f"\n  EGYETÉRTÉS: {egyezes:.1f}%  ({len(osszevont)} közös ciklus)")
            print("\n  Kereszttábla (sor = A, oszlop = B):")
            print(pd.crosstab(osszevont["dontes_A"], osszevont["dontes_B"]).to_string())


# ----------------------------------------------------------------------
# 2. SZIMULÁCIÓ — a döntések előrejátszása historikus gyertyákon
# ----------------------------------------------------------------------
def gyertyak_betoltese(symbols, tol, timeframe):
    """Historikus gyertyák szimbólumonként. Hiba esetén üres dict (statisztika azért megy)."""
    try:
        from backtest import fetch_data
    except Exception as e:
        print(f"  [!] Adatmodul nem elérhető ({e}) — szimuláció kihagyva.")
        return {}
    napok = max((pd.Timestamp.now(tz="UTC") - tol).days + 5, 7)
    adat = {}
    for s in symbols:
        try:
            df = fetch_data(s, napok, timeframe)
            if df is not None and not df.empty:
                df = df.copy()
                df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
                adat[s] = df.sort_values("timestamp").reset_index(drop=True)
        except Exception as e:
            print(f"  [!] {s}: adatletöltés sikertelen ({e})")
    return adat


def trade_szimulacio(df_ag, gyertyak, max_bars=48, cooldown_ora=4):
    """
    Minden belépési döntést előrejátszik: stop vagy TP érintése (konzervatívan a stopot
    nézve előbb), különben kilépés max_bars gyertya után az akkori záróáron.

    Duplikáció-kezelés: egy szimbólumban egyszerre csak EGY nyitott trade lehet,
    és a lezárás után cooldown_ora ideig nem nyitunk újat — különben a ciklusonként
    ismétlődő azonos jel többszörösen számítana bele.
    """
    trades = []
    nyitva_ig = {}  # symbol -> ameddig nem nyitunk újat

    for _, sor in df_ag.iterrows():
        dontes, symbol = sor["dontes"], sor["symbol"]
        if dontes not in BELEPES or symbol not in gyertyak:
            continue
        try:
            belepes_ar = float(sor["ar"])
            stop = float(sor["stop"])
            tp = float(sor["take_profit"])
        except (TypeError, ValueError):
            continue
        if stop == belepes_ar:
            continue

        t0 = _utc(sor["idopont"])
        if symbol in nyitva_ig and t0 < nyitva_ig[symbol]:
            continue  # még "nyitva" egy korábbi trade, vagy cooldown alatt vagyunk

        df = gyertyak[symbol]
        jovo = df[df["timestamp"] > t0].head(max_bars)
        if jovo.empty:
            continue

        long = dontes == "VÉTEL"
        kockazat = abs(belepes_ar - stop)
        kilepes_ar, ok, kilepes_ido = None, None, None

        for _, gy in jovo.iterrows():
            if long:
                if gy["low"] <= stop:
                    kilepes_ar, ok = stop, "SL"
                elif gy["high"] >= tp:
                    kilepes_ar, ok = tp, "TP"
            else:
                if gy["high"] >= stop:
                    kilepes_ar, ok = stop, "SL"
                elif gy["low"] <= tp:
                    kilepes_ar, ok = tp, "TP"
            if kilepes_ar is not None:
                kilepes_ido = gy["timestamp"]
                break

        if kilepes_ar is None:  # horizonton belül egyik szint sem teljesült
            kilepes_ar, ok = float(jovo.iloc[-1]["close"]), "IDŐ"
            kilepes_ido = jovo.iloc[-1]["timestamp"]

        pnl = (kilepes_ar - belepes_ar) if long else (belepes_ar - kilepes_ar)
        trades.append({
            "idopont": sor["idopont"], "symbol": symbol, "irany": dontes,
            "belepes": belepes_ar, "kilepes": round(kilepes_ar, 2), "ok": ok,
            "pnl_per_reszveny": round(pnl, 4),
            "R": round(pnl / kockazat, 3) if kockazat > 0 else 0.0,
            "pont": sor.get("pont", ""),
        })
        nyitva_ig[symbol] = pd.Timestamp(kilepes_ido) + pd.Timedelta(hours=cooldown_ora)

    return pd.DataFrame(trades)


def szimulacio_riport(nev, tr):
    print(f"\n{nev}")
    if tr.empty:
        print("   (nem volt szimulálható belépés)")
        return None
    n = len(tr)
    nyerok = tr[tr["R"] > 0]
    veszto_R = -tr[tr["R"] <= 0]["R"].sum()
    pf = (nyerok["R"].sum() / veszto_R) if veszto_R > 0 else float("inf")
    print(f"   Trade-ek:          {n}")
    print(f"   Összes R:          {tr['R'].sum():+.2f} R")
    print(f"   Átlag R / trade:   {tr['R'].mean():+.3f} R   <-- a döntésminőség fő mérőszáma")
    print(f"   Találati arány:    {len(nyerok) / n * 100:.1f}%")
    print(f"   Profit factor:     {'inf' if pf == float('inf') else f'{pf:.2f}'}")
    print(f"   Kilépések:         {dict(tr['ok'].value_counts())}")
    return {"n": n, "ossz_R": tr["R"].sum(), "atlag_R": tr["R"].mean(),
            "talalat": len(nyerok) / n * 100, "pf": pf}


# ----------------------------------------------------------------------
def main():
    p = argparse.ArgumentParser(description="A/B döntésnaplók kiértékelése.")
    p.add_argument("--simulate", action="store_true",
                   help="Belépések előrejátszása historikus adaton (hálózat kell)")
    p.add_argument("--timeframe", default="hour", choices=["day", "hour", "15min", "minute"])
    p.add_argument("--max-bars", type=int, default=48, help="Max tartási idő gyertyában")
    p.add_argument("--cooldown", type=float, default=4, help="Óra két trade között szimbólumonként")
    p.add_argument("--save", action="store_true", help="Szimulált trade-ek mentése CSV-be")
    args = p.parse_args()

    fa, fb = tiszta_naplo(load_trades("A")), tiszta_naplo(load_trades("B"))
    if fa.empty and fb.empty:
        print("Nincs napló a logs/ mappában. Futtasd előbb az app.py-t néhány ciklusra.")
        return

    statisztika(fa, fb)

    if not args.simulate:
        print("\n(A tényleges eredmény-összehasonlításhoz futtasd: python kutatas/compare.py --simulate)")
        return

    print("\n" + "=" * 64)
    print(f"  SZIMULÁCIÓ — belépések előrejátszása ({args.timeframe}, max {args.max_bars} gyertya)")
    print("=" * 64)

    symbols = sorted(set(fa["symbol"].dropna()) | set(fb["symbol"].dropna()))
    legkorabbi = min([d["idopont"].min() for d in (fa, fb) if not d.empty])
    gyertyak = gyertyak_betoltese(symbols, _utc(legkorabbi), args.timeframe)
    if not gyertyak:
        print("  Nincs elérhető árfolyamadat — szimuláció kihagyva.")
        return

    tra = trade_szimulacio(fa, gyertyak, args.max_bars, args.cooldown)
    trb = trade_szimulacio(fb, gyertyak, args.max_bars, args.cooldown)
    ra = szimulacio_riport("A — Pontozó szabály + LLM vétó", tra)
    rb = szimulacio_riport("B — Tiszta LLM", trb)

    print("\n" + "=" * 64)
    print("  VERDIKT")
    print("=" * 64)
    if ra and rb:
        kul = ra["atlag_R"] - rb["atlag_R"]
        jobb = "A" if kul > 0 else "B"
        print(f"  Átlag R/trade:  A {ra['atlag_R']:+.3f}  vs  B {rb['atlag_R']:+.3f}"
              f"   -> a(z) {jobb} ág jobb ({abs(kul):.3f} R különbség)")
        minta = min(ra["n"], rb["n"])
        if minta < 30:
            print(f"  ⚠️ FIGYELEM: kevés minta ({minta} trade a kisebbik ágon).")
            print("     30 trade alatt az eredmény nagyrészt véletlen — gyűjts több adatot,")
            print("     mielőtt bármelyik ág mellett döntesz.")
    else:
        print("  Az egyik ágon nem volt szimulálható trade — nincs érdemi összehasonlítás.")

    if args.save:
        if not tra.empty:
            tra.to_csv("compare_trades_A.csv", index=False)
        if not trb.empty:
            trb.to_csv("compare_trades_B.csv", index=False)
        print("\n  Mentve: compare_trades_A.csv, compare_trades_B.csv")


if __name__ == "__main__":
    main()
