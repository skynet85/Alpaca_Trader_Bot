"""
schemas.py — az API-SZERZŐDÉS. Ez a közös igazság a backend és a React kliens
között. Minden itt definiált mező pontosan megjelenik a frontend types.ts-ében.

Ha itt változik egy mező, a types.ts-nek is változnia kell — ezt a
tesztek/ellenőrzés hivatott elkapni. A cél, hogy a kliens SOHA ne találgasson
a válasz alakjáról.
"""

from typing import Literal, Optional
from datetime import datetime

try:
    from pydantic import BaseModel, Field
except ImportError:                      # csomag nélkül is importálható maradjon
    class BaseModel:                     # type: ignore
        def __init__(self, **kw):
            self.__dict__.update(kw)
    def Field(default=None, **_kw):      # type: ignore
        return default


Irany = Literal["VÉTEL", "ELADÁS", "KIVÁRÁS"]
MotorAllapot = Literal["áll", "fut", "hiba"]


# ------------------------------------------------------------------ pozíció
class Pozicio(BaseModel):
    symbol: str
    oldal: Literal["long", "short"]
    qty: float
    belepes_ar: float
    jelenlegi_ar: float
    lebego_pl: float
    lebego_pl_pct: float
    stop: Optional[float] = None
    cel: Optional[float] = None
    r_tobbszoros: Optional[float] = None      # hány R-nél tart a pozíció
    stop_a_brokernel: bool = True             # megvan-e a bróker-oldali stop
    is_crypto: bool = False


# --------------------------------------------------------------- jelzés
class Jelzes(BaseModel):
    idopont: datetime
    symbol: str
    irany: Irany                              # a VÉGLEGES döntés (vétó után)
    pont: int
    max_pont: int
    ar: float
    stop: Optional[float] = None
    cel: Optional[float] = None
    is_crypto: bool = False
    vegrehajtva: bool = False
    megjegyzes: str = ""
    a_dontes: Irany = "KIVÁRÁS"               # A ág (szabály)
    b_dontes: Optional[str] = None            # B ág (LLM) — None, ha nem futott
    b_ok: str = ""                            # az LLM rövid indoklása


# --------------------------------------------------------------- jelölt
class Jelolt(BaseModel):
    symbol: str
    ar: float
    bar_forgalom_m: Optional[float] = None    # dollárforgalom millióban / gyertya
    atr_pct: Optional[float] = None
    atengedve: bool
    indok: str = ""                           # miért esett ki (ha kiesett)


# --------------------------------------------------------------- motor
class MotorStatusz(BaseModel):
    allapot: MotorAllapot
    mod: Literal["mock", "paper", "live"]
    fut_ota_mp: float = 0.0
    ciklusok: int = 0
    nyitott_poziciok: int = 0
    utolso_ciklus: Optional[datetime] = None
    portfolio_ertek: Optional[float] = None
    napi_pl: Optional[float] = None
    uzenet: str = ""


class VezerloParancs(BaseModel):
    parancs: Literal["indit", "leallit", "egy_ciklus"]


# --------------------------------------------------------- stratégia-paraméterek
class Parameterek(BaseModel):
    """A szerkeszthető kereskedési beállítások (a v1 oldalsáv megfelelője)."""
    min_score: int = 6                        # a visszamérés győztese (lásd pipeline)
    allow_short: bool = True
    kockazat_pct: float = 1.0
    sl_atr: float = 2.0
    tp_atr: float = 4.0
    max_position_pct: float = 25.0
    max_parhuzamos_pozicio: int = 3
    trail_atr: float = 3.0
    breakeven: bool = True
    jelolt_szuro: bool = True
    min_forgalom_m: float = 20.0
    max_atr_pct: float = 4.0
    min_ar: float = 5.0
    # --- a 8 kockázati/időzítési őr (v1-ből) ---
    spread_szuro: bool = True                 # széles spreadnél nem lép be
    max_spread_atr_pct: float = 10.0
    session_szuro: bool = True                # részvény: NY 10:00–15:30 (kriptó 24/7)
    ido_kilepes_perc: int = 0                 # időalapú kilépés (0 = ki)
    napi_limit_szuro: bool = True             # napi veszteség/profit stop
    veszteseg_szorzo: float = 3.0             # napi max veszteség = szorzó × trade-kockázat
    cel_szorzo: float = 4.0                   # napi cél = szorzó × trade-kockázat
    makro_rezsim_szuro: bool = True           # makró-rezsim kockázati szorzója
    korrelacio_szuro: bool = True             # egy korrelációs csoportból max 1 pozíció
    earnings_blackout: bool = True            # earnings körül nem lép be
    # --- 3. szint ---
    eszkozosztaly: Literal["mind", "reszveny", "kripto"] = "mind"
    auto_kripto: bool = True                  # zárt részvénypiacnál csak kriptó
    eod_zaras: bool = True                    # napvégi zárás (részvény)
    eod_perc_zaras_elott: int = 15            # ennyi perccel a zárás előtt
    overnight_tartas: bool = False            # EOD-nál az erős nyerőt overnight tartja (swing, gap-kockázat!)
    overnight_min_r: float = 1.0              # ennyi R nyereség felett tartható
    overnight_max_napok: int = 3              # max ennyi napig tartható
    overnight_max_db: int = 1                 # max ennyi pozíció tartható egyszerre overnight
    overnight_earnings_ora: int = 48          # earnings ennyi órán belül -> nem tartható
    napi_max_veszteseg_usd: float = 0.0       # abszolút napi $ veszteség-stop (0=ki)
    napi_cel_usd: float = 0.0                 # abszolút napi $ profit-stop (0=ki)
    llm_szuro: bool = False                   # LLM A/B vétó (ha elérhető az LLM)
    llm_pont_kuszob: int = 5                  # e feletti szabály-pontnál az LLM nem vétózhat
    kripto_trend_szuro: bool = True           # kriptót csak emelkedő SMA200 felett
    profit_vedelem: bool = True               # napi profit-védő (trailing give-back)
    profit_aktivalas_usd: float = 150.0       # e napi profit felett élesedik
    profit_megtart_pct: float = 50.0          # a napi csúcs ennyi %-a alá esve kiszáll
    profit_folytatas: bool = False            # FOLYTATÁS: zár + csúcs-újraélesítés, de a nap megy tovább


# --------------------------------------------------------- ügylet / equity
class Ugylet(BaseModel):
    ido: str
    symbol: str
    qty: float
    belepes_ar: float
    kilepes_ar: float
    pl: float
    ok: str


class EquityPont(BaseModel):
    ido: str
    portfolio_ertek: float
    napi_pl: float


class Statisztika(BaseModel):
    ugyletek: int
    ossz_pl: float
    nyero: int
    talalati_arany: Optional[float] = None


class Watchlist(BaseModel):
    symbols: list[str]


class ScreenerJelolt(BaseModel):
    symbol: str
    ar: Optional[float] = None
    forgalom_m: Optional[float] = None
    atengedve: bool
    indok: str = ""


class Ertesites(BaseModel):
    ido: str
    szint: str
    cim: str
    uzenet: str


# ---------------------------------------------------------- elemző eszközök
class BacktestEredmeny(BaseModel):
    symbol: str
    kezdo_toke: float
    zaro_toke: float
    teljes_hozam_pct: float
    sharpe: float
    max_drawdown_pct: float
    trade_szam: int
    talalati_arany_pct: float
    profit_factor: float
    equity: list[float] = []          # ~100 pontra ritkított equity-görbe


class WalkforwardAblak(BaseModel):
    ablak: int
    hozam_pct: float
    trade_szam: int
    talalati_arany_pct: float


class OsszehasonlitasEredmeny(BaseModel):
    """A/B (szabály vs LLM) — a naplózott döntésekből."""
    a_dontesek: int
    b_dontesek: int
    egyezes: int
    egyezes_pct: Optional[float] = None
    b_vetozott: int


class AttributionSor(BaseModel):
    """A pontszám-küszöb hatása: milyen min_score mellett mennyit hoz."""
    min_score: int
    hozam_pct: float
    trade_szam: int
    talalati_arany_pct: float


# --------------------------------------------------- jelöltszűrő kérés/válasz
class SzuroKeres(BaseModel):
    """A tiszta jelöltszűrő kipróbálása — nincs hozzá bróker, azonnal válaszol."""
    symbol: str
    ar: float
    volumen: Optional[float] = None
    atr: Optional[float] = None
    shortable: bool = True
    is_crypto: bool = False


# ---------------------------------------------------- WebSocket-esemény burok
class WsEsemeny(BaseModel):
    """Minden szerver->kliens push ilyen burokban megy.

    tipus: az esemény fajtája; a `data` a hozzá tartozó objektum(ok).
      'statusz'   -> MotorStatusz
      'pozíciók'  -> list[Pozicio]
      'jelzés'    -> Jelzes (egy új jelzés)
      'jelöltek'  -> list[Jelolt]
      'napló'     -> {'szint','szoveg'} (emberi olvasatú sor)
    """
    tipus: Literal["statusz", "pozíciók", "jelzés", "jelöltek", "napló", "ügylet"]
    ts: datetime
    data: object
