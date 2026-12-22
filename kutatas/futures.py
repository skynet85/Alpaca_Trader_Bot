# futures.py
# INDEX-FUTURES KONTRAKTUS-SPECIFIKÁCIÓK + proxy-hozzárendelés.
#
# MIÉRT: a prop cégek (Apex, TopStep) index-futures-t kereskedtetnek. A stratégia
# ÉLE viszont ugyanaz, mint a mögöttes indexen — az ES az S&P 500-at (SPY), az NQ a
# Nasdaq-100-at (QQQ) követi ~0,99 korrelációval. Ezért a KUTATÁST a proxyn (SPY/QQQ)
# végezzük, amit Alpacáról le tudsz kérni; a kontraktus-adatok csak a $-ra váltáshoz
# és a későbbi live végrehajtáshoz kellenek.
#
# A MIKRÓK (MES/MNQ/M2K) a reálisak egy $50k prop számlán: kis kontraktusméret,
# kezelhető kockázat. A specifikációk a CME sztenderd értékei.

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
from dataclasses import dataclass


@dataclass(frozen=True)
class Kontraktus:
    jel: str            # a futures szimbóluma
    nev: str
    proxy: str          # az index-ETF, amivel backteszteljük (Alpacáról lekérhető)
    pont_ertek: float   # $ egy teljes indexpontra (multiplier)
    tick: float         # minimális ármozgás indexpontban
    proxy_arany: float  # index_szint ≈ proxy_ár * proxy_arany (pl. SPX ≈ SPY*10)

    @property
    def tick_ertek(self):
        return self.tick * self.pont_ertek

    def notional(self, proxy_ar):
        """Egy kontraktus névértéke a proxy aktuális árából."""
        return proxy_ar * self.proxy_arany * self.pont_ertek

    def dollar_pnl(self, szazalek_hozam, proxy_ar, kontraktusok=1):
        """%-os indexmozgás -> $ P/L. A %-hozam kontraktus-agnosztikus él;
        itt váltjuk $-ra a névértéken keresztül."""
        return szazalek_hozam / 100.0 * self.notional(proxy_ar) * kontraktusok


# Sztenderd CME index-futures. A proxy_arany az index/ETF nagyságrendi hányados
# (SPX≈SPY*10, NDX≈QQQ*41, RUT≈IWM*10) — a live fázisban pontosítható a valós szintekkel.
KONTRAKTUSOK = {
    "ES":  Kontraktus("ES",  "E-mini S&P 500",      "SPY", 50.0, 0.25, 10.0),
    "MES": Kontraktus("MES", "Micro E-mini S&P 500", "SPY",  5.0, 0.25, 10.0),
    "NQ":  Kontraktus("NQ",  "E-mini Nasdaq-100",   "QQQ", 20.0, 0.25, 41.0),
    "MNQ": Kontraktus("MNQ", "Micro E-mini Nasdaq", "QQQ",  2.0, 0.25, 41.0),
    "RTY": Kontraktus("RTY", "E-mini Russell 2000", "IWM", 50.0, 0.10, 10.0),
    "M2K": Kontraktus("M2K", "Micro E-mini Russell", "IWM",  5.0, 0.10, 10.0),
}

# Reális körüljárási költség (jutalék + 1 tick csúszás) kontraktusonként, oda-vissza.
# Mikróknál a jutalék ~$1-2 RT; ehhez adunk ~1 tick csúszást.
KORULJARASI_KOLTSEG_USD = {
    "ES": 4.20 + 12.50, "MES": 1.20 + 1.25,
    "NQ": 4.20 + 5.00,  "MNQ": 1.20 + 0.50,
    "RTY": 4.20 + 5.00, "M2K": 1.20 + 0.50,
}


def kontraktus(jel):
    return KONTRAKTUSOK[jel]


def koltseg(jel):
    return KORULJARASI_KOLTSEG_USD.get(jel, 3.0)
