"""
llm.py — az LLM-ágensek (a v1 „B ág"): fundamentális, kvantitatív és
kockázatkezelő elemző egy OpenAI-kompatibilis végponton (alapból LM Studio).

SZEREP: a szabály-ág (A) adja a nyers jelzést; az LLM-réteg (B) ezt VÉTÓZHATJA.
A végső döntést a core.pipeline.veto_dontes hozza a két ág alapján. Így az LLM
nem „ötletel" új trade-eket, hanem a kockázatot csökkenti: ellentmondásnál óvatos.

GRACEFUL: ha az LLM nem elérhető (nincs csomag, nem fut az LM Studio, nincs
betöltve modell), a hívás None-t ad vissza, és a lánc az A ággal fut tovább —
pontosan a v1 viselkedése. Ez SOHA nem állíthatja meg a kereskedést.

Az `openai` csomagot LUSTÁN importáljuk, hogy a modul e nélkül is betölthető
legyen (a mock/offline út sosem éri el).
"""

import os
import re
from dataclasses import dataclass
from typing import Optional


BASE_URL = os.getenv("LM_STUDIO_BASE_URL", "http://localhost:1234/v1")
API_KEY = os.getenv("LM_STUDIO_API_KEY", "lm-studio")

AGENSEK = {
    "Fundamentalis": (
        "Te egy Fundamentális Elemző vagy. Értelmezd az adott részvény friss "
        "híreit és szentimentjét. A válaszod végén zárj: [BULLISH], [BEARISH] "
        "vagy [SEMLEGES]."),
    "Kvantitativ": (
        "Te egy Kvantitatív Elemző vagy. Elemezd a kapott technikai "
        "indikátorokat (RSI, MACD, mozgóátlagok, ATR). Túlvett/túladott? Trend? "
        "MACD-kereszteződés? A válaszod végén: [VÉTEL], [ELADÁS] vagy [KIVÁRÁS]."),
    "Kockazat": (
        "Te vagy a Kockázatkezelő. Megkapod a kvantitatív és fundamentális "
        "véleményt és a szabály-ág jelzését. Szintetizáld: ha ellentmondás van, "
        "légy óvatos. A válasz LEGVÉGÉN pontosan ezt a formátumot add: "
        "DÖNTÉS: [VÉTEL / ELADÁS / KIVÁRÁS]"),
}


@dataclass
class LlmDontes:
    dontes: str                 # 'VÉTEL' / 'ELADÁS' / 'KIVÁRÁS'
    indok: str                  # a kockázatkezelő rövid válasza
    elerheto: bool = True


def elerheto() -> bool:
    """Fut-e egyáltalán az LLM? Gyors próba, hiba esetén False."""
    try:
        from openai import OpenAI
        kliens = OpenAI(base_url=BASE_URL, api_key=API_KEY, timeout=3.0)
        kliens.models.list()
        return True
    except Exception:
        return False


def _kerdez(kliens, rendszer: str, uzenet: str) -> str:
    valasz = kliens.chat.completions.create(
        model="local-model",
        messages=[{"role": "system", "content": rendszer},
                  {"role": "user", "content": uzenet}],
        temperature=0.2)
    return valasz.choices[0].message.content or ""


def _dontes_kiolvas(szoveg: str) -> str:
    """A kockázatkezelő szövegéből a DÖNTÉS kiolvasása."""
    t = szoveg.upper()
    m = re.search(r"DÖNTÉS:\s*\[?\s*(VÉTEL|ELADÁS|KIVÁRÁS)", t)
    if m:
        return {"VÉTEL": "VÉTEL", "ELADÁS": "ELADÁS", "KIVÁRÁS": "KIVÁRÁS"}[m.group(1)]
    if "VÉTEL" in t and "ELADÁS" not in t:
        return "VÉTEL"
    if "ELADÁS" in t and "VÉTEL" not in t:
        return "ELADÁS"
    return "KIVÁRÁS"


def b_ag_dontes(symbol: str, hirek: str, indikatorok: dict,
                a_dontes: str, portfolio: float) -> Optional[LlmDontes]:
    """
    A teljes B ág: a három ágens egymás után. None, ha az LLM nem elérhető.

    hirek:       friss hír-összefoglaló szöveg (üres is lehet)
    indikatorok: {'rsi','macd','sma50','sma200','atr',...} — a kvant ágensnek
    a_dontes:    a szabály-ág nyers jelzése (a kockázatkezelő kontextusa)
    """
    try:
        from openai import OpenAI
        kliens = OpenAI(base_url=BASE_URL, api_key=API_KEY, timeout=20.0)
    except Exception:
        return None

    try:
        funda = _kerdez(kliens, AGENSEK["Fundamentalis"],
                        f"{symbol} friss hírei:\n{hirek or '(nincs elérhető hír)'}")
        kvant = _kerdez(kliens, AGENSEK["Kvantitativ"],
                        f"{symbol} technikai kép:\n{indikatorok}")
        kockazat_uzenet = (
            f"Termék: {symbol}\nSzabály-ág jelzése: {a_dontes}\n"
            f"Fundamentális vélemény: {funda}\nKvantitatív vélemény: {kvant}\n"
            f"Portfólió: ${portfolio:,.0f}")
        kockazat = _kerdez(kliens, AGENSEK["Kockazat"], kockazat_uzenet)
        return LlmDontes(dontes=_dontes_kiolvas(kockazat),
                         indok=kockazat.strip()[:200], elerheto=True)
    except Exception:
        return None
