"""
settings.py — központi konfiguráció környezeti változókból.

MIÉRT pydantic-settings: a v1-ben a kulcsok a config.py-ban és .env-ben
szétszórva éltek. Itt EGY helyen, típusosan, dokumentáltan. A .env fájl
automatikusan betöltődik (lásd .env.example).

FONTOS BIZTONSÁGI ELV: a kulcsok SOHA nem mennek ki a kliensre. A React
frontend csak a saját backendünkkel beszél; a backend tartja az Alpaca-kulcsot.
"""

from functools import lru_cache

try:
    from pydantic_settings import BaseSettings, SettingsConfigDict
    from pydantic import Field
except ImportError:                      # a csomag telepítése előtt is importálható
    BaseSettings = object
    SettingsConfigDict = dict
    def Field(default=None, **_kw):      # type: ignore
        return default


class Settings(BaseSettings):
    # --- Kereskedési mód ---
    # 'mock'  : nincs bróker, a motor szintetikus jelzéseket/pozíciókat generál.
    #           Így a teljes rendszer (backend + frontend) elindul Alpaca nélkül is.
    # 'paper' : Alpaca paper-számla (éles API, virtuális pénz).
    # 'live'  : Alpaca éles számla — VALÓDI pénz.
    trading_mode: str = Field(default="mock")

    # --- Alpaca ---
    alpaca_api_key: str = Field(default="")
    alpaca_secret_key: str = Field(default="")

    # --- Külső adatforrások (opcionális) ---
    fred_api_key: str = Field(default="")
    finnhub_api_key: str = Field(default="")

    # --- Motor ---
    ciklus_masodperc: int = Field(default=60)          # két elemzési kör közti idő
    max_parhuzamos_pozicio: int = Field(default=3)
    kockazat_pct: float = Field(default=1.0)
    min_score: int = Field(default=6)          # a visszamérés győztese

    # --- Hálózat ---
    # A React fejlesztői szerver (Vite) itt fut alapból; CORS-hoz kell.
    frontend_origin: str = Field(default="http://localhost:5173")

    if SettingsConfigDict is not dict:
        model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8",
                                          extra="ignore")


@lru_cache
def get_settings() -> "Settings":
    """Egyetlen, gyorsítótárazott beállítás-példány az egész alkalmazásnak."""
    return Settings()
