# trade_stream.py
# WEBSOCKET TRADE_UPDATES STREAM — valós idejű megbízás-események.
#
# MIÉRT KELL: eddig pollingoltuk a pozíciókat. A beküldött megbízás viszont nem
# jelenik meg AZONNAL nyitott pozícióként, ezért kellett türelmi idő az állapot-
# takarításban, és ezért fordulhatott elő, hogy egy frissen nyitott pozíció
# állapota elveszett (nincs stop-kijelzés, nem működik a trailing).
#
# A stream ezt gyökerénél oldja meg: a bróker AZONNAL szól, ha egy megbízás
# teljesült, részteljesült, törlődött vagy elutasításra került.
#
# TERVEZÉSI ELV: háttérszálon fut, és SOHA nem áll meg hibára. Ha a kapcsolat
# megszakad, újracsatlakozik; ha a stream egyáltalán nem elérhető, a bot a
# régi (polling) úton működik tovább.

import threading
import time
from datetime import datetime

from config import ALPACA_API_KEY, ALPACA_SECRET_KEY
from trade_logger import _iras, log_error
import position_state as pstate
import notifications as notif

ESEMENY_FIELDS = ["idopont", "esemeny", "symbol", "oldal", "qty", "ar",
                  "pozicio_qty", "order_id", "megjegyzes"]

# Az utolsó N esemény memóriában, hogy a felület gyorsan meg tudja mutatni
_utolso_esemenyek = []
_lock = threading.Lock()
_stream = None
_szal = None
_allapot = {"fut": False, "csatlakozva": False, "utolso_hiba": "", "esemenyek": 0}


def allapot():
    """A stream aktuális állapota a felület számára."""
    with _lock:
        return dict(_allapot)


def utolso_esemenyek(n=20):
    with _lock:
        return list(_utolso_esemenyek[-n:])[::-1]


def _rogzit(sor):
    with _lock:
        _utolso_esemenyek.append(sor)
        del _utolso_esemenyek[:-200]          # memória-korlát
        _allapot["esemenyek"] += 1
    try:
        _iras("megbizas_esemenyek.csv", ESEMENY_FIELDS, sor)
    except Exception:
        pass


def _feldolgoz(adat):
    """Egy trade_update esemény feldolgozása."""
    o = getattr(adat, "order", None)
    esemeny = str(getattr(adat, "event", "")).lower().split(".")[-1]
    symbol = getattr(o, "symbol", "?") if o else "?"
    oldal = str(getattr(o, "side", "")).lower().split(".")[-1] if o else ""
    tipus = str(getattr(o, "order_type", "") or getattr(o, "type", "")).lower().split(".")[-1]

    sor = {
        "idopont": datetime.now().isoformat(timespec="seconds"),
        "esemeny": esemeny, "symbol": symbol, "oldal": oldal,
        "qty": getattr(adat, "qty", None) or "",
        "ar": getattr(adat, "price", None) or "",
        "pozicio_qty": getattr(adat, "position_qty", None) or "",
        "order_id": str(getattr(o, "id", "")) if o else "",
        "megjegyzes": tipus,
    }
    _rogzit(sor)

    # --- ÁLLAPOT-KARBANTARTÁS a valós eseményekből ---
    try:
        if esemeny == "fill":
            poz_qty = float(getattr(adat, "position_qty", 0) or 0)
            if poz_qty == 0:
                # A pozíció LEZÁRULT (stop, cél vagy kézi zárás teljesült)
                pstate.torol(symbol)
                notif.zaras(symbol, f"{tipus} teljesült")
            else:
                # BELÉPÉS teljesült — a tényleges fill-árral pontosítjuk az állapotot
                allap = pstate.betolt(symbol)
                ar = getattr(adat, "price", None)
                if allap and ar:
                    allap["entry_price"] = float(ar)
                    allap["extremum"] = float(ar)
                    pstate.belepes_mentese(symbol, allap["oldal"], float(ar),
                                           allap.get("entry_atr") or 0, allap.get("stop"))
        elif esemeny in ("canceled", "expired", "rejected"):
            if esemeny == "rejected":
                notif.hiba(symbol, f"megbízás elutasítva ({tipus})")
    except Exception as e:
        log_error(symbol, f"trade_stream feldolgozás: {e}")


def _futtat(paper=True):
    """A stream futtatása újracsatlakozással. Háttérszálon."""
    global _stream
    from alpaca.trading.stream import TradingStream

    varakozas = 2
    while _allapot["fut"]:
        try:
            _stream = TradingStream(api_key=ALPACA_API_KEY, secret_key=ALPACA_SECRET_KEY,
                                    paper=paper)

            async def kezelo(adat):
                _feldolgoz(adat)

            _stream.subscribe_trade_updates(kezelo)
            with _lock:
                _allapot["csatlakozva"] = True
                _allapot["utolso_hiba"] = ""
            _stream.run()                       # blokkol, amíg él a kapcsolat
        except Exception as e:
            with _lock:
                _allapot["csatlakozva"] = False
                _allapot["utolso_hiba"] = str(e)[:200]
        finally:
            with _lock:
                _allapot["csatlakozva"] = False
        if _allapot["fut"]:
            time.sleep(varakozas)
            varakozas = min(varakozas * 2, 60)   # exponenciális visszalépés


def indit(paper=True):
    """Stream indítása háttérszálon. Idempotens — kétszeri hívás nem indít kettőt."""
    global _szal
    with _lock:
        if _allapot["fut"]:
            return False
        _allapot["fut"] = True
    _szal = threading.Thread(target=_futtat, args=(paper,), daemon=True)
    _szal.start()
    return True


def leallit():
    global _stream
    with _lock:
        _allapot["fut"] = False
    try:
        if _stream is not None:
            _stream.stop()
    except Exception:
        pass
    return True
