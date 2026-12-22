# position_state.py
# Nyitott pozíciók kiegészítő állapotának perzisztálása (logs/pozicio_allapot.json).
#
# MIÉRT KELL: a trailing stophoz két olyan adat kell, amit az Alpaca NEM tárol:
#   - a belépéskori ATR (ehhez méri a trailing távolságot és az 1R-t)
#   - a belépés óta látott szélsőérték (long: csúcs, short: mélypont)
# Ezek a Streamlit újraindítását is túlélik, ezért fájlban tartjuk őket.

import functools
import json
import os
import threading

ALLAPOT_FAJL = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "logs", "pozicio_allapot.json")


# ══════════════════════════════════════════════════════════════════════════
# „ZÁRÁS FOLYAMATBAN" JELÖLÉS
# ══════════════════════════════════════════════════════════════════════════
# A VALÓS HIBA (2026-09-04, éles futás, a bróker esemény-naplójából):
#
#   17:18:04  a záró rutin TÖRÖLTE mind a 6 bracket-lábat (AMD, DRAM, MRVL)
#             — kötelező lépés: a stop lefoglalja a darabokat, nélküle nem lehet zárni
#   17:18:05  a védelmi őr: „az AMD-nek nincs stopja!"  -> ÚJ STOP beküldve
#   17:18:06  ugyanez DRAM-ra
#   17:18:07  ugyanez MRVL-re
#   17:18:23  a záró rutin ezt a három új stopot is törölte, majd piaci zárás
#   17:18:24  DRAM: „VÉDTELEN POZÍCIÓ" hibariasztás — HAMIS
#
# Tizenkilenc másodpercen át a rendszer két komponense egymás ellen dolgozott.
# MINDKETTŐ HELYESEN MŰKÖDÖTT — csak nem tudtak egymásról.
#
# MIÉRT VESZÉLYES, hiába sikerült most a zárás: ha a zárás elakad (elutasítás,
# hálózati hiba, zárt piac), a visszatett stopok POZÍCIÓ NÉLKÜL maradnak a
# brókernél. A pozíció nélküli stop pedig nem véd, hanem NYIT: ha az ár eléri a
# szintet, keletkezik egy vadonatúj, stop és cél nélküli pozíció, amiről a rendszer
# nem is tud. Ezt 2026-08-18-án egyszer már megszenvedtük (PLTR).
#
# A MEGOLDÁS: a záró rutin megjelöli a szimbólumot, az őr pedig a jelölt
# szimbólumokat kihagyja — se stop-pótlás, se riasztás.
#
# FAIL-SAFE (ez a legfontosabb rész): a jelölés LEJÁR. Egy beragadt jelölés
# tartósan kikapcsolná a stop-védelmet — vagyis pont a legfontosabb őrt. Ezért a
# jelölés magától elévül, és utána a védelem magától visszaáll. Inkább legyen egy
# fölösleges stop-pótlás, mint egy csendben védtelenül maradt pozíció.
ZARAS_JELOLES_MP = 90          # ennyi ideig tart egy jelölés (utána magától elévül)
_zarodo = {}                   # symbol -> a jelölés ideje (monotonic)


def zaras_indul(symbol):
    """A zárás megkezdésekor hívandó — az őr innentől nem nyúl a szimbólumhoz."""
    import time as _t
    _zarodo[symbol] = _t.monotonic()
    return True


def zaras_vege(symbol):
    """A zárás befejeztével (sikeres VAGY sikertelen) hívandó — a védelem visszaáll.
    SIKERTELEN zárásnál is fel KELL oldani: ha a pozíció mégis nyitva maradt,
    attól kezdve újra kell rá a stop."""
    return _zarodo.pop(symbol, None) is not None


def zarodik(symbol, max_kor_mp=None):
    """Folyamatban van-e ÉPP a szimbólum zárása? (lejárt jelölés = nem)"""
    import time as _t
    t = _zarodo.get(symbol)
    if t is None:
        return False
    hatar = ZARAS_JELOLES_MP if max_kor_mp is None else max_kor_mp
    if (_t.monotonic() - t) > hatar:
        _zarodo.pop(symbol, None)      # elévült — a védelem visszaáll
        return False
    return True


def zarodo_szimbolumok():
    """A jelenleg záruló szimbólumok (a felület kijelzéséhez)."""
    return sorted(s for s in list(_zarodo) if zarodik(s))


# A főszál és a stream háttérszála EGYSZERRE módosíthatja a fájlt. Zár nélkül az egyik
# felülírná a másik változását, egy félig kiírt fájl olvasása pedig az ÖSSZES pozíció
# állapotát elveszítené. Ezért: folyamaton belüli zár + atomikus fájlcsere.
_allapot_zar = threading.RLock()


def _zarral(fn):
    @functools.wraps(fn)
    def burok(*a, **k):
        with _allapot_zar:
            return fn(*a, **k)
    return burok


@_zarral
def _betolt_mind():
    if not os.path.exists(ALLAPOT_FAJL):
        return {}
    try:
        with open(ALLAPOT_FAJL, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


@_zarral
def _ment_mind(adat):
    os.makedirs(os.path.dirname(ALLAPOT_FAJL), exist_ok=True)
    tmp = f"{ALLAPOT_FAJL}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(adat, f, ensure_ascii=False, indent=2)
        os.replace(tmp, ALLAPOT_FAJL)
        return True
    except OSError:
        return False


@_zarral
def belepes_mentese(symbol, oldal, entry_price, entry_atr, stop, sl_atr=None,
                    jel_ar=None, horgony=None):
    """Belépéskor rögzíti az állapotot. Az extrémum induláskor a belépési ár.

    `sl_atr`: a stop ATR-szorzója. AZÉRT KELL ELTENNI, mert a fill beérkezésekor
    ebből számoljuk újra a stopot a TÉNYLEGES fill-árhoz (lásd a `horgony` mezőt).
    `jel_ar`: az az ár, amiből a döntés született (gyertyazáró) — a drift utólagos
    kimérhetőségéhez.
    `horgony`: 'jel' (a stop még a jel-árhoz igazodik) vagy 'fill' (már a
    tényleges fill-árhoz igazítottuk). Auditálható nyom arról, megtörtént-e
    az újrahorgonyzás.
    """
    from datetime import datetime
    adat = _betolt_mind()
    regi = adat.get(symbol) or {}
    adat[symbol] = {
        "oldal": oldal,                      # 'long' vagy 'short'
        "entry_price": float(entry_price),
        "entry_atr": float(entry_atr),
        "extremum": float(entry_price),
        "stop": float(stop) if stop is not None else None,
        "sl_atr": float(sl_atr) if sl_atr is not None else regi.get("sl_atr"),
        "jel_ar": float(jel_ar) if jel_ar is not None else regi.get("jel_ar"),
        "horgony": horgony or regi.get("horgony") or "jel",
        "belepes_ido": datetime.now().isoformat(timespec="seconds"),
    }
    _ment_mind(adat)
    return adat[symbol]


def betolt(symbol):
    return _betolt_mind().get(symbol)


@_zarral
def extremum_frissites(symbol, ar):
    """Frissíti a belépés óta látott szélsőértéket. Visszaadja a friss állapotot."""
    adat = _betolt_mind()
    allapot = adat.get(symbol)
    if not allapot:
        return None
    ar = float(ar)
    if allapot.get("oldal") == "long":
        allapot["extremum"] = max(allapot.get("extremum", ar), ar)
    else:
        allapot["extremum"] = min(allapot.get("extremum", ar), ar)
    adat[symbol] = allapot
    _ment_mind(adat)
    return allapot


@_zarral
def stop_frissites(symbol, uj_stop):
    adat = _betolt_mind()
    if symbol in adat:
        adat[symbol]["stop"] = float(uj_stop)
        _ment_mind(adat)
    return adat.get(symbol)


@_zarral
def torol(symbol):
    """Egyetlen szimbólum állapotának törlése (pozíció zárásakor).
    True, ha volt mit törölni."""
    adat = _betolt_mind()
    if symbol in adat:
        del adat[symbol]
        _ment_mind(adat)
        return True
    return False


@_zarral
def tisztitas(nyitott_symbolok, turelmi_ido_mp=180):
    """
    Lezárt pozíciók állapotának törlése.

    TÜRELMI IDŐ: a frissen beküldött megbízás nem jelenik meg azonnal nyitott
    pozícióként az Alpacánál (kitöltési késés). Ha rögtön takarítanánk, kitörölnénk
    az imént mentett állapotot — amivel elveszne a belépési ATR, és a TRAILING STOP
    sem működne többé azon a pozíción. Ezért a friss bejegyzéseket megtartjuk.
    """
    from datetime import datetime, timedelta
    adat = _betolt_mind()
    hatar = datetime.now() - timedelta(seconds=turelmi_ido_mp)

    torlendo = []
    for s, allapot in adat.items():
        if s in nyitott_symbolok:
            continue
        ido = allapot.get("belepes_ido")
        if ido:
            try:
                if datetime.fromisoformat(ido) > hatar:
                    continue      # friss bejegyzés — még nem takarítunk
            except (ValueError, TypeError):
                pass
        torlendo.append(s)

    for s in torlendo:
        del adat[s]
    if torlendo:
        _ment_mind(adat)
    return torlendo
