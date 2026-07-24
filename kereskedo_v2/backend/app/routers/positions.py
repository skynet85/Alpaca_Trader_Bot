"""
positions.py — a nyitott pozíciók pillanatnyi állapota.

  GET /api/positions -> list[Pozicio]

A folyamatos frissítést a WebSocket adja; ez a végpont az oldal betöltésekori
első képhez és a nem-WS klienseknek (pl. szkriptek) kell.
"""

from fastapi import APIRouter

from .. import schemas as S
from ..engine_singleton import get_motor

router = APIRouter(prefix="/api", tags=["positions"])


@router.get("/positions", response_model=list[S.Pozicio])
async def positions() -> list[S.Pozicio]:
    return get_motor()._poziciok_modell()
