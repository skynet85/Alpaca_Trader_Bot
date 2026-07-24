"""
history.py — a lezárt ügyletek, az equity-görbe és az összegző statisztika.

  GET /api/trades   -> Ugylet[]
  GET /api/equity   -> EquityPont[]
  GET /api/stats    -> Statisztika
"""

from fastapi import APIRouter

from .. import schemas as S
from .. import store

router = APIRouter(prefix="/api", tags=["history"])


@router.get("/trades", response_model=list[S.Ugylet])
async def trades(limit: int = 100) -> list[S.Ugylet]:
    return [S.Ugylet(**t) for t in _ugyletek(limit)]


@router.get("/equity", response_model=list[S.EquityPont])
async def equity(limit: int = 500) -> list[S.EquityPont]:
    return [S.EquityPont(**e) for e in store.equity_gorbe(limit)]


@router.get("/stats", response_model=S.Statisztika)
async def stats() -> S.Statisztika:
    return S.Statisztika(**store.statisztika())


def _ugyletek(limit: int) -> list[dict]:
    # csak a séma-mezők (az id-t elhagyjuk)
    ki = []
    for t in store.ugyletek(limit):
        ki.append({k: t[k] for k in ("ido", "symbol", "qty", "belepes_ar",
                                     "kilepes_ar", "pl", "ok")})
    return ki
