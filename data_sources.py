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

from config import FRED_API_KEY, FINNHUB_API_KEY

FRED_BASE = "https://api.stlouisfed.org/fred/series/observations"
FINNHUB_BASE = "https://finnhub.io/api/v1"
TIMEOUT = 10

# --- Egyszerű memória-cache (kulcs -> (lejarat_ts, adat)) a rate limit védelmére ---
_cache = {}

# --- UTOLSÓ SIKERES ÉRTÉKEK (a cache TTL-jét TÚLÉLVE) ---
# MIÉRT: adatkiesés esetén a lejárt cache már nem segít, pedig a tegnapi VIX sokkal
# jobb becslés, mint a "semleges 1,0" feltételezés. Külső átolvasás hívta fel rá a
# figyelmet: az adatkiesés és a piaci stressz EGYÜTT JÁR, tehát pont a rossz
# pillanatban veszítenénk el a féket.
_utolso_jo = {}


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
                ertek = float(megfigyeles["value"])
                _utolso_jo[series_id] = ertek     # megőrizzük a cache TTL-en túl is
                return ertek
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

    # ══ FAIL-CLOSED: a KOCKÁZATI ŐR nem nyílhat ki adatkiesésre ══
    # Korábban vix=None esetén a szorzó 1,0 volt (semleges). Ez visszafelé sült el:
    # az adatkiesés és a piaci stressz együtt jár, tehát a fék pont akkor engedett
    # volna el, amikor a legnagyobb szükség lenne rá.
    # ÚJ SORREND:  friss adat  ->  utolsó ismert érték  ->  felezett szorzó.
    #
    # KIVÉTEL: ha nincs FRED kulcs beállítva, az őr TUDATOSAN kikapcsolt — ilyenkor
    # nem büntetünk, mert nem adatkiesésről, hanem konfigurációs döntésről van szó.
    friss = vix is not None
    forras = "friss"
    if not friss and FRED_API_KEY:
        vix = _utolso_jo.get("VIXCLS")
        forras = "utolsó ismert" if vix is not None else "nincs"

    if vix is None:
        if FRED_API_KEY:
            # kulcs VAN, de adat NINCS -> fail-closed: felezett kockázat
            return {
                "vix": None, "hozamgorbe": hozamgorbe, "dgs10": dgs10, "dgs2": dgs2,
                "rezsim": "ADATHIÁNY (óvatos mód)", "kockazat_szorzo": 0.5,
                "figyelmeztetes": ("A VIX nem elérhető. Mivel az adatkiesés és a piaci "
                                   "stressz gyakran együtt jár, a kockázatot FELEZZÜK "
                                   "(fail-closed), nem futunk teljes mérettel."),
                "elerheto": False, "friss": False, "forras": "nincs",
            }
        rezsim, szorzo = "ISMERETLEN (nincs FRED kulcs)", 1.0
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
    if not friss and vix is not None:
        figyelmeztetes = (f"A VIX friss értéke nem jött le — az UTOLSÓ ISMERT ({vix:.1f}) "
                          f"alapján méretezünk. " + figyelmeztetes).strip()

    # KÉSLELTETÉS (külső átolvasás 6. pontja): a FRED VIXCLS sorozat NAPI ZÁRÓ adat,
    # tehát jellemzően az ELŐZŐ napi értéket adja. Egy napon belüli VIX-ugrást
    # (pl. 22 -> 34) ez az őr CSAK MÁSNAP lát meg. Ezt tudatosan vállaljuk, de
    # jelezzük, hogy ne számoljunk vele úgy, mintha aznapi lenne.
    return {
        "vix": vix, "hozamgorbe": hozamgorbe, "dgs10": dgs10, "dgs2": dgs2,
        "rezsim": rezsim, "kockazat_szorzo": szorzo, "figyelmeztetes": figyelmeztetes,
        "elerheto": vix is not None,
        "friss": friss, "forras": forras,
        "kesleltetes": "napi záró adat — jellemzően az előző napi VIX",
    }


# ----------------------------------------------------------------------
# FINNHUB — EARNINGS NAPTÁR (esemény-blackout alapja)
# ----------------------------------------------------------------------
def earnings_allapottal(symbol, napok_elore=30, napok_vissza=0):
    """Earnings-dátumok ÉS az adat megbízhatósága: (datumok, allapot).

    MIÉRT KELL A KÜLÖN ÁLLAPOT (külső átolvasás 5. pontja): az `earnings_datumok`
    üres listát ad vissza akkor is, ha NINCS esemény, és akkor is, ha az adatot NEM
    SIKERÜLT lekérni. A hívó ezt nem tudta megkülönböztetni, ezért adathiba esetén a
    blackout némán kikapcsolt — és a bot vakon beléphetett egy gyorsjelentés elé.
    Egy earnings-gap átlövi a 2×ATR stopot: a tervezett 1% kockázatból 3-5% is lehet.

    allapot:
      'ok'          — sikeres lekérés (a lista lehet üres is: tényleg nincs esemény)
      'nincs_kulcs' — nincs Finnhub kulcs: az őr TUDATOSAN kikapcsolt (nem hiba)
      'hiba'        — van kulcs, de az adat nem jött le -> a hívó legyen ÓVATOS
    """
    if not FINNHUB_API_KEY:
        return [], "nincs_kulcs"
    tol = (datetime.now() - timedelta(days=napok_vissza)).strftime("%Y-%m-%d")
    ig = (datetime.now() + timedelta(days=napok_elore)).strftime("%Y-%m-%d")
    adat = _get_json(f"{FINNHUB_BASE}/calendar/earnings", {
        "from": tol, "to": ig, "symbol": symbol, "token": FINNHUB_API_KEY,
    }, cache_kulcs=f"earn_{symbol}_{tol}_{ig}", ttl=12 * 3600)
    if adat is None:
        return [], "hiba"                     # hálózati/limit hiba
    if "earningsCalendar" not in adat:
        return [], "hiba"                     # váratlan válaszformátum
    datumok = []
    for e in adat["earningsCalendar"]:
        try:
            datumok.append(datetime.strptime(e["date"], "%Y-%m-%d"))
        except (KeyError, ValueError, TypeError):
            continue
    return sorted(datumok), "ok"


def earnings_blackout_dontes(symbol, ts, ora_elotte=24, ora_utana=12):
    """FAIL-CLOSED earnings-döntés: (tiltva, indok).

    - sikeres lekérés  -> a dátumok döntenek (a megszokott blackout)
    - nincs kulcs      -> nem tiltunk (az őr tudatosan kikapcsolt)
    - lekérési HIBA    -> TILTUNK, mert nem tudjuk, van-e ma gyorsjelentés

    Elv: kontextusnál fail-open, ŐRNÉL fail-closed.
    """
    tiltva, indok = _egy_termek_blackout(symbol, ts, ora_elotte, ora_utana)
    if tiltva:
        return tiltva, indok

    # ALAPTERMÉK ÖRÖKLÉS (2026-12-17, MUU): a tőkeáttételes / inverz egyedi
    # részvényes ETF-nek nincs saját gyorsjelentése, de az alaptermékéé ugyanúgy
    # átlövi a stopját (2× mozgással). A MU tiltva volt, a MUU nem -> −$309.
    alap = _alaptermek(symbol)
    if alap:
        t2, i2 = _egy_termek_blackout(alap, ts, ora_elotte, ora_utana)
        if t2:
            return True, f"{i2} — alaptermék: {alap}"
    return tiltva, indok


def _alaptermek(symbol):
    """Az ETF alapterméke, ha egyedi RÉSZVÉNY (indexre/kriptóra nincs earnings)."""
    try:
        from assets import ALAPTERMEK, INDEX_ALAPTERMEKEK
    except ImportError:
        return None
    alap = ALAPTERMEK.get(symbol)
    if not alap or alap == symbol or "/" in alap or alap in INDEX_ALAPTERMEKEK:
        return None
    return alap


def _egy_termek_blackout(symbol, ts, ora_elotte, ora_utana):
    from strategy import blackout_aktiv
    datumok, allapot = earnings_allapottal(symbol)
    if allapot == "hiba":
        return True, ("earnings-adat nem elérhető — óvatosságból nem lépünk be "
                      "(fail-closed)")
    if allapot == "nincs_kulcs":
        return False, ""
    return blackout_aktiv(ts, datumok, ora_elotte, ora_utana)


def earnings_datumok(symbol, napok_elore=30, napok_vissza=0):
    """
    A megadott termék earnings-dátumai datetime listaként.
    Kulcs/adat hiányában ÜRES lista.

    FIGYELEM: ez a függvény NEM különbözteti meg a "nincs esemény" és az "adat nem
    érhető el" esetet. Kockázati döntéshez használd az `earnings_blackout_dontes`-t
    vagy az `earnings_allapottal`-t.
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
