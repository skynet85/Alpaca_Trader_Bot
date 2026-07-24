"""
config_router.py — a stratégia-paraméterek és a figyelt termékek kezelése.

  GET  /api/config      -> Parameterek
  PUT  /api/config      -> Parameterek   (a motor azonnal az újakkal dolgozik)
  GET  /api/watchlist   -> Watchlist
  PUT  /api/watchlist   -> Watchlist
"""

from fastapi import APIRouter

from .. import schemas as S
from ..engine_singleton import get_motor

router = APIRouter(prefix="/api", tags=["config"])


@router.get("/config", response_model=S.Parameterek)
async def get_config() -> S.Parameterek:
    return get_motor().params


@router.put("/config", response_model=S.Parameterek)
async def put_config(uj: S.Parameterek) -> S.Parameterek:
    get_motor().beallit_params(uj)
    return get_motor().params


@router.get("/watchlist", response_model=S.Watchlist)
async def get_watchlist() -> S.Watchlist:
    return S.Watchlist(symbols=get_motor().watchlist)


@router.put("/watchlist", response_model=S.Watchlist)
async def put_watchlist(w: S.Watchlist) -> S.Watchlist:
    get_motor().beallit_watchlist(w.symbols)
    return S.Watchlist(symbols=get_motor().watchlist)
