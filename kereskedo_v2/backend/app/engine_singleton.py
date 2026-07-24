"""
engine_singleton.py — egyetlen Motor-példány az egész alkalmazásnak.

Külön modul, hogy a routerek és a WebSocket-végpont ugyanazt a motort érjék el,
körkörös import nélkül (a routerek innen kérik, nem az engine.py-ból közvetlenül).
"""

from .engine import Motor
from .settings import get_settings

_motor: Motor | None = None


def get_motor() -> Motor:
    global _motor
    if _motor is None:
        _motor = Motor(get_settings())
    return _motor
