"""
main.py — a FastAPI belépési pont.

Indítás (a backend/ mappából):
    uvicorn app.main:app --reload

Összeköti a REST-routereket, beállítja a CORS-t (hogy a Vite dev-szerver
elérje), és felteszi a WebSocket-végpontot, amin a friss események érkeznek.

    REST :  /api/health  /api/status  /api/control
            /api/positions  /api/candidates  /api/candidates/check
    WS   :  /ws           (szerver -> kliens push: statusz, pozíciók, jelzés, jelöltek, napló)
    Docs :  /docs         (interaktív OpenAPI — a FastAPI adja)
"""

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from .settings import get_settings
from .hub import hub
from .engine_singleton import get_motor
from .routers import (health, control, positions, candidates, config_router,
                      history, screener_router, notifications_router, analytics)

settings = get_settings()

app = FastAPI(title="Kereskedő v2 API", version="0.1.0",
              summary="Server/kliens kereskedő rendszer — a v1 core logikára építve")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin, "http://localhost:5173",
                   "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router)
app.include_router(control.router)
app.include_router(positions.router)
app.include_router(candidates.router)
app.include_router(config_router.router)
app.include_router(history.router)
app.include_router(screener_router.router)
app.include_router(notifications_router.router)
app.include_router(analytics.router)


@app.get("/")
async def gyoker() -> dict:
    return {"app": "Kereskedő v2", "mod": get_motor()._mod,
            "docs": "/docs", "ws": "/ws"}


@app.websocket("/ws")
async def ws_vegpont(ws: WebSocket) -> None:
    """A kliens ide csatlakozik, és megkapja a friss eseményeket.
    A csatlakozáskor rögtön kap egy státusz-pillanatképet (lásd hub)."""
    await hub.csatlakozik(ws)
    # induláskor egy friss státusz + pozíció-kép, hogy ne kelljen ciklusra várni
    motor = get_motor()
    await hub.kozzetesz("statusz", motor.statusz_modell())
    await hub.kozzetesz("pozíciók", motor._poziciok_modell())
    try:
        while True:
            # A kliens felől jelenleg nem várunk parancsot (azok REST-en mennek),
            # de a kapcsolatot életben tartjuk és figyeljük a bontást.
            await ws.receive_text()
    except WebSocketDisconnect:
        hub.lecsatlakozik(ws)
    except Exception:
        hub.lecsatlakozik(ws)


@app.on_event("shutdown")
async def leallitas() -> None:
    await get_motor().leallit()
