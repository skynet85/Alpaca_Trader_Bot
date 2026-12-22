# eles_zar.py
# EGYPÉLDÁNYOS ÉLES-ZÁR — egyszerre csak EGY folyamat küldhet be megbízást.
#
# MIÉRT: a bot két úton futhat — a Streamlit-app (app.py) és a headless runner
# (runner.py). Mindkettő ugyanarra a számlára kereskedik. Ha az ütemezett runner
# élesben fut, és közben valaki az appban is bekapcsolja az éles végrehajtást,
# ugyanarra a jelre KÉT megbízás menne ki (kétszeres pozíció, kétszeres kockázat).
#
# MŰKÖDÉS: aki élesben kereskedik, rendszeresen frissíti a logs/eles_bot.lock
# fájlt (PID + forrás + időbélyeg). A másik fél indulás/kereskedés előtt megnézi:
# ha van FRISS, IDEGEN zár, nem kereskedik. Ha a zár gazdája leáll vagy elfagy,
# a zár MAX_KOR_MP (5 perc) után elavul, és a másik átveheti — egy halott folyamat tehát
# nem zárhatja ki tartósan a kereskedést.
#
# Ez a modul TISZTA (nincs benne bróker, hálózat vagy UI), ezért tesztelhető.

import json
import os
from datetime import datetime, timezone
from pathlib import Path

_FILE = Path(__file__).resolve().parent / "logs" / "eles_bot.lock"
# 300 mp: egy hosszú elemzési adag (LLM-hívásokkal) alatt se évüljön el a zár.
MAX_KOR_MP = 300          # ennél régebbi zár elavultnak számít


def _olvas():
    try:
        return json.loads(_FILE.read_text(encoding="utf-8"))
    except Exception:
        return None


def _kor_mp(adat, most=None):
    try:
        t = datetime.fromisoformat(adat["ido"])
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        most = most or datetime.now(timezone.utc)
        return (most - t).total_seconds()
    except Exception:
        return None


def masik_eles_bot(max_kor_mp=MAX_KOR_MP, sajat_pid=None, most=None):
    """Van-e MÁSIK, élesben kereskedő folyamat? Visszaad: a zár adatai (+ 'kor_mp')
    vagy None. A saját zár, az elavult zár és az olvashatatlan fájl -> None."""
    adat = _olvas()
    if not adat:
        return None
    if adat.get("pid") == (os.getpid() if sajat_pid is None else sajat_pid):
        return None
    kor = _kor_mp(adat, most)
    if kor is None or kor > max_kor_mp or kor < -max_kor_mp:
        return None
    adat["kor_mp"] = kor
    return adat


def frissit(forras, sajat_pid=None, most=None):
    """A saját zár kiírása/megújítása. Ha MÁSIK élő zár van, NEM írja felül,
    és False-t ad. Sosem dob kivételt (fájlhiba esetén True: nem tiltjuk le a
    kereskedést egy írási hiba miatt — a duplázás elleni védelem 'best effort')."""
    if masik_eles_bot(sajat_pid=sajat_pid, most=most):
        return False
    try:
        _FILE.parent.mkdir(parents=True, exist_ok=True)
        adat = {"pid": os.getpid() if sajat_pid is None else sajat_pid,
                "forras": forras,
                "ido": (most or datetime.now(timezone.utc)).isoformat()}
        tmp = _FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(adat), encoding="utf-8")
        tmp.replace(_FILE)
    except Exception:
        pass
    return True


def felold(sajat_pid=None):
    """A saját zár törlése (tiszta leálláskor). Idegen zárhoz nem nyúl."""
    try:
        adat = _olvas()
        if adat and adat.get("pid") == (os.getpid() if sajat_pid is None else sajat_pid):
            _FILE.unlink()
    except Exception:
        pass
