# rekonciliacio.py
# REST-ALAPÚ MEGBÍZÁS-REKONCILIÁCIÓ — a trade_updates websocket-stream biztonsági hálója.
#
# MIÉRT KELL: a stream újracsatlakozik, HA a kapcsolat kivételt dob. De egy "zombi"
# (félig nyitott) websocketnél a run() csak blokkol — nincs kivétel, mégsem érkezik
# több esemény. Ekkor a KILÉPÉSEK (stop/cél teljesülése) kimaradnak a naplóból ÉS az
# értesítésből, pedig a pozíció valójában lezárult.
#   Valós eset (2026-07-28): egy NVDA-short stopja így NEM került a
#   megbizas_esemenyek.csv-be — a belépés 16:18-kor rögzült, majd a napló megállt,
#   miközben a fő ciklus (equity/heartbeat) végig futott. A stream lehalt, a REST nem.
#
# EZ A MODUL a websockettől FÜGGETLENÜL, REST-en (get_orders) periodikusan
# ellenőrzi a lezárt megbízásokat, és pótolja, amit a stream kihagyott:
#   - beírja a megbizas_esemenyek.csv-be (a stream-mel AZONOS formátumban),
#   - lezárásnál törli a pozíció-állapotot és értesít (Telegram/e-mail),
#   - ha kihagyott eseményt talált, KÉNYSZERÍTI a stream újracsatlakozását.
#
# ELV: soha nem állítja meg a kereskedést. Minden hívása hiba-izolált, és be van
# építve egy throttle (alap 45 mp), hogy a gyors ciklusból hívható legyen.

import os
import csv
import time
import threading
from datetime import datetime, timezone, timedelta

from trade_logger import log_error, LOG_DIR
from trade_stream import _rogzit, mar_kezelt, megjelol_kezelt
import trade_stream as tstream
import position_state as pstate
import notifications as notif

# REST order-STÁTUSZOK, amik terminálisnak számítanak. FIGYELEM: ezek NEM a stream
# eseménynevei ("fill"), hanem a get_orders által adott állapotok ("filled").
TERMINALIS_STATUSZOK = {"filled", "canceled", "expired", "rejected"}

_lock = threading.Lock()
_utolso_mono = 0.0
_seed_kesz = False
_allapot = {"utolso_futas": "", "potolt_ossz": 0, "stream_ujrainditas": 0}


def allapot():
    """A rekonciláció állapota a felület/naplózás számára."""
    with _lock:
        return dict(_allapot)


def _seed_a_naplobol():
    """Első futáskor: a MÁR naplózott terminális megbízások order_id-jait 'kezeltnek'
    jelöljük. Így a stream által korábban (akár előző futásban) rögzített eseményeket
    a rekonciláció nem írja be MÉG egyszer."""
    global _seed_kesz
    if _seed_kesz:
        return
    _seed_kesz = True
    path = os.path.join(LOG_DIR, "megbizas_esemenyek.csv")
    try:
        with open(path, newline="", encoding="utf-8") as f:
            for sor in csv.DictReader(f):
                if str(sor.get("esemeny", "")).lower() in TERMINALIS_STATUSZOK | {"fill"}:
                    oid = (sor.get("order_id") or "").strip()
                    if oid:
                        megjelol_kezelt(oid)
    except OSError:
        pass


def _potol(o, statusz, nyitott):
    """Egy, a stream által KIHAGYOTT terminális megbízás pótlása:
    napló + pozíció-állapot + értesítés."""
    symbol = getattr(o, "symbol", "?") or "?"
    oldal = str(getattr(o, "side", "")).lower().split(".")[-1]
    tipus = str(getattr(o, "order_type", "") or getattr(o, "type", "")).lower().split(".")[-1]
    qty = getattr(o, "filled_qty", None) or getattr(o, "qty", None) or ""
    ar = getattr(o, "filled_avg_price", None) or ""

    # 1) NAPLÓ — a stream-mel azonos sémában, de megjelölve, hogy REST-ből pótoltuk
    _rogzit({
        "idopont": datetime.now().isoformat(timespec="seconds"),
        "esemeny": statusz, "symbol": symbol, "oldal": oldal,
        "qty": qty, "ar": ar, "pozicio_qty": "",
        "order_id": str(getattr(o, "id", "") or ""),
        "megjegyzes": f"{tipus}·REST-rekonciláció",
    })

    # 2) ÁLLAPOT + ÉRTESÍTÉS
    try:
        if statusz == "filled" and symbol not in (nyitott or {}):
            # a pozíció már nincs nyitva -> ez a fill egy ZÁRÁS volt (stop/cél/kézi)
            pstate.torol(symbol)
            notif.zaras(symbol, f"{tipus} teljesült (rekonciláció)")
        elif statusz == "rejected":
            notif.hiba(symbol, f"megbízás elutasítva ({tipus}) — rekonciláció")
    except Exception as e:
        log_error(symbol, f"rekonciliáció állapot: {e}")


def ellenoriz(trading, nyitott, paper=True, ora_vissza=6, min_kozott_mp=45):
    """A stream biztonsági hálója — hívd a gyors (pozíció-karbantartó) ciklusból.

    trading : Alpaca TradingClient
    nyitott : {symbol: position}  a FRISS pozíciólistából (a zárás-detektáláshoz)
    Visszaad: a pótolt (stream által kihagyott) események száma. 0, ha nincs, vagy
              ha a throttle miatt most kihagytuk a futást.
    """
    global _utolso_mono
    now = time.monotonic()
    if now - _utolso_mono < min_kozott_mp:
        return 0                                  # throttle: nem minden gyors körben
    _utolso_mono = now
    _seed_a_naplobol()

    try:
        from alpaca.trading.requests import GetOrdersRequest
        from alpaca.trading.enums import QueryOrderStatus
        after = datetime.now(timezone.utc) - timedelta(hours=ora_vissza)
        rendelesek = trading.get_orders(filter=GetOrdersRequest(
            status=QueryOrderStatus.CLOSED, after=after, limit=500, nested=True))
    except Exception as e:
        log_error("REKONCILIACIO", f"get_orders: {e}")
        return 0

    potolt = 0
    for o in (rendelesek or []):
        # a bracket gyerek-lábai (stop/cél) a szülő 'legs' listájában jönnek
        for x in [o] + list(getattr(o, "legs", None) or []):
            oid = str(getattr(x, "id", "") or "")
            statusz = str(getattr(x, "status", "")).lower().split(".")[-1]
            if not oid or statusz not in TERMINALIS_STATUSZOK:
                continue
            if mar_kezelt(oid):
                continue                          # a stream (vagy korábbi kör) már rögzítette
            _potol(x, statusz, nyitott)           # KIHAGYOTT esemény -> pótlás
            megjelol_kezelt(oid)
            potolt += 1

    with _lock:
        _allapot["utolso_futas"] = datetime.now().isoformat(timespec="seconds")
        if potolt:
            _allapot["potolt_ossz"] += potolt

    if potolt:
        # Ha REST-ből kellett pótolni, a stream bizonyítottan nem szállít -> újracsatlakozás
        try:
            if tstream.ujraindit(paper=paper):
                with _lock:
                    _allapot["stream_ujrainditas"] += 1
        except Exception as e:
            log_error("REKONCILIACIO", f"stream újraindítás: {e}")

    return potolt
