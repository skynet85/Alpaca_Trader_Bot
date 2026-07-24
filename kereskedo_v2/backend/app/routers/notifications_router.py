"""
notifications_router.py — a legutóbbi értesítések.

  GET /api/notifications -> Ertesites[]
"""

from fastapi import APIRouter

from .. import schemas as S
from .. import notifications as notif

router = APIRouter(prefix="/api", tags=["notifications"])


@router.get("/notifications", response_model=list[S.Ertesites])
async def notifications(limit: int = 50) -> list[S.Ertesites]:
    return [S.Ertesites(**n) for n in notif.utolso(limit)]
