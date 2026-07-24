"""
control.py — a motor vezérlése és állapota.

  GET  /api/status         -> MotorStatusz (pillanatnyi)
  POST /api/control        -> indít / leállít / egy_ciklus
"""

from fastapi import APIRouter

from .. import schemas as S
from ..engine_singleton import get_motor

router = APIRouter(prefix="/api", tags=["control"])


@router.get("/status", response_model=S.MotorStatusz)
async def status() -> S.MotorStatusz:
    return get_motor().statusz_modell()


@router.post("/control", response_model=S.MotorStatusz)
async def control(parancs: S.VezerloParancs) -> S.MotorStatusz:
    motor = get_motor()
    if parancs.parancs == "indit":
        await motor.indit()
    elif parancs.parancs == "leallit":
        await motor.leallit()
    elif parancs.parancs == "egy_ciklus":
        await motor.egy_ciklus()
    return motor.statusz_modell()
