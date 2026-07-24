"""
screener_router.py — a nap legaktívabb papírjai, a jelöltszűrőn átengedve.

  GET  /api/screener            -> ScreenerJelolt[]   (mit talált, mi esett ki)
  POST /api/screener/apply      -> Watchlist          (az átengedettek a watchlisthez)
"""

from fastapi import APIRouter

from .. import schemas as S
from ..engine_singleton import get_motor

router = APIRouter(prefix="/api", tags=["screener"])


@router.get("/screener", response_model=list[S.ScreenerJelolt])
async def screener() -> list[S.ScreenerJelolt]:
    return [S.ScreenerJelolt(**r) for r in get_motor().screener_futtat(hozzaad=False)]


@router.post("/screener/apply", response_model=S.Watchlist)
async def apply() -> S.Watchlist:
    get_motor().screener_futtat(hozzaad=True)
    return S.Watchlist(symbols=get_motor().watchlist)
