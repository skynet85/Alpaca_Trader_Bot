# heartbeat.py
# SZÍVDOBBANÁS — a bot minden cikluskor ide írja, hogy "élek".
#
# MIÉRT: a watchdog egy KÜLÖN folyamat, ami ezt a fájlt figyeli. Ha a bot
# összeomlik, elfagy, vagy megszakad az adatfolyam, a fájl "elavul", és a
# watchdog riaszt — akkor is, ha maga a bot már nem fut. Ez a felügyelet nélküli
# kereskedés legfontosabb védelme: nem a stratégia bukik meg, hanem a FUTÁS,
# és arról tudni kell (emlékezz a TSLA-ra, ami átragadt éjszakára, mert nem futott bot).
#
# Az írás ATOMIKUS (tmp fájl + csere), hogy a watchdog sose olvasson fél fájlt.

import json
import os
from datetime import datetime, timezone
from pathlib import Path

_FILE = Path(__file__).resolve().parent / "logs" / "heartbeat.json"


def ir(ciklus=None, portfolio_ertek=None, nyitott_poziciok=None,
       broker_ok=True, piac_nyitva=None, statusz="fut"):
    """Egy szívdobbanás kiírása. Sosem dob kivételt (a naplózás nem állíthatja
    meg a kereskedést)."""
    try:
        _FILE.parent.mkdir(parents=True, exist_ok=True)
        adat = {
            "ido": datetime.now(timezone.utc).isoformat(),
            "ciklus": ciklus,
            "portfolio_ertek": portfolio_ertek,
            "nyitott_poziciok": nyitott_poziciok,
            "broker_ok": bool(broker_ok),
            "piac_nyitva": piac_nyitva,
            "statusz": statusz,             # 'fut' | 'leáll'
            "pid": os.getpid(),
        }
        tmp = _FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(adat), encoding="utf-8")
        tmp.replace(_FILE)                  # atomikus csere
    except Exception:
        pass


def olvas():
    """A legutóbbi szívdobbanás, vagy None ha nincs/olvashatatlan."""
    try:
        return json.loads(_FILE.read_text(encoding="utf-8"))
    except Exception:
        return None


def kor_masodperc():
    """Hány másodperce volt az utolsó szívdobbanás? None, ha nincs fájl."""
    adat = olvas()
    if not adat or "ido" not in adat:
        return None
    try:
        t = datetime.fromisoformat(adat["ido"])
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - t).total_seconds()
    except Exception:
        return None
