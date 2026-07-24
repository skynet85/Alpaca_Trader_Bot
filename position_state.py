# position_state.py
# Nyitott pozíciók kiegészítő állapotának perzisztálása (logs/pozicio_allapot.json).
#
# MIÉRT KELL: a trailing stophoz két olyan adat kell, amit az Alpaca NEM tárol:
#   - a belépéskori ATR (ehhez méri a trailing távolságot és az 1R-t)
#   - a belépés óta látott szélsőérték (long: csúcs, short: mélypont)
# Ezek a Streamlit újraindítását is túlélik, ezért fájlban tartjuk őket.

import json
import os

ALLAPOT_FAJL = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "logs", "pozicio_allapot.json")


def _betolt_mind():
    if not os.path.exists(ALLAPOT_FAJL):
        return {}
    try:
        with open(ALLAPOT_FAJL, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def _ment_mind(adat):
    os.makedirs(os.path.dirname(ALLAPOT_FAJL), exist_ok=True)
    try:
        with open(ALLAPOT_FAJL, "w", encoding="utf-8") as f:
            json.dump(adat, f, ensure_ascii=False, indent=2)
        return True
    except OSError:
        return False


def belepes_mentese(symbol, oldal, entry_price, entry_atr, stop):
    """Belépéskor rögzíti az állapotot. Az extrémum induláskor a belépési ár."""
    from datetime import datetime
    adat = _betolt_mind()
    adat[symbol] = {
        "oldal": oldal,                      # 'long' vagy 'short'
        "entry_price": float(entry_price),
        "entry_atr": float(entry_atr),
        "extremum": float(entry_price),
        "stop": float(stop) if stop is not None else None,
        "belepes_ido": datetime.now().isoformat(timespec="seconds"),
    }
    _ment_mind(adat)
    return adat[symbol]


def betolt(symbol):
    return _betolt_mind().get(symbol)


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


def stop_frissites(symbol, uj_stop):
    adat = _betolt_mind()
    if symbol in adat:
        adat[symbol]["stop"] = float(uj_stop)
        _ment_mind(adat)
    return adat.get(symbol)


def torol(symbol):
    """Egyetlen szimbólum állapotának törlése (pozíció zárásakor).
    True, ha volt mit törölni."""
    adat = _betolt_mind()
    if symbol in adat:
        del adat[symbol]
        _ment_mind(adat)
        return True
    return False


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
