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


def log_error(symbol, hiba):
    return _iras("hibak.csv", HIBA_FIELDS, {
        "idopont": _now(), "symbol": symbol, "hiba": str(hiba),
    })


# ----------------------------------------------------------------------
# BETÖLTŐK a dashboardhoz
# ----------------------------------------------------------------------
def load_log(fajlnev):
    """CSV betöltése DataFrame-ként; üres DataFrame, ha még nincs napló."""
    import pandas as pd
    path = os.path.join(LOG_DIR, fajlnev)
    if not os.path.exists(path):
        return pd.DataFrame()
    try:
        df = pd.read_csv(path)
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
