"""
health.py — egészség- és mód-ellenőrzés. A frontend ebből tudja, elérhető-e
a backend, és milyen módban (mock/paper/live) fut.

  GET /api/health -> {'ok', 'mod', 'kliensek', 'ido'}
"""

from datetime import datetime, timezone

from fastapi import APIRouter

from ..engine_singleton import get_motor
from ..hub import hub

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health")
async def health() -> dict:
    return {
        "ok": True,
        "mod": get_motor()._mod,
        "kliensek": hub.kliens_szam,
        "ido": datetime.now(timezone.utc).isoformat(),
    }
