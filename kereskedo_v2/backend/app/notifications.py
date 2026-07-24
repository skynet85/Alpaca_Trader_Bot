"""
notifications.py — értesítések (a v1 notifications.py megfelelője).

Egyszerű, GRACEFUL réteg: minden értesítés bekerül egy belső gyűrűs pufferbe
(amit a /api/notifications végpont visszaad), és opcionálisan elmegy egy
webhookra (env: NOTIFY_WEBHOOK_URL — pl. Slack/Discord/Telegram bridge).

Sosem dob kivételt és sosem blokkol: ha a webhook nem elérhető, csendben
kihagyja. Az értesítés soha nem állíthatja meg a kereskedést.
"""

import os
import threading
from collections import deque
from datetime import datetime, timezone

_WEBHOOK = os.getenv("NOTIFY_WEBHOOK_URL", "")
_puffer: deque = deque(maxlen=100)
_lock = threading.Lock()


def _rogzit(szint: str, cim: str, uzenet: str) -> None:
    sor = {"ido": datetime.now(timezone.utc).isoformat(), "szint": szint,
           "cim": cim, "uzenet": uzenet}
    with _lock:
        _puffer.appendleft(sor)
    if _WEBHOOK:
        threading.Thread(target=_webhook, args=(cim, uzenet), daemon=True).start()


def _webhook(cim: str, uzenet: str) -> None:
    try:
        import json
        import urllib.request
        adat = json.dumps({"text": f"*{cim}*\n{uzenet}"}).encode()
        req = urllib.request.Request(_WEBHOOK, data=adat,
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=5)
    except Exception:
        pass


def belepes(symbol, irany, qty, ar, stop=None, tp=None) -> None:
    _rogzit("info", f"Belépés — {irany} {symbol}",
            f"{qty:g} db @ {ar}  ·  stop {stop}  ·  cél {tp}")


def zaras(symbol, ok, pnl=None) -> None:
    reszlet = f"P/L {pnl:+.2f}" if pnl is not None else ""
    _rogzit("info", f"Zárás — {symbol}", f"{ok}  {reszlet}".strip())


def napi_limit(uzenet) -> None:
    _rogzit("warn", "Napi limit", uzenet)


def hiba(symbol, reszletek) -> None:
    _rogzit("error", f"Hiba — {symbol}", str(reszletek))


def utolso(limit: int = 50) -> list[dict]:
    with _lock:
        return list(_puffer)[:limit]
