# notifications.py
# ÉRTESÍTÉSEK — Telegram és/vagy e-mail a fontos eseményekről (belépés, zárás,
# napi limit, hiba). Élesben nem ülsz egész nap a képernyő előtt.
#
# ELV: graceful no-op. Ha nincs beállítva egyik csatorna sem, a hívások csendben
# visszatérnek — értesítési hiba SOHA nem állíthatja meg a kereskedést.
#
# Beállítás a .env-ben:
#   TELEGRAM_BOT_TOKEN=...   (BotFather-től)
#   TELEGRAM_CHAT_ID=...     (a saját chat-ed azonosítója)
#   SMTP_HOST=smtp.gmail.com  SMTP_PORT=587  SMTP_USER=...  SMTP_PASS=...  SMTP_TO=...

import os
import smtplib
import threading
from email.mime.text import MIMEText

import requests

from config import (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID,
                    SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASS, SMTP_TO)

TIMEOUT = 8


def _telegram(cim, uzenet):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return False
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
            json={"chat_id": TELEGRAM_CHAT_ID, "text": f"{cim}\n{uzenet}"},
            timeout=TIMEOUT)
        return r.status_code == 200
    except Exception:
        return False


def _email(cim, uzenet):
    if not (SMTP_HOST and SMTP_USER and SMTP_PASS and SMTP_TO):
        return False
    try:
        msg = MIMEText(uzenet, "plain", "utf-8")
        msg["Subject"] = f"[Kereskedő Bot] {cim}"
        msg["From"] = SMTP_USER
        msg["To"] = SMTP_TO
        with smtplib.SMTP(SMTP_HOST, int(SMTP_PORT or 587), timeout=TIMEOUT) as s:
            s.starttls()
            s.login(SMTP_USER, SMTP_PASS)
            s.send_message(msg)
        return True
    except Exception:
        return False


def ertesit(cim, uzenet, hatterben=True):
    """
    Értesítés minden beállított csatornán. Alapból HÁTTÉRSZÁLON fut, hogy a
    lassú hálózat ne fogja meg a kereskedési ciklust.
    Visszaad: True, ha legalább egy csatorna be van állítva (nem a kézbesítést jelenti).
    """
    beallitva = bool((TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID) or
                     (SMTP_HOST and SMTP_USER and SMTP_PASS and SMTP_TO))
    if not beallitva:
        return False

    def _kuld():
        _telegram(cim, uzenet)
        _email(cim, uzenet)

    if hatterben:
        threading.Thread(target=_kuld, daemon=True).start()
    else:
        _kuld()
    return True


# Kényelmi hívások az esemény-típusokra
def belepes(symbol, irany, qty, ar, stop, tp, ag=""):
    return ertesit(f"✅ BELÉPÉS {symbol}",
                   f"{irany} {qty} db @ ${ar:.2f}" + (f" [{ag} ág]" if ag else "") +
                   f"\nStop: ${stop} | Cél: ${tp}")


def zaras(symbol, ok, pnl=None):
    szoveg = f"Ok: {ok}" + (f"\nP/L: ${pnl:+,.2f}" if pnl is not None else "")
    return ertesit(f"🔒 ZÁRÁS {symbol}", szoveg)


def napi_limit(uzenet):
    return ertesit("🛑 NAPI LIMIT", uzenet)


def hiba(symbol, reszletek):
    return ertesit(f"❌ HIBA {symbol}", str(reszletek)[:500])
