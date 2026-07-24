# data_sources.py
# INGYENES külső adatréteg az LLM-ügynökök és a kockázatkezelés támogatására:
#   - FRED (St. Louis Fed): makró-rezsim (hozamgörbe, VIX) → kockázati szorzó
#   - Finnhub: earnings-naptár (esemény-blackout) + hír-szentiment
#
# TERVEZÉSI ELV: minden hívás "graceful degradation" — ha nincs API-kulcs, lejár
# a limit, vagy hálózati hiba van, a függvény ÜRES/semleges eredményt ad vissza,
# és a bot fut tovább. Külső adat SOHA nem állíthatja meg a kereskedést hibával.

import time
from datetime import datetime, timedelta

import requests

import os
FRED_API_KEY = os.getenv("FRED_API_KEY", "")
FINNHUB_API_KEY = os.getenv("FINNHUB_API_KEY", "")

FRED_BASE = "https://api.stlouisfed.org/fred/series/observations"
FINNHUB_BASE = "https://finnhub.io/api/v1"
TIMEOUT = 10

# --- Egyszerű memória-cache (kulcs -> (lejarat_ts, adat)) a rate limit védelmére ---
_cache = {}


def _cache_get(kulcs):
    bejegyzes = _cache.get(kulcs)
    if bejegyzes and bejegyzes[0] > time.time():
        return bejegyzes[1]
    return None


def _cache_set(kulcs, adat, ttl):
    _cache[kulcs] = (time.time() + ttl, adat)
    return adat


def _get_json(url, params, cache_kulcs=None, ttl=3600):
    """Védett HTTP GET: cache + hibatűrés. Hiba esetén None."""
    if cache_kulcs:
        gyorsitott = _cache_get(cache_kulcs)
        if gyorsitott is not None:
            return gyorsitott
    try:
        r = requests.get(url, params=params, timeout=TIMEOUT)
        if r.status_code != 200:
            return None
        adat = r.json()
    except Exception:
        return None
    if cache_kulcs:
        _cache_set(cache_kulcs, adat, ttl)
    return adat


# ----------------------------------------------------------------------
# FRED — MAKRÓ REZSIM
# ----------------------------------------------------------------------
def fred_utolso_ertek(series_id, napok=90):
    """Egy FRED idősor utolsó érvényes értéke. None, ha nincs kulcs/adat."""
    if not FRED_API_KEY:
        return None
    start = (datetime.now() - timedelta(days=napok)).strftime("%Y-%m-%d")
    adat = _get_json(FRED_BASE, {
        "series_id": series_id, "api_key": FRED_API_KEY, "file_type": "json",
        "observation_start": start, "sort_order": "desc", "limit": 10,
    }, cache_kulcs=f"fred_{series_id}", ttl=6 * 3600)
    if not adat or "observations" not in adat:
        return None
    for megfigyeles in adat["observations"]:
        if megfigyeles.get("value") not in (".", "", None):
            try:
                return float(megfigyeles["value"])
            except ValueError:
                continue
    return None


def macro_rezsim():
    """
    Piaci rezsim a makró-adatokból. Mindig ÉRTELMES dict-et ad vissza,
    adat hiányában semleges ('ISMERETLEN', szorzó 1.0) értékekkel.

    kockazat_szorzo: ezzel szorozd a pozíciónkénti kockázatot —
      nyugodt/normál piac = 1.0, stresszes = 0.5, pánik = 0.0 (ne nyiss újat).
    """
    vix = fred_utolso_ertek("VIXCLS")
    dgs10 = fred_utolso_ertek("DGS10")
    dgs2 = fred_utolso_ertek("DGS2")
    hozamgorbe = (dgs10 - dgs2) if (dgs10 is not None and dgs2 is not None) else None

    if vix is None:
        rezsim, szorzo = "ISMERETLEN", 1.0
    elif vix < 15:
        rezsim, szorzo = "NYUGODT", 1.0
    elif vix < 25:
        rezsim, szorzo = "NORMÁL", 1.0
    elif vix < 35:
        rezsim, szorzo = "STRESSZES", 0.5
    else:
        rezsim, szorzo = "PÁNIK", 0.0

    figyelmeztetes = ""
    if hozamgorbe is not None and hozamgorbe < 0:
        figyelmeztetes = "Invertált hozamgörbe (10Y-2Y < 0) — történelmileg recessziós jelzés."

    return {
        "vix": vix, "hozamgorbe": hozamgorbe, "dgs10": dgs10, "dgs2": dgs2,
        "rezsim": rezsim, "kockazat_szorzo": szorzo, "figyelmeztetes": figyelmeztetes,
        "elerheto": vix is not None,
    }


# ----------------------------------------------------------------------
# FINNHUB — EARNINGS NAPTÁR (esemény-blackout alapja)
# ----------------------------------------------------------------------
def earnings_datumok(symbol, napok_elore=30, napok_vissza=0):
    """
    A megadott termék earnings-dátumai datetime listaként.
    Kulcs/adat hiányában ÜRES lista (a blackout ilyenkor egyszerűen nem aktiválódik).
    """
    if not FINNHUB_API_KEY:
        return []
    tol = (datetime.now() - timedelta(days=napok_vissza)).strftime("%Y-%m-%d")
    ig = (datetime.now() + timedelta(days=napok_elore)).strftime("%Y-%m-%d")
    adat = _get_json(f"{FINNHUB_BASE}/calendar/earnings", {
        "from": tol, "to": ig, "symbol": symbol, "token": FINNHUB_API_KEY,
    }, cache_kulcs=f"earn_{symbol}_{tol}_{ig}", ttl=12 * 3600)
    if not adat or "earningsCalendar" not in adat:
        return []
    datumok = []
    for e in adat["earningsCalendar"]:
        try:
            datumok.append(datetime.strptime(e["date"], "%Y-%m-%d"))
        except (KeyError, ValueError, TypeError):
            continue
    return sorted(datumok)


# ----------------------------------------------------------------------
# FINNHUB — HÍR-SZENTIMENT (a fundamentális ügynök strukturált bemenete)
# ----------------------------------------------------------------------
def hir_szentiment(symbol):
    """
    Strukturált szentiment nyers headline helyett — ezt sokkal jobban tudja
    értelmezni az LLM. Adat hiányában {'elerheto': False}.
    """
    if not FINNHUB_API_KEY:
        return {"elerheto": False}
    adat = _get_json(f"{FINNHUB_BASE}/news-sentiment", {
        "symbol": symbol, "token": FINNHUB_API_KEY,
    }, cache_kulcs=f"sent_{symbol}", ttl=3600)
    if not adat or "sentiment" not in adat:
        return {"elerheto": False}
    s = adat.get("sentiment") or {}
    return {
        "elerheto": True,
        "bullish_pct": s.get("bullishPercent"),
        "bearish_pct": s.get("bearishPercent"),
        "cegen_beluli_buzz": (adat.get("buzz") or {}).get("buzz"),
        "cikkszam_hetente": (adat.get("buzz") or {}).get("articlesInLastWeek"),
        "szektor_atlag": adat.get("sectorAverageBullishPercent"),
    }


def szentiment_szoveg(symbol):
    """A szentiment emberi/LLM-olvasható összefoglalója a promptba."""
    s = hir_szentiment(symbol)
    if not s.get("elerheto"):
        return ""
    reszek = []
    if s.get("bullish_pct") is not None:
        reszek.append(f"bullish: {s['bullish_pct']:.0%}")
    if s.get("bearish_pct") is not None:
        reszek.append(f"bearish: {s['bearish_pct']:.0%}")
    if s.get("szektor_atlag") is not None:
        reszek.append(f"szektor-átlag bullish: {s['szektor_atlag']:.0%}")
    if s.get("cikkszam_hetente") is not None:
        reszek.append(f"cikkek/hét: {s['cikkszam_hetente']}")
    return ("Strukturált hír-szentiment — " + ", ".join(reszek)) if reszek else ""
