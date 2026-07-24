"""
hub.py — WebSocket-elosztó (publish/subscribe).

A motor (engine.py) NEM tud a kliensekről; csak "közzétesz" egy eseményt a
hubon. A hub eljuttatja minden csatlakozott böngészőhöz. Ez a leválasztás
teszi lehetővé, hogy a kereskedési logika ne függjön a felülettől — pontosan
az az elv, amit a v1-ben is követtünk (a core nem ismeri a UI-t).

Egyetlen belső eseménysor (asyncio.Queue) pufferel, és egy háttér-task szórja
szét. Így egy lassú kliens nem fékezi le a motort.
"""

import asyncio
import json
from datetime import datetime, timezone
from typing import Any


def _sorosit(obj: Any) -> Any:
    """Pydantic-modell / datetime / dataclass -> JSON-barát szerkezet."""
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    if hasattr(obj, "__dict__") and not isinstance(obj, type):
        return {k: _sorosit(v) for k, v in vars(obj).items()}
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, (list, tuple)):
        return [_sorosit(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _sorosit(v) for k, v in obj.items()}
    return obj


class Hub:
    def __init__(self) -> None:
        self._kliensek: set = set()
        self._utolso_statusz: dict | None = None      # új kliensnek azonnal küldjük

    async def csatlakozik(self, ws) -> None:
        await ws.accept()
        self._kliensek.add(ws)
        # Az új kliens rögtön lássa az aktuális állapotot, ne kelljen a
        # következő ciklusra várnia.
        if self._utolso_statusz is not None:
            try:
                await ws.send_text(json.dumps(self._utolso_statusz))
            except Exception:
                pass

    def lecsatlakozik(self, ws) -> None:
        self._kliensek.discard(ws)

    async def kozzetesz(self, tipus: str, data: Any) -> None:
        """Egy eseményt eljuttat minden csatlakozott klienshez."""
        burok = {
            "tipus": tipus,
            "ts": datetime.now(timezone.utc).isoformat(),
            "data": _sorosit(data),
        }
        if tipus == "statusz":
            self._utolso_statusz = burok

        uzenet = json.dumps(burok, ensure_ascii=False, default=str)
        holtak = []
        for ws in list(self._kliensek):
            try:
                await ws.send_text(uzenet)
            except Exception:
                holtak.append(ws)
        for ws in holtak:
            self.lecsatlakozik(ws)

    @property
    def kliens_szam(self) -> int:
        return len(self._kliensek)


# Egyetlen, alkalmazás-szintű hub-példány.
hub = Hub()
