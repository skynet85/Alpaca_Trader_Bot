# attribution.py
# SZABÁLY-ATTRIBÚCIÓ — melyik szavazat ér valamit, és melyik csak zaj?
#
# A döntésnapló minden sorhoz elmenti az indikátor-pillanatképet, ezért a hat
# szavazat utólag újraszámolható. A belépéseket előrejátsszuk historikus
# gyertyákon (a compare.py motorjával), és minden trade R-eredményét
# összevetjük azzal, hogy AZ ADOTT SZABÁLY hogyan szavazott.
#
#   python kutatas/attribution.py                     # a végrehajtott A-ág belépések
#   python kutatas/attribution.py --mind              # minden trigger (KIVÁRÁS-ok is szimulálva)
#   python kutatas/attribution.py --timeframe 15min --max-bars 96 --save
#
# ÉRTELMEZÉS: ha egy szabály "+" szavazatai mellett az átlag R érdemben jobb,
# mint a "−" szavazatoknál, a szabály informatív. Ha nincs különbség, zaj —
# és a pontozóban csak hígítja a jó szabályokat.
# FIGYELEM: 30 trade alatt az egész táblázat nagyrészt véletlen.

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
import argparse

import pandas as pd

from strategy import ATR_PCT_MAX, ATR_PCT_MIN
from trade_logger import load_trades
from compare import tiszta_naplo, trade_szimulacio, gyertyak_betoltese, _utc

BELEPES = ("VÉTEL", "ELADÁS")

# A hat szavazat újraszámítása a naplózott pillanatképből.
# Kulcs: (leírás, kötelező_mezők, függvény(sor) -> bool)
# A kötelező mezők NaN-ját ELŐRE ellenőrizzük, mert a pandasban a `100 > NaN`
# csendben False-t ad — a hiányzó adat hamis "−" szavazatnak látszana.
SZABALYOK = {
    "trend_sma50": ("Trend (ár vs SMA50)", ["ar", "sma50"],
                    lambda r: r["ar"] > r["sma50"] if r["dontes"] == "VÉTEL" else r["ar"] < r["sma50"]),
    "nagy_idosik": ("Nagy idősík (ár vs SMA200)", ["ar", "sma200"],
                    lambda r: r["ar"] > r["sma200"] if r["dontes"] == "VÉTEL" else r["ar"] < r["sma200"]),
    "adx": ("ADX > 20 (van trend)", ["adx"], lambda r: r["adx"] > 20),
    "rsi": ("RSI-szűrő", ["rsi"],
            lambda r: r["rsi"] < 70 if r["dontes"] == "VÉTEL" else r["rsi"] > 30),
    "volumen": ("Volumen átlag felett", ["volumen", "vol_atlag"],
                lambda r: r["volumen"] > r["vol_atlag"]),
    "volatilitas": ("ATR-percentilis egészséges sávban", ["atr_pct"],
                    lambda r: ATR_PCT_MIN <= r["atr_pct"] <= ATR_PCT_MAX),
}


def szavazatok_ujraszamitasa(df):
    """Minden naplósorhoz kiszámolja a hat szavazatot a pillanatképből.
    Hiányzó bemenet -> None (nem hamis '−' szavazat)."""
    df = df.copy()
    szukseges = ["ar", "sma50", "sma200", "adx", "rsi", "volumen", "vol_atlag", "atr_pct"]
    for oszlop in szukseges:
        df[oszlop] = pd.to_numeric(df.get(oszlop), errors="coerce")
    for kulcs, (_nev, mezok, fn) in SZABALYOK.items():
        def biztonsagos(sor, fn=fn, mezok=mezok):
            try:
                if any(pd.isna(sor[m]) for m in mezok):
                    return None
                return bool(fn(sor))
            except Exception:
                return None
        df[f"szab_{kulcs}"] = df.apply(biztonsagos, axis=1)
    return df


def attribucio(trades_R, dontesek):
    """
    trades_R: a szimulált trade-ek (compare.trade_szimulacio kimenete, R oszloppal).
    dontesek: a naplósorok az újraszámolt szavazatokkal.
    Join: (idopont, symbol) — a szimuláció a naplósorból indult, így pontos.
    """
    d = dontesek.copy()
    d["idopont"] = pd.to_datetime(d["idopont"])
    t = trades_R.copy()
    t["idopont"] = pd.to_datetime(t["idopont"])
    ossz = t.merge(d, on=["idopont", "symbol"], how="left", suffixes=("", "_naplo"))

    sorok = []
    for kulcs, (nev, _mezok, _fn) in SZABALYOK.items():
        oszlop = f"szab_{kulcs}"
        if oszlop not in ossz.columns:
            continue
        resz = ossz[ossz[oszlop].notna()]
        plusz = resz[resz[oszlop] == True]     # noqa: E712
        minusz = resz[resz[oszlop] == False]   # noqa: E712
        sorok.append({
            "szabály": nev,
            "＋db": len(plusz), "＋átlagR": plusz["R"].mean() if len(plusz) else float("nan"),
            "＋talalat%": (plusz["R"] > 0).mean() * 100 if len(plusz) else float("nan"),
            "－db": len(minusz), "－átlagR": minusz["R"].mean() if len(minusz) else float("nan"),
            "különbség_R": ((plusz["R"].mean() if len(plusz) else 0) -
                            (minusz["R"].mean() if len(minusz) else 0)),
        })
    return pd.DataFrame(sorok), ossz


def pontszam_bontas(ossz):
    if "pont" not in ossz.columns:
        return pd.DataFrame()
    p = ossz[pd.to_numeric(ossz["pont"], errors="coerce").notna()].copy()
    if p.empty:
        return pd.DataFrame()
    p["pont"] = p["pont"].astype(float).astype(int)
    return p.groupby("pont").agg(
        trade=("R", "size"), atlag_R=("R", "mean"),
        talalat_pct=("R", lambda s: (s > 0).mean() * 100),
        ossz_R=("R", "sum")).reset_index()


def main():
    ap = argparse.ArgumentParser(description="Szabály-szintű attribúció a naplókból.")
    ap.add_argument("--ag", default="A", choices=["A", "B"])
    ap.add_argument("--mind", action="store_true",
                    help="Minden belépési jel (nem csak a végrehajtottak)")
    ap.add_argument("--timeframe", default="hour", choices=["day", "hour", "15min", "minute"])
    ap.add_argument("--max-bars", type=int, default=48)
    ap.add_argument("--cooldown", type=float, default=4)
    ap.add_argument("--save", action="store_true")
    args = ap.parse_args()

    naplo = tiszta_naplo(load_trades(args.ag))
    if naplo.empty:
        print("Nincs napló. Futtasd előbb az appot/runnert.")
        return
    naplo = naplo[naplo["dontes"].isin(BELEPES)]
    if not args.mind and "vegrehajtva" in naplo.columns:
        vh = naplo[naplo["vegrehajtva"].astype(str).str.lower() == "true"]
        if len(vh) >= 5:
            naplo = vh
        else:
            print(f"(csak {len(vh)} végrehajtott belépés — minden jelet használunk)")
    if naplo.empty:
        print("Nincs belépési jel a naplóban.")
        return

    naplo = szavazatok_ujraszamitasa(naplo)
    symbols = sorted(naplo["symbol"].dropna().unique())
    print(f"{len(naplo)} belépési jel, {len(symbols)} termék. Árfolyamok letöltése...")
    gyertyak = gyertyak_betoltese(symbols, _utc(naplo["idopont"].min()), args.timeframe)
    if not gyertyak:
        print("Nincs árfolyamadat — nem megy a szimuláció.")
        return

    trades = trade_szimulacio(naplo, gyertyak, args.max_bars, args.cooldown)
    if trades.empty:
        print("Nem volt szimulálható trade.")
        return

    tabla, ossz = attribucio(trades, naplo)
    print("\n" + "=" * 78)
    print(f"  SZABÁLY-ATTRIBÚCIÓ — {args.ag} ág, {len(trades)} szimulált trade")
    print("=" * 78)
    with pd.option_context("display.float_format", "{:+.3f}".format):
        print(tabla.to_string(index=False))
    print("\n  Olvasat: a 'különbség_R' a szabály értéke. Pozitív és nagy -> informatív;")
    print("  nulla körül -> zaj, ami csak hígítja a pontozót.")

    pb = pontszam_bontas(ossz)
    if not pb.empty:
        print("\n  PONTSZÁM SZERINTI EREDMÉNY:")
        with pd.option_context("display.float_format", "{:+.3f}".format):
            print(pb.to_string(index=False))

    if len(trades) < 30:
        print(f"\n  ⚠️ Csak {len(trades)} trade — 30 alatt az eredmény nagyrészt VÉLETLEN.")
        print("     Gyűjts több adatot, mielőtt szabályt dobsz vagy súlyozol át.")

    if args.save:
        tabla.to_csv("attribution_szabalyok.csv", index=False)
        ossz.to_csv("attribution_trades.csv", index=False)
        print("\n  Mentve: attribution_szabalyok.csv, attribution_trades.csv")


if __name__ == "__main__":
    main()
