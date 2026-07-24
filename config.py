import os
from dotenv import load_dotenv

# Környezeti változók betöltése a .env fájlból
load_dotenv()

# Alpaca API Kulcsok - a .env fájlból töltjük be (nem a kódba égetve!)
ALPACA_API_KEY = os.getenv("ALPACA_API_KEY")
ALPACA_SECRET_KEY = os.getenv("ALPACA_SECRET_KEY")

if not ALPACA_API_KEY or not ALPACA_SECRET_KEY:
    raise RuntimeError(
        "Hiányzó Alpaca kulcsok! Hozz létre egy .env fájlt az "
        "ALPACA_API_KEY és ALPACA_SECRET_KEY változókkal."
    )

# LM Studio helyi szerver beállításai
# Alapértelmezésben az LM Studio a 1234-es porton kommunikál
LM_STUDIO_BASE_URL = os.getenv("LM_STUDIO_BASE_URL", "http://localhost:1234/v1")
LM_STUDIO_API_KEY = os.getenv("LM_STUDIO_API_KEY", "lm-studio")  # Dummy kulcs, az SDK kötelezően kér valamit

# --- INGYENES KÜLSŐ ADATFORRÁSOK (opcionálisak) ---
# FRED: https://fredaccount.stlouisfed.org/apikeys (ingyenes, makró-adatok)
# Finnhub: https://finnhub.io/register (ingyenes, 60 kérés/perc)
# Ha üresen hagyod, a bot fut tovább — csak ezek a kiegészítő funkciók alszanak.
FRED_API_KEY = os.getenv("FRED_API_KEY", "")
FINNHUB_API_KEY = os.getenv("FINNHUB_API_KEY", "")

# --- ÉRTESÍTÉSEK (opcionális — üresen a bot értesítés nélkül fut) ---
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PORT = os.getenv("SMTP_PORT", "587")
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASS = os.getenv("SMTP_PASS", "")
SMTP_TO = os.getenv("SMTP_TO", "")

# --- KOCKÁZATKEZELÉSI ALAPÉRTÉKEK ---
# Egy pozícióra fordítható maximális tőke a teljes portfólió %-ában (túltőkésítés ellen)
MAX_POSITION_PCT = float(os.getenv("MAX_POSITION_PCT", "25"))
# Stop-loss távolsága a belépési ártól, %-ban (automatikus veszteség-korlátozás)
STOP_LOSS_PCT = float(os.getenv("STOP_LOSS_PCT", "2"))
# Take-profit távolsága a belépési ártól, %-ban (automatikus nyereség-realizálás)
TAKE_PROFIT_PCT = float(os.getenv("TAKE_PROFIT_PCT", "4"))

# --- MULTI-AGENT ARCHITEKTÚRA BEÁLLÍTÁSAI ---
AGENTS = {
    "Fundamentalis_Elemzo": {
        "role": "system",
        "content": """Te egy Fundamentális Elemző vagy. A feladatod, hogy az adott részvényhez tartozó legfrissebb híreket értelmezd. 
        Határozd meg a szentimentet, és a válaszod végén zárd a véleményedet: [BULLISH], [BEARISH] vagy [SEMLEGES]."""
    },
    "Kvantitativ_Elemzo": {
        "role": "system",
        "content": """Te egy Kvantitatív Elemző ágens vagy. A bemenetként kapott technikai indikátorokat (RSI, MACD, Mozgóátlagok) kell elemezned. 
        Értelmezd a technikai képet röviden: túlvett/túladott-e a piac, milyen a trend, van-e MACD kereszteződés? 
        A válaszod végén adj egy iránymutatást: [VÉTEL], [ELADÁS] vagy [KIVÁRÁS]."""
    },
    "Kockazat_Kezelo": {
        "role": "system",
        "content": """Te vagy a Fő Tervező és Kockázatkezelő (Risk Manager). 
        Megkapod a Kvantitatív és a Fundamentális elemzők véleményét, valamint a felhasználó aktuális portfólió egyenlegét (vásárlóerejét).
        Feladatod:
        1. Szintetizáld a két elemző véleményét. Ha ellentmondás van, légy óvatos.
        2. Az egyenleg ismeretében határozd meg a pozícióméretet (hány darab részvényt vegyünk/adjunk el), figyelve, hogy ne kockáztassuk a teljes tőkét.
        3. Válaszod legvégén pontosan ezt a formátumot használd a végrehajtáshoz: DÖNTÉS: [VÉTEL / ELADÁS / KIVÁRÁS] | MENNYISÉG: [Szám]"""
    }
}