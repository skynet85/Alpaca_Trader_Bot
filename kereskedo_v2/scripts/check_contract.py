#!/usr/bin/env python3
"""
check_contract.py — a backend (schemas.py) és a frontend (types.ts) EGYEZÉSÉT
ellenőrzi. Ez az API-szerződés két oldala; ha eltérnek, a kliens csendben
`undefined`-et olvasna. Ez a szkript elkapja, mielőtt fut.

Amit néz:
  1. A közös modellek mezőnevei egyeznek-e (Pozicio, Jelzes, Jelolt, MotorStatusz).
  2. A WebSocket-esemény `tipus` literáljai egyeznek-e mindkét oldalon.

Futtatás:  python scripts/check_contract.py
"""

import ast
import re
import sys
import pathlib

GYOKER = pathlib.Path(__file__).resolve().parent.parent
SCHEMAS = GYOKER / "backend" / "app" / "schemas.py"
TYPES = GYOKER / "frontend" / "src" / "types.ts"

# melyik Pydantic-modell melyik TS-interfésznek felel meg
PAROK = {
    "Pozicio": "Pozicio",
    "Jelzes": "Jelzes",
    "Jelolt": "Jelolt",
    "MotorStatusz": "MotorStatusz",
    "Parameterek": "Parameterek",
    "Ugylet": "Ugylet",
    "EquityPont": "EquityPont",
    "Statisztika": "Statisztika",
    "Watchlist": "Watchlist",
    "ScreenerJelolt": "ScreenerJelolt",
    "Ertesites": "Ertesites",
    "BacktestEredmeny": "BacktestEredmeny",
    "WalkforwardAblak": "WalkforwardAblak",
    "OsszehasonlitasEredmeny": "OsszehasonlitasEredmeny",
    "AttributionSor": "AttributionSor",
}


def pydantic_mezok(forras: str) -> dict[str, set[str]]:
    """Pydantic-modellenként a mezőnevek (AST-ből, megbízhatóan)."""
    fa = ast.parse(forras)
    ki = {}
    for n in fa.body:
        if isinstance(n, ast.ClassDef):
            mezok = set()
            for tag in n.body:
                if isinstance(tag, ast.AnnAssign) and isinstance(tag.target, ast.Name):
                    mezok.add(tag.target.id)
            if mezok:
                ki[n.name] = mezok
    return ki


def ts_mezok(forras: str) -> dict[str, set[str]]:
    """TS-interfészenként a mezőnevek (a '?'-t és a típust levágva)."""
    ki = {}
    for m in re.finditer(r"export interface (\w+)\s*\{([^}]*)\}", forras, re.S):
        nev, torzs = m.group(1), m.group(2)
        mezok = set()
        for sor in torzs.splitlines():
            mm = re.match(r"\s*(\w+)\??\s*:", sor)
            if mm:
                mezok.add(mm.group(1))
        if mezok:
            ki[nev] = mezok
    return ki


def ws_literalok_py(forras: str) -> set[str]:
    """A WsEsemeny.tipus Literal[...] értékei a schemas.py-ból."""
    m = re.search(r"tipus:\s*Literal\[([^\]]+)\]", forras)
    return set(re.findall(r'"([^"]+)"', m.group(1))) if m else set()


def ws_literalok_ts(forras: str) -> set[str]:
    """A WsEsemeny unió `tipus: "..."` értékei a types.ts-ből.

    A uniót NEM regexeljük egy blokként: a tagjaiban ({ ... }) pontosvessző
    van, ami egy nem-mohó mintát idő előtt megállítana (ez a hiba a checker
    első változatában valós eltérést hazudott). A `tipus:` kulcs a types.ts-ben
    kizárólag a WsEsemeny unióban fordul elő, ezért az egészet átvizsgáljuk.
    """
    return set(re.findall(r'tipus:\s*"([^"]+)"', forras))


def main() -> int:
    py = SCHEMAS.read_text(encoding="utf-8")
    ts = TYPES.read_text(encoding="utf-8")
    py_mod, ts_int = pydantic_mezok(py), ts_mezok(ts)

    hibak = []

    for py_nev, ts_nev in PAROK.items():
        if py_nev not in py_mod:
            hibak.append(f"hiányzó Pydantic-modell: {py_nev}")
            continue
        if ts_nev not in ts_int:
            hibak.append(f"hiányzó TS-interfész: {ts_nev}")
            continue
        csak_py = py_mod[py_nev] - ts_int[ts_nev]
        csak_ts = ts_int[ts_nev] - py_mod[py_nev]
        if csak_py:
            hibak.append(f"{py_nev}: csak a backendben van {sorted(csak_py)}")
        if csak_ts:
            hibak.append(f"{ts_nev}: csak a frontendben van {sorted(csak_ts)}")

    py_ws, ts_ws = ws_literalok_py(py), ws_literalok_ts(ts)
    if py_ws != ts_ws:
        hibak.append(f"WS-esemény típusok eltérnek: backend={sorted(py_ws)} "
                     f"frontend={sorted(ts_ws)}")

    if hibak:
        print("✘ SZERZŐDÉS-ELTÉRÉS:")
        for h in hibak:
            print(f"  - {h}")
        return 1

    print("✔ a backend és a frontend API-szerződése egyezik")
    print(f"  ellenőrzött modellek: {', '.join(PAROK)}")
    print(f"  WS-esemény típusok  : {', '.join(sorted(py_ws))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
