# backtest_konfluencia.py
# A PEER-KRITIKA ADATALAPÚ TESZTJE.
#
# A kritika (LinkedIn-komment): "A 6/6 konfluenciában a MACD és az SMA kb. ugyanabból
# jön, az ADX-nek és az ATR-nek meg nincs előjele — azt inkább MÉRETEZÉSRE/SZŰRÉSRE
# kéne használni, mint SZAVAZNI. És nem köt ez keveset?"
#
# KULCS-FELISMERÉS: a JELENLEGI beállítás 6/6 (min_score=6), vagyis MIND a 6 szavazatnak
# igaznak kell lennie. Így az ADX, a volatilitás és a volumen DE FACTO MÁR KAPU (kötelező
# szűrő) — a "szavazat vs kapu" különbség 6/6-nál nem is látszik. A különbség csak akkor
# jelentkezik, ha LAZÍTUNK a küszöbön.
#
# EZÉRT a valódi teszt: válasszuk SZÉT az iránytalan KAPUKAT (ADX + volatilitás + volumen,
# mindig kötelező) az IRÁNYOS SZAVAZATOKTÓL (SMA50, SMA200, RSI), majd LAZÍTSUK az irányos
# küszöböt (3/3 -> 2/3 -> 1/3). A kérdés: a peer architektúrája többet kereskedik-e (a "kevés
# kötés" panaszra), ANÉLKÜL hogy elveszne az él?
#
#   - "6/6 ALAP"        = a jelenlegi score_entry, min_score=6
#   - "Kapu + 3/3 irány"= score_entry_iranyos, min_score=3  -> EKVIVALENS a 6/6-tal (kontroll!)
#   - "Kapu + 2/3 irány"= egy irányos jel hiányozhat  -> többet kereskedik
#   - "Kapu + 1/3 irány"= elég 1 irányos jel          -> még többet kereskedik
#   - "Kapu(vol.nélkül)+2/3" = a volumen-kaput is elvéve (a volumen-él vitatott)
#
# HASZNÁLAT:  python kutatas/backtest_konfluencia.py
# A múlt nem előrejelzés; ez elemzés, nem tanács.

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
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


def _sor(nev, r):
    m = r["metrics"]
    return {"beállítás": nev, "hozam_%": round(m["teljes_hozam_pct"], 2),
            "max_dd_%": round(m["max_drawdown_pct"], 2), "trade": m["trade_szam"],
            "találati_%": round(m["talalati_arany_pct"], 1),
            "profit_factor": round(m["profit_factor"], 2), "sharpe": round(m["sharpe"], 2)}


def main():
    kezdo = pd.Timestamp("2026-01-01", tz="UTC")
    napok = (pd.Timestamp.now(tz="UTC") - kezdo).days + 5
    print("\n=== Órás adat lekérése (egyszer) ===")
    dfs = _adat(kezdo, napok)
    if not dfs:
        print("Nincs adat."); return

    # a bevezetett élő beállítás: min_score itt az IRÁNYOS küszöb (a scorer dönti el, mit jelent)
    kozos = dict(kripto_trend_szuro=True, profit_vedelem=False)

    # a volumen-kaput elvevő variáns scorer-e
    scorer_nincs_vol = partial(score_entry_iranyos, volumen_kapu=False)

    # AUTO (rezsim-váltó): erős trendben (ADX>=25) kapu+2/3, oldalazásban szigorú 6/6
    scorer_auto = partial(score_entry_auto, rezsim_adx_kuszob=25.0, strict_min_score=6)

    beallitasok = [
        ("6/6 ALAP (jelenlegi)",       dict(min_score=6, scorer=score_entry)),
        ("Kapu + 3/3 irány (=6/6)",    dict(min_score=3, scorer=score_entry_iranyos)),
        ("Kapu + 2/3 irány",           dict(min_score=2, scorer=score_entry_iranyos)),
        ("Kapu + 1/3 irány",           dict(min_score=1, scorer=score_entry_iranyos)),
        ("Kapu(volumen nélkül)+2/3",   dict(min_score=2, scorer=scorer_nincs_vol)),
        ("Auto rezsim (trend 2/3 | oldalazás 6/6)", dict(min_score=2, scorer=scorer_auto)),
    ]

    print("\n=== Futtatás ===")
    sorok = []
    for nev, kw in beallitasok:
        r = portfolio_backtest(dfs, **kozos, **kw)
        if r:
            sorok.append(_sor(nev, r)); s = sorok[-1]
            print(f"  {nev:28s} hozam {s['hozam_%']:+7.2f}%  maxDD {s['max_dd_%']:6.1f}%  "
                  f"trade {s['trade']:3d}  PF {s['profit_factor']}")

    tabla = pd.DataFrame(sorok)
    tabla.to_csv("backtest_konfluencia_eredmeny.csv", index=False, encoding="utf-8-sig")

    print("\n" + "=" * 96)
    print("  KONFLUENCIA-MODELL: iránytalan KAPU + irányos SZAVAZAT vs a jelenlegi 6/6")
    print("  ($100k, min_score=IRÁNYOS küszöb, kriptó trend-szűrő BE, profit-védő KI, év elejétől)")
    print("=" * 96)
    print(tabla.to_string(index=False))
    print("=" * 96)

    if len(tabla) >= 2:
        alap = tabla.iloc[0]; ekv = tabla.iloc[1]
        print(f"\n  [KONTROLL] '6/6 ALAP' vs 'Kapu + 3/3 irány' — elvileg AZONOSNAK kell lenniük:")
        print(f"      hozam {alap['hozam_%']:+.2f}% vs {ekv['hozam_%']:+.2f}%   "
              f"trade {alap['trade']} vs {ekv['trade']}")
        egyezik = (abs(alap['hozam_%'] - ekv['hozam_%']) < 0.01 and alap['trade'] == ekv['trade'])
        print(f"      -> {'✔ EGYEZIK (a szétválasztás matematikailag ekvivalens 6/6-nál)' if egyezik else '⚠ ELTÉR — nézd meg a scorert'}")

        print("\n  Ítélet a lazításról (a hozam ÉS a drawdown ÉS a kötésszám együtt):")
        for _, r in tabla.iloc[2:].iterrows():
            dh = r["hozam_%"] - alap["hozam_%"]; dd = r["max_dd_%"] - alap["max_dd_%"]
            tobb = r["trade"] - alap["trade"]
            if dh > 0.5 and dd >= -1.0:
                v = "JAVÍT — a kapu+lazább irány TÖBBET keres, nem nagyobb kockázattal"
            elif dh > 0.5:
                v = "több hozam, de NAGYOBB drawdown — mérlegelendő"
            elif dh < -0.5:
                v = "RONT — a lazítás rontja az élt (a szigor a lényeg)"
            else:
                v = "semleges/vegyes"
            print(f"    {r['beállítás']:28s} Δhozam {dh:+6.2f}%  ΔmaxDD {dd:+6.1f}%  "
                  f"Δtrade {tobb:+4d}  -> {v}")

    print("\n  ✔ mentve: backtest_konfluencia_eredmeny.csv")
    print("  Tanulság: ha a lazítás nem javít, a peernek IGAZA van az elméletben (kapu != szavazat),")
    print("  de a SZIGOR a profitforrás — a kevés kötés FEATURE, nem bug. A múlt nem jóslat.\n")


if __name__ == "__main__":
    main()
