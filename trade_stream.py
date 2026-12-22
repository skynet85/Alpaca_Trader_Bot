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
_epoch = 0                                    # újracsatlakozás-generáció (zombi-szál ellen)
_allapot = {"fut": False, "csatlakozva": False, "utolso_hiba": "", "esemenyek": 0,
            "utolso_esemeny_ido": ""}

# Terminális STREAM-események: ezeknél a megbízást 'kezeltnek' jelöljük, hogy a
# REST-rekonciláció ne írja be MÉG egyszer ugyanazt az eseményt.
TERMINALIS_ESEMENYEK = {"fill", "canceled", "expired", "rejected"}

# A stream ÉS a rekonciláció KÖZÖS nyilvántartása: mely order_id-k értek már el
# terminális állapotot (és lettek naplózva). Ez akadályozza meg a kettős rögzítést.
_kezelt = set()


def mar_kezelt(order_id):
    """True, ha ezt a megbízást a stream (vagy a rekonciláció) már lezártként rögzítette."""
    with _lock:
        return order_id in _kezelt


def megjelol_kezelt(order_id):
    """Megjelöli a megbízást lezártként — a stream és a rekonciláció is ezt hívja."""
    if not order_id:
        return
    with _lock:
        _kezelt.add(order_id)
        if len(_kezelt) > 6000:                 # memória-korlát: nyesés
            for k in list(_kezelt)[:len(_kezelt) - 3000]:
                _kezelt.discard(k)


def allapot():
    """A stream aktuális állapota a felület számára."""
    with _lock:
        return dict(_allapot)


def utolso_esemenyek(n=20):
    with _lock:
        return list(_utolso_esemenyek[-n:])[::-1]


# --- MEMÓRIÁBAN TARTOTT ESEMÉNYKULCSOK a duplikátumok ellen -----------------
# MIÉRT NEM ELÉG A FÁJL UTOLSÓ SORA (2026-08-27/28): a korábbi dedup a CSV utolsó
# sorát olvasta vissza. Két feliratkozó viszont VERSENYHELYZETBE kerül: mindkettő
# beolvassa az (akkor még régi) utolsó sort, mindkettő "nem duplikátum"-ot lát, és
# mindkettő ír. Eredmény: a napló 46%-a duplikátum lett két napon át. A kereskedés
# helyes volt (a bróker egyszer hajtotta végre), de a napló — amiből az elemzések
# készülnek — hazudott: minden darabszám kétszeresének látszott.
#
# MEGOLDÁS: az utolsó N esemény kulcsát MEMÓRIÁBAN tartjuk, EGYETLEN zár alatt.
# A kulcs az esemény azonossága (megbízás + esemény + időbélyeg + mennyiség), tehát
# a valódi, egymás utáni rész-teljesülések KÜLÖNBÖZŐ kulcsot kapnak és megmaradnak.
_latott_esemenyek = set()
_latott_sorrend = []
LATOTT_MAX = 4000


def _esemeny_kulcs(sor):
    return "|".join(str(sor.get(k, "")) for k in ESEMENY_FIELDS)


def _duplikatum(sor):
    """Láttuk-e MÁR pontosan ezt az eseményt? (True -> ne írjuk ki még egyszer.)

    A hívás egyben MEG IS JELÖLI az eseményt látottként — ezért a zár alatt
    atomikus: két szál/feliratkozó közül csak az első kapja a False-t.
    """
    kulcs = _esemeny_kulcs(sor)
    with _lock:
        if kulcs in _latott_esemenyek:
            return True
        _latott_esemenyek.add(kulcs)
        _latott_sorrend.append(kulcs)
        if len(_latott_sorrend) > LATOTT_MAX:          # memória-korlát: legrégebbiek nyesése
            for regi in _latott_sorrend[:LATOTT_MAX // 2]:
                _latott_esemenyek.discard(regi)
            del _latott_sorrend[:LATOTT_MAX // 2]

    # MÁSODIK VÉDVONAL — KÜLÖN FOLYAMATOK ellen (két app-példány, vagy app + runner).
    # A memóriabeli halmaz csak a SAJÁT folyamatot védi. A közös CSV utolsó sorainak
    # átnézése a másik folyamat írásait is elkapja. Nem az utolsó EGY sort nézzük
    # (az versenyhelyzetben átcsúszik), hanem az utolsó néhányat.
    return _fajlban_mar_szerepel(kulcs)


def _fajlban_mar_szerepel(kulcs, sorok_szama=40):
    """Szerepel-e a kulcs a közös CSV utolsó soraiban? (cross-process backstop)"""
    import os
    import csv as _csv
    import io as _io
    import trade_logger as _tl
    path = os.path.join(_tl.LOG_DIR, "megbizas_esemenyek.csv")   # futásidejű érték
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            vege = f.tell()
            if vege == 0:
                return False
            f.seek(max(0, vege - 16384))
            nyers = f.read().decode("utf-8", "ignore").splitlines()
    except OSError:
        return False
    for sor_szoveg in nyers[-sorok_szama:]:
        try:
            mezok = next(_csv.reader(_io.StringIO(sor_szoveg)))
        except Exception:
            continue
        if "|".join(mezok[:len(ESEMENY_FIELDS)]) == kulcs:
            return True
    return False


def _rogzit(sor):
    with _lock:
        _utolso_esemenyek.append(sor)
        del _utolso_esemenyek[:-200]          # memória-korlát
        _allapot["esemenyek"] += 1
        _allapot["utolso_esemeny_ido"] = sor.get("idopont", "")   # frissesség-mérő
    try:
        if not _duplikatum(sor):              # két feliratkozó ne írja kétszer ugyanazt
            _iras("megbizas_esemenyek.csv", ESEMENY_FIELDS, sor)
    except Exception:
        pass


# ══════════════════════════════════════════════════════════════════════════
# A STOP ÚJRAHORGONYZÁSA A TÉNYLEGES FILL-ÁRHOZ
# ══════════════════════════════════════════════════════════════════════════
# A MÉRT PROBLÉMA (2026-09-01-i elemzés, 51 élő belépés):
#   A stopot és a darabszámot a JEL-ÁRBÓL (gyertyazáró) számoljuk, és a bracket
#   megbízás ezzel a stoppal megy ki — MIELŐTT tudnánk, hol lesz a fill. Ha a fill
#   máshol történik, a TÉNYLEGES stop-távolság elcsúszik, és vele a valós kockázat:
#     51 belépésből 18-nál >25% eltérés, szórás 39%, szélsők −97% és +130%.
#     NVDA 2026-08-03: jel 202,26 -> fill 205,24, a stop maradt 199,97
#                      -> 2,29 helyett 5,27 távolság = 2,3x a tervezett kockázat.
#     SOXS 2026-08-07: jel 44,83 -> fill 42,92, a stop 42,86 -> 0,058 távolság,
#                      vagyis a pozíció gyakorlatilag azonnal kistoppolódik.
#
# A JAVÍTÁS MATEMATIKÁJA (ezért állítja vissza PONTOSAN az 1%-ot):
#   darabszám  = kockázat / (sl_atr * ATR)          <- a jel-árból számolva
#   új távolság = sl_atr * ATR                       <- a FILL-ártól mérve
#   darabszám * új távolság = kockázat               <- független attól, hol a fill
# Az ATR ugyanaz marad; csak a horgony költözik a jel-árról a fill-árra.
#
# MIÉRT ITT: a bróker-oldali stopot csak a fill ismeretében lehet helyre tenni, és
# a fill-ről a stream értesül elsőként. A tényleges módosítást viszont NEM itt
# végezzük — a stream nem ismeri a trading klienst. A hívó (app.py) regisztrál egy
# módosító függvényt; ha nincs regisztrálva, csak az állapotot frissítjük, és a
# `karbantart_stopokat` a következő körben úgyis a mentett stopra igazít.
_stop_modosito = None


def set_stop_modosito(fn):
    """A bróker-oldali stop módosítására szolgáló függvény regisztrálása.
    Aláírás: fn(symbol, uj_stop) -> (sikerult: bool, uzenet: str)"""
    global _stop_modosito
    _stop_modosito = fn


def _belepes_fill(symbol, allap, fill_ar):
    """Belépési fill feldolgozása: állapot pontosítása + stop újrahorgonyzása."""
    import execution as ex

    atr = allap.get("entry_atr") or 0
    sl_atr = allap.get("sl_atr")
    regi_stop = allap.get("stop")
    uj_stop = None
    if sl_atr:
        uj_stop = ex.ujrahorgonyzott_stop(fill_ar, allap.get("oldal"), atr, sl_atr=sl_atr)

    # Csak akkor nyúlunk hozzá, ha érdemben elcsúszott (a mikro-eltérés nem ér
    # egy megbízás-módosítást, és fölöslegesen terheli a brókert).
    erdemi = (uj_stop is not None and regi_stop
              and abs(uj_stop - float(regi_stop)) > 0.02 * (sl_atr * atr))

    pstate.belepes_mentese(symbol, allap["oldal"], fill_ar, atr,
                           uj_stop if erdemi else regi_stop,
                           sl_atr=sl_atr, jel_ar=allap.get("jel_ar"),
                           horgony="fill" if erdemi else allap.get("horgony", "jel"))

    if erdemi and _stop_modosito is not None:
        try:
            ok, uz = _stop_modosito(symbol, uj_stop)
            if not ok:
                log_error(symbol, f"stop újrahorgonyzása a fill-árhoz sikertelen "
                                  f"({regi_stop} -> {uj_stop:.4f}): {uz}")
        except Exception as e:
            log_error(symbol, f"stop újrahorgonyzása kivételt dobott: {e}")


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

    # A megbízás lezárult -> jelöljük 'kezeltnek', hogy a REST-rekonciláció
    # ne rögzítse MÉG egyszer ugyanezt az eseményt.
    if esemeny in TERMINALIS_ESEMENYEK and o is not None:
        megjelol_kezelt(str(getattr(o, "id", "") or ""))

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
                    _belepes_fill(symbol, allap, float(ar))
        elif esemeny in ("canceled", "expired", "rejected"):
            if esemeny == "rejected":
                notif.hiba(symbol, f"megbízás elutasítva ({tipus})")
    except Exception as e:
        log_error(symbol, f"trade_stream feldolgozás: {e}")


def _futtat(paper=True, epoch=0):
    """A stream futtatása újracsatlakozással. Háttérszálon.
    Az `epoch` egy generáció-jelző: ha egy kényszerített újraindítás (ujraindit)
    léptette az epochot, a régi — esetleg zombi — szál NEM éled újra."""
    global _stream
    from alpaca.trading.stream import TradingStream

    varakozas = 2
    while _allapot["fut"] and epoch == _epoch:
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
        if _allapot["fut"] and epoch == _epoch:
            time.sleep(varakozas)
            varakozas = min(varakozas * 2, 60)   # exponenciális visszalépés


def indit(paper=True):
    """Stream indítása háttérszálon. Idempotens — kétszeri hívás nem indít kettőt."""
    global _szal, _epoch
    with _lock:
        if _allapot["fut"]:
            return False
        _allapot["fut"] = True
        _epoch += 1
        ep = _epoch
    _szal = threading.Thread(target=_futtat, args=(paper, ep), daemon=True)
    _szal.start()
    return True


def ujraindit(paper=True):
    """KÉNYSZERÍTETT újracsatlakozás. A rekonciláció hívja, ha REST-ből olyan lezárt
    megbízást talált, amit a stream kihagyott (ez zombi-kapcsolatra utal): a websocket
    él, de nem szállít eseményt. Az epoch-léptetés miatt a régi szál nem indul újra."""
    leallit()
    time.sleep(0.5)
    return indit(paper=paper)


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
