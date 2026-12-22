# elemzes_kilepesek.py
# A KÜLSŐ ÁTOLVASÁS NÉGY MÉRŐSZÁMA — egy futtatásban.
#
# Egy független szakmai átolvasás (2026-08-22) négy számot kért, mondván: ezek együtt
# megválaszolják a felvetett kérdések többségét. Ez a szkript pontosan azokat számolja ki:
#
#   1. HÁNY LEZÁRT KÖTÉSEN alapul az egész (+ időszak, nevek száma, bruttó/nettó)
#      -> 200 kötés alatt a paraméterválasztások nem különböztethetők meg a zajtól.
#   2. AZ 1R SZINT SORSA — hány kötés érintette az 1R-t, és abból mennyi ért célba,
#      mennyi zárt nullán -> ez dönt a breakeven-ugrásról.
#   3. KILÉPÉS TÍPUSONKÉNTI MEGOSZLÁS — TP / BE / stop / trailing / napvégi zárás
#      -> egyszerre dönt a cél geometriájáról, a trailing hasznáról és az overnightról.
#   4. A 2/3 vs 3/3 DÖNTÉS MINTASZÁMA + konfidencia — hány kötés van a PF mögött,
#      nem hány walk-forward szakasz.
#
# (A negyedik kért szám, a LIMIT BETÖLTÉSI ARÁNY, élő megbízás-naplóból jön, nem
#  backtestből — arra külön mérés kell, lásd a kiírt megjegyzést a végén.)
#
# HASZNÁLAT:
#   python kutatas/elemzes_kilepesek.py                  # friss backtest futtatása és elemzése
#   python kutatas/elemzes_kilepesek.py --csv fajl.csv   # meglévő trades CSV elemzése
#
# A múlt nem előrejelzés; ez elemzés, nem tanács.

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
import argparse
import math
import time

import pandas as pd


def _adat(kezdo, napok, symbols):
    from backtest import fetch_data
    from strategy import add_indicators
    dfs = {}
    for s in symbols:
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


def _wilson(nyero, ossz, z=1.96):
    """Wilson-féle konfidencia-intervallum egy arányra (kis mintán is helyes).

    MIÉRT EZ: a szokásos "arány ± 1,96·szórás" képlet kis mintán tartományon kívüli
    értéket is adhat (pl. negatív találati arányt). A Wilson-intervallum nem.
    """
    if ossz == 0:
        return (0.0, 0.0)
    p = nyero / ossz
    n = ossz
    nevezo = 1 + z * z / n
    kozep = (p + z * z / (2 * n)) / nevezo
    tav = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / nevezo
    return (max(0.0, kozep - tav), min(1.0, kozep + tav))


def elemez(tr):
    n = len(tr)
    print("\n" + "=" * 84)
    print("  1. MEKKORA A MINTA?")
    print("=" * 84)
    be = pd.to_datetime(tr["entry_time"], utc=True)
    print(f"  lezárt kötés          : {n}")
    print(f"  időszak               : {be.min():%Y-%m-%d} – "
          f"{pd.to_datetime(tr['exit_time'], utc=True).max():%Y-%m-%d}")
    print(f"  különböző termék      : {tr['symbol'].nunique()}")
    print(f"  hozam bruttó/nettó    : NETTÓ 5 bázispont csúszással "
          f"(jutalék nincs modellezve — az Alpaca részvényre jutalékmentes)")
    if n < 200:
        print(f"\n  ⚠ 200 kötés ALATT vagyunk ({n}). Ezen a mintán a paraméter-választások")
        print("    NEM különböztethetők meg megbízhatóan a zajtól. Az alábbi számok")
        print("    IRÁNYT mutatnak, nem bizonyítanak.")

    # ---------------------------------------------------------------- 2. kilépések
    print("\n" + "=" * 84)
    print("  2. KILÉPÉS TÍPUSONKÉNT  (a cél geometriája, a trailing haszna, az overnight)")
    print("=" * 84)
    g = tr.groupby("reason").agg(db=("pnl", "size"), ossz_pnl=("pnl", "sum"),
                                 atlag_pnl=("pnl", "mean"))
    g["arany_%"] = (g["db"] / n * 100).round(1)
    g = g.sort_values("db", ascending=False)
    print(g.round(2).to_string())

    tp = int(g.loc["TP", "db"]) if "TP" in g.index else 0
    eod = int(g.loc["EOD", "db"]) if "EOD" in g.index else 0
    be_db = int(g.loc["BE", "db"]) if "BE" in g.index else 0
    trail = sum(int(g.loc[k, "db"]) for k in ("TRAIL-NYERŐ", "TRAIL-VESZTES") if k in g.index)
    print(f"\n  fix célon kilépett    : {tp:4d}  ({tp/n*100:.1f}%)")
    print(f"  napvégi záráson       : {eod:4d}  ({eod/n*100:.1f}%)")
    print(f"  breakeven-stopon      : {be_db:4d}  ({be_db/n*100:.1f}%)")
    print(f"  trailing-stopon       : {trail:4d}  ({trail/n*100:.1f}%)")
    if tp / n < 0.25:
        print("\n  ÍTÉLET: a kötések többsége NEM éri el a 4×ATR célt, hanem napvégi záráson")
        print("    vagy stopon jön ki. Ilyenkor az '1:2 kockázat/hozam' NÉVLEGES — a")
        print("    ténylegesen futtatott rendszer inkább 2×ATR stoppal futó, max. néhány")
        print("    órás tartás. Ez érinti az overnight-döntést is: ha a nyertesek ritkán")
        print("    érik el a célt, az overnight nem hatástalan, csak nem kapott esélyt.")

    # ---------------------------------------------------------------- 3. az 1R sorsa
    if "max_r" in tr.columns:
        print("\n" + "=" * 84)
        print("  3. AZ 1R SZINT SORSA  (ez dönt a breakeven-ugrásról)")
        print("=" * 84)
        erintett = tr[tr["max_r"] >= 1.0]
        print(f"  1R-t érintett kötés   : {len(erintett)} / {n}  ({len(erintett)/n*100:.1f}%)")
        if len(erintett):
            e_tp = (erintett["reason"] == "TP").sum()
            e_be = (erintett["reason"] == "BE").sum()
            e_tr = erintett["reason"].isin(["TRAIL-NYERŐ", "TRAIL-VESZTES"]).sum()
            e_eod = (erintett["reason"] == "EOD").sum()
            e_sl = (erintett["reason"] == "SL").sum()
            print(f"    ebből célba ért     : {e_tp:4d}  ({e_tp/len(erintett)*100:.1f}%)")
            print(f"    breakevenen zárt    : {e_be:4d}  ({e_be/len(erintett)*100:.1f}%)")
            print(f"    trailingen zárt     : {e_tr:4d}  ({e_tr/len(erintett)*100:.1f}%)")
            print(f"    napvégi záráson     : {e_eod:4d}  ({e_eod/len(erintett)*100:.1f}%)")
            print(f"    teljes stopot kapott: {e_sl:4d}  ({e_sl/len(erintett)*100:.1f}%)")
            print(f"\n  az 1R-t érintettek átlaga: ${erintett['pnl'].mean():+,.2f}")
            if e_be / len(erintett) > 0.30:
                print("\n  ÍTÉLET: az 1R-t érintő kötések JELENTŐS része nullán zár. A breakeven-ugrás")
                print("    pont a legjobb szakaszban (1R és 2R között) teszi nullára a stopot, és")
                print("    egy hétköznapi visszahúzás kiüti. Érdemes KÉSŐBB léptetni (pl. 1,5R után")
                print("    +0,5R szintre), és lemérni a különbséget.")
            print(f"\n  MFE-eloszlás (meddig jutott a kötés a kedvező irányban, R-ben):")
            for kv in (0.5, 1.0, 1.5, 2.0, 3.0):
                db = (tr["max_r"] >= kv).sum()
                print(f"    legalább {kv:>3.1f}R-t elért: {db:4d}  ({db/n*100:5.1f}%)")

    # ---------------------------------------------------------------- 4. konfidencia
    print("\n" + "=" * 84)
    print("  4. MENNYIRE BIZTOS A TALÁLATI ARÁNY?  (nem hány szakasz — hány kötés)")
    print("=" * 84)
    nyero = int((tr["pnl"] > 0).sum())
    lo, hi = _wilson(nyero, n)
    print(f"  találati arány        : {nyero}/{n} = {nyero/n*100:.1f}%")
    print(f"  95% konfidencia       : {lo*100:.1f}% – {hi*100:.1f}%   (sáv: {(hi-lo)*100:.1f} százalékpont)")
    ny = tr[tr["pnl"] > 0]["pnl"]; ve = tr[tr["pnl"] <= 0]["pnl"]
    pf = ny.sum() / abs(ve.sum()) if len(ve) and ve.sum() != 0 else float("inf")
    print(f"  profit factor         : {pf:.2f}")
    if (hi - lo) > 0.15:
        print("\n  ÍTÉLET: a konfidencia-sáv SZÉLES. Ezen a mintán két hasonló profit factor")
        print("    (pl. 1,09 és 1,34) statisztikailag NEM különböztethető meg egymástól.")
        print("    A köztük való választás ezen az adaton hozam-alapú preferencia, nem bizonyíték.")

    print("\n" + "=" * 84)
    print("  MÉG HIÁNYZIK: a LIMIT BETÖLTÉSI ARÁNY")
    print("=" * 84)
    print("  A backtest 100%-os betöltést feltételez a jelzés-gyertya záróárán (+5 bp).")
    print("  Élesben mid-limit megy, ami a gyorsan meginduló papíroknál nem tölt be —")
    print("  és pont azok a nyertesek. Ezt CSAK az élő megbízás-naplóból lehet megmérni:")
    print("  hány limit belépés töltött be, és a be nem töltöttek után merre ment az ár.")
    print("  Ehhez több élő kötés kell, mint amennyi jelenleg rendelkezésre áll.\n")


def main():
    ap = argparse.ArgumentParser(description="A külső átolvasás mérőszámai.")
    ap.add_argument("--csv", default=None, help="meglévő trades CSV elemzése")
    ap.add_argument("--kezdet", default="2026-01-01")
    args = ap.parse_args()

    if args.csv:
        tr = pd.read_csv(args.csv)
        print(f"Betöltve: {args.csv} ({len(tr)} kötés)")
    else:
        from backtest_portfolio import portfolio_backtest, SYMBOLS
        kezdo = pd.Timestamp(args.kezdet, tz="UTC")
        napok = (pd.Timestamp.now(tz="UTC") - kezdo).days + 5
        print("\n=== Órás adat lekérése ===")
        dfs = _adat(kezdo, napok, SYMBOLS)
        if not dfs:
            print("Nincs adat."); return
        print("\n=== Backtest az ÉLES beállítással (kapu+2/3) ===")
        from strategy import score_entry_iranyos
        r = portfolio_backtest(dfs, min_score=2, scorer=score_entry_iranyos,
                               kripto_trend_szuro=True, profit_vedelem=False)
        if not r or not len(r["trades"]):
            print("Nem született kötés."); return
        tr = r["trades"]
        tr.to_csv("elemzes_kilepesek_trades.csv", index=False, encoding="utf-8-sig")
        print(f"  ✔ {len(tr)} kötés mentve: elemzes_kilepesek_trades.csv")

    if "reason" not in tr.columns:
        print("A CSV-ben nincs 'reason' oszlop."); return
    elemez(tr)


if __name__ == "__main__":
    main()
