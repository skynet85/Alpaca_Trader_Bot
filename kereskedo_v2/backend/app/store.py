"""
store.py — perzisztencia SQLite-ban.

A v1 CSV-naplói (trades_A.csv, equity.csv…) nehezen kérdezhetők és versenyhelyzet-
érzékenyek. Itt egy egyszerű SQLite-adatbázis tartja a döntéseket, a lezárt
ügyleteket és az equity-görbét — egyetlen fájlban, tranzakcionálisan.

Szándékosan minimalista: nincs ORM, csak három tábla és pár függvény. A cél a
lekérdezhető történet (a frontend „ügyletek" és „equity" nézeteihez), nem egy
teljes adatbázis-réteg.
"""

import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

# Az adatbázis helye env-ből felülírható (KERESKEDO_DB). Alapból a backend
# mappájában. Hálózati/áthidalt fájlrendszeren a SQLite locking hibázhat —
# ilyenkor állítsd egy helyi lemezes útvonalra.
_DB = Path(os.getenv("KERESKEDO_DB",
                     str(Path(__file__).resolve().parent.parent / "kereskedo.db")))
_lock = threading.Lock()


def _kapcsolat() -> sqlite3.Connection:
    con = sqlite3.connect(_DB, check_same_thread=False)
    con.row_factory = sqlite3.Row
    return con


def init() -> None:
    with _lock, _kapcsolat() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS dontesek (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ido TEXT, symbol TEXT, irany TEXT, pont INTEGER, max_pont INTEGER,
            ar REAL, stop REAL, cel REAL, vegrehajtva INTEGER, megjegyzes TEXT
        );
        CREATE TABLE IF NOT EXISTS ugyletek (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ido TEXT, symbol TEXT, qty REAL, belepes_ar REAL, kilepes_ar REAL,
            pl REAL, ok TEXT
        );
        CREATE TABLE IF NOT EXISTS equity (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ido TEXT, portfolio_ertek REAL, napi_pl REAL
        );
        """)


def dontes(symbol, irany, pont, max_pont, ar, stop, cel, vegrehajtva, megjegyzes) -> None:
    with _lock, _kapcsolat() as con:
        con.execute(
            "INSERT INTO dontesek (ido,symbol,irany,pont,max_pont,ar,stop,cel,vegrehajtva,megjegyzes)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (_most(), symbol, irany, int(pont or 0), int(max_pont or 0),
             ar, stop, cel, 1 if vegrehajtva else 0, megjegyzes))


def ugylet(symbol, qty, belepes_ar, kilepes_ar, pl, ok) -> None:
    with _lock, _kapcsolat() as con:
        con.execute(
            "INSERT INTO ugyletek (ido,symbol,qty,belepes_ar,kilepes_ar,pl,ok)"
            " VALUES (?,?,?,?,?,?,?)",
            (_most(), symbol, qty, belepes_ar, kilepes_ar, pl, ok))


def equity_pont(portfolio_ertek, napi_pl) -> None:
    with _lock, _kapcsolat() as con:
        con.execute("INSERT INTO equity (ido,portfolio_ertek,napi_pl) VALUES (?,?,?)",
                    (_most(), portfolio_ertek, napi_pl))


def ugyletek(limit: int = 100) -> list[dict]:
    with _lock, _kapcsolat() as con:
        sorok = con.execute("SELECT * FROM ugyletek ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in sorok]


def equity_gorbe(limit: int = 500) -> list[dict]:
    with _lock, _kapcsolat() as con:
        sorok = con.execute("SELECT ido,portfolio_ertek,napi_pl FROM equity ORDER BY id DESC LIMIT ?",
                            (limit,)).fetchall()
        return [dict(r) for r in reversed(sorok)]


def dontesek(limit: int = 1000) -> list[dict]:
    with _lock, _kapcsolat() as con:
        sorok = con.execute("SELECT * FROM dontesek ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in sorok]


def statisztika() -> dict:
    """Összegzés a lezárt ügyletekből — a frontend fejléc-számaihoz."""
    with _lock, _kapcsolat() as con:
        r = con.execute(
            "SELECT COUNT(*) db, COALESCE(SUM(pl),0) ossz_pl, "
            "COALESCE(SUM(CASE WHEN pl>0 THEN 1 ELSE 0 END),0) nyero FROM ugyletek").fetchone()
    db = r["db"] or 0
    return {"ugyletek": db, "ossz_pl": round(r["ossz_pl"], 2),
            "nyero": r["nyero"], "talalati_arany": round(r["nyero"] / db * 100, 1) if db else None}


def _most() -> str:
    return datetime.now(timezone.utc).isoformat()
