# trade_logger.py
# TELJES naplózás a lokális gépre (logs/ mappa):
#   - trades_A.csv / trades_B.csv : mindkét ág döntése + indikátor-pillanatkép + pontszám
#   - llm_valaszok.csv            : a 3 LLM-ügynök teljes prompt/válasz párjai
#   - equity.csv                  : portfólióérték + vásárlóerő ciklusonként
#   - hibak.csv                   : futás közbeni hibák
# Ha egy régi logfájl fejléce eltér (séma-változás), automatikusan átnevezzük
# *_regi_<időbélyeg>.csv névre, és új fájl indul — adat nem vész el.

import csv
import os
from datetime import datetime

LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")

TRADE_FIELDS = ["idopont", "ag", "symbol", "ar", "dontes", "mennyiseg", "stop", "take_profit",
                "vegrehajtva", "pont", "max_pont",
                "rsi", "adx", "atr", "atr_pct", "macd", "macd_signal",
                "sma50", "sma200", "volumen", "vol_atlag", "megjegyzes"]
LLM_FIELDS = ["idopont", "symbol", "agens", "prompt", "valasz"]
EQUITY_FIELDS = ["idopont", "portfolio_ertek", "vasarloero"]
HIBA_FIELDS = ["idopont", "symbol", "hiba"]


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _open_log(path, fields):
    """Megnyitja a logfájlt hozzáfűzésre; sémaváltásnál elforgatja a régit."""
    os.makedirs(LOG_DIR, exist_ok=True)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8", newline="") as f:
                elso_sor = f.readline().strip()
            if elso_sor and elso_sor.split(",") != fields:
                uj_nev = path.replace(".csv", f"_regi_{datetime.now():%Y%m%d_%H%M%S}.csv")
                os.rename(path, uj_nev)
        except OSError:
            pass
    uj_fajl = not os.path.exists(path)
    f = open(path, "a", newline="", encoding="utf-8")
    w = csv.DictWriter(f, fieldnames=fields)
    if uj_fajl:
        w.writeheader()
    return f, w


def _iras(fajlnev, fields, sor):
    path = os.path.join(LOG_DIR, fajlnev)
    f, w = _open_log(path, fields)
    try:
        w.writerow(sor)
    finally:
        f.close()
    return path


# ----------------------------------------------------------------------
# DÖNTÉS-NAPLÓ (A és B ág, indikátor-pillanatképpel)
# ----------------------------------------------------------------------
def log_decision(ag, symbol, ar, dontes, mennyiseg=0, stop=None, take_profit=None,
                 vegrehajtva=False, megjegyzes="", pont=None, max_pont=None, indik=None):
    """
    ag: 'A' vagy 'B'. indik: dict az indikátor-pillanatképpel
    (rsi, adx, atr, atr_pct, macd, macd_signal, sma50, sma200, volumen, vol_atlag).
    """
    indik = indik or {}

    def _f(kulcs):
        v = indik.get(kulcs)
        try:
            return round(float(v), 4) if v == v and v is not None else ""
        except (TypeError, ValueError):
            return ""

    return _iras(f"trades_{ag}.csv", TRADE_FIELDS, {
        "idopont": _now(), "ag": ag, "symbol": symbol,
        "ar": round(float(ar), 2), "dontes": dontes, "mennyiseg": int(mennyiseg),
        "stop": stop if stop is not None else "",
        "take_profit": take_profit if take_profit is not None else "",
        "vegrehajtva": vegrehajtva,
        "pont": pont if pont is not None else "",
        "max_pont": max_pont if max_pont is not None else "",
        "rsi": _f("rsi"), "adx": _f("adx"), "atr": _f("atr"), "atr_pct": _f("atr_pct"),
        "macd": _f("macd"), "macd_signal": _f("macd_signal"),
        "sma50": _f("sma50"), "sma200": _f("sma200"),
        "volumen": _f("volumen"), "vol_atlag": _f("vol_atlag"),
        "megjegyzes": megjegyzes,
    })


# ----------------------------------------------------------------------
# LLM-, EQUITY- ÉS HIBANAPLÓ
# ----------------------------------------------------------------------
def log_llm(symbol, agens, prompt, valasz):
    """A teljes prompt és válasz mentése — az A/B audit alapja."""
    return _iras("llm_valaszok.csv", LLM_FIELDS, {
        "idopont": _now(), "symbol": symbol, "agens": agens,
        "prompt": prompt, "valasz": valasz,
    })


def log_equity(portfolio_ertek, vasarloero):
    """Portfólióérték ciklusonként — ebből rajzolódik a valós equity-görbe."""
    return _iras("equity.csv", EQUITY_FIELDS, {
        "idopont": _now(),
        "portfolio_ertek": round(float(portfolio_ertek), 2),
        "vasarloero": round(float(vasarloero), 2),
    })


# --- HIBA-THROTTLE: ugyanaz a hiba ne töltse tele a naplót ---------------
# VALÓS ESET (2026-08-27): a zárt piacon rekedt TSLA-pozíció miatt UGYANAZ a hiba
# 60-szor került a naplóba, tíz órán át. Egyetlen valódi probléma volt, de a napló
# használhatatlanná vált tőle — és pont ez a veszélyes: a zajban elveszik a ritka,
# fontos hiba. Ezért azonos hibát csak korlátozott gyakorisággal írunk ki, és az
# elnyomott ismétléseket MEGSZÁMOLJUK (a következő kiírás mutatja, hányszor jött).
HIBA_ISMETLES_MP = 900          # ugyanazt legfeljebb 15 percenként írjuk ki
_hiba_utolso = {}               # kulcs -> (utolsó_kiírás_ideje, elnyomott_darab)


def _hiba_kulcs(symbol, hiba):
    """A hiba 'lényege' — az első 120 karakter, változó részek nélkül.
    Így az azonos okú, de eltérő időbélyegű/azonosítójú hibák egy kulcsra esnek."""
    import re
    szoveg = re.sub(r"\b[0-9a-f]{8}-[0-9a-f-]{27,}\b", "<id>", str(hiba))   # UUID-k
    szoveg = re.sub(r"\d+\.\d+|\d{3,}", "<szám>", szoveg)                    # árak, mennyiségek
    return f"{symbol}|{szoveg[:120]}"


def log_error(symbol, hiba, throttle=True):
    """Hiba naplózása. `throttle=False` esetén mindig kiír (pl. egyedi, kritikus hiba)."""
    import time as _t
    szoveg = str(hiba)
    if throttle:
        kulcs = _hiba_kulcs(symbol, hiba)
        most = _t.monotonic()
        utolso, elnyomott = _hiba_utolso.get(kulcs, (None, 0))
        if utolso is not None and (most - utolso) < HIBA_ISMETLES_MP:
            _hiba_utolso[kulcs] = (utolso, elnyomott + 1)
            return None                     # elnyomva — csak számoljuk
        if elnyomott:
            szoveg = f"{szoveg}  [+{elnyomott} azonos ismétlés elnyomva az elmúlt " \
                     f"{HIBA_ISMETLES_MP // 60} percben]"
        _hiba_utolso[kulcs] = (most, 0)
    return _iras("hibak.csv", HIBA_FIELDS, {
        "idopont": _now(), "symbol": symbol, "hiba": szoveg,
    })


# ----------------------------------------------------------------------
# BETÖLTŐK a dashboardhoz
# ----------------------------------------------------------------------
# Ezekben a naplókban két bájt-azonos sor MINDIG hiba (duplikált esemény), soha nem
# valódi adat: egy megbízás-esemény azonosítója (order_id + időbélyeg + mennyiség)
# egyedi. Más naplókban viszont az azonosság LEHET valós (pl. két azonos hibaüzenet
# ugyanabban a másodpercben), ezért ott NEM deduplikálunk.
DEDUP_NAPLOK = {"megbizas_esemenyek.csv"}


def load_log(fajlnev, dedup=None):
    """CSV betöltése DataFrame-ként; üres DataFrame, ha még nincs napló.

    DEDUPLIKÁLÁS (2026-08-27/28 tanulsága): amikor két stream-feliratkozó futott
    egyszerre, a megbízás-napló 46%-a bájt-azonos duplikátum lett. A KERESKEDÉS
    helyes volt (a bróker egyszer hajtotta végre), de a naplóból számolt darabszámok
    és P/L-ek KÉTSZERESNEK látszottak — az IREN short 704 db helyett 1408.
    A már keletkezett hibás sorokat ezért beolvasáskor is kiszűrjük.

    dedup=None (alap): csak a DEDUP_NAPLOK-ra alkalmazzuk. True/False felülírja.
    """
    import pandas as pd
    path = os.path.join(LOG_DIR, fajlnev)
    if not os.path.exists(path):
        return pd.DataFrame()
    if dedup is None:
        dedup = fajlnev in DEDUP_NAPLOK
    try:
        df = pd.read_csv(path)
        if dedup and len(df):
            df = df.drop_duplicates().reset_index(drop=True)
        if "idopont" in df.columns:
            df["idopont"] = pd.to_datetime(df["idopont"], errors="coerce")
        return df
    except Exception:
        return pd.DataFrame()


def load_trades(ag):
    return load_log(f"trades_{ag}.csv")


def load_llm():
    return load_log("llm_valaszok.csv")


def load_equity():
    return load_log("equity.csv")


def load_errors():
    return load_log("hibak.csv")
