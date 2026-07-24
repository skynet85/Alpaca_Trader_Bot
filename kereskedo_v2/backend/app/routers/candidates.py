"""
candidates.py — a jelöltszűrő. TISZTA logika, bróker nélkül azonnal válaszol.

  GET  /api/candidates        -> list[Jelolt]  (a motor aktuális mintája)
  POST /api/candidates/check  -> Jelolt        (egy tetszőleges papír kipróbálása)

A POST végpont a v1 `jeloltek.megfelel` közvetlen felülete: beküldesz egy
papírt ár/volumen/ATR értékekkel, és megmondja, átmenne-e a szűrőn és miért.
Ehhez nem kell sem bróker, sem piac — a döntés determinisztikus.
"""

from fastapi import APIRouter

import core.jeloltek as jlt

from .. import schemas as S
from ..engine_singleton import get_motor

router = APIRouter(prefix="/api", tags=["candidates"])


@router.get("/candidates", response_model=list[S.Jelolt])
async def candidates() -> list[S.Jelolt]:
    return get_motor()._jeloltek_modell()


@router.post("/candidates/check", response_model=S.Jelolt)
async def check(keres: S.SzuroKeres) -> S.Jelolt:
    metr = jlt.metrikak(keres.symbol, keres.ar, volumen=keres.volumen,
                        atr=keres.atr, shortable=keres.shortable)
    kuszob = jlt.kripto_kuszobok() if keres.is_crypto else jlt.Kuszobok()
    ok, indok = jlt.megfelel(metr, kuszob)
    return S.Jelolt(
        symbol=keres.symbol, ar=keres.ar,
        bar_forgalom_m=round(metr.bar_forgalom / 1e6, 2) if metr.bar_forgalom else None,
        atr_pct=round(metr.atr_pct, 2) if metr.atr_pct is not None else None,
        atengedve=ok, indok=indok)
