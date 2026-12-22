# assets.py
# Daytrade-re alkalmas, MAGAS LIKVIDITÁSÚ eszközök (szűk spread, nagy volumen).
# Daytradingnél a likviditás kritikus: illikvid papíron a spread + slippage
# felemészti a kis napi profitcélt.

TRADABLE_ASSETS = {
    # --- Index ETF-ek (a daytrade gerince: legszűkebb spread, legnagyobb volumen) ---
    "QQQ": "Nasdaq-100 ETF (fő fókusz, tech)",
    "SPY": "S&P 500 ETF (piaci benchmark)",
    "IWM": "Russell 2000 ETF (kisvállalatok)",
    "DIA": "Dow Jones ETF (blue chip)",

    # --- Szektor ETF-ek (rotációs lehetőségek, jó likviditás) ---
    "XLK": "Technológiai szektor ETF",
    "XLF": "Pénzügyi szektor ETF",
    "XLE": "Energia szektor ETF",

    # --- Nyersanyag / kötvény ETF-ek (részvényekkel gyengén korreláló diverzifikáció) ---
    "GLD": "Arany ETF (SPDR Gold Trust)",
    "SLV": "Ezüst ETF (iShares Silver)",
    "TLT": "20+ éves USA államkötvény ETF",

    # --- Mega-cap részvények (nagy volumen, napi mozgás) ---
    "AAPL": "Apple Inc.",
    "MSFT": "Microsoft Corp.",
    "NVDA": "NVIDIA Corp. (magas volatilitás)",
    "AMZN": "Amazon.com Inc.",
    "META": "Meta Platforms Inc.",
    "GOOGL": "Alphabet Inc.",
    "TSLA": "Tesla Inc. (magas volatilitás)",
    "AMD": "Advanced Micro Devices (magas volatilitás)",
}

# KORRELÁCIÓS CSOPORTOK — az egy csoportba tartozó termékek gyakorlatilag
# ugyanarra fogadnak. Több pozíció ugyanabból a csoportból NEM diverzifikáció,
# hanem többszörözött azonos kitettség (pl. QQQ + SPY + XLK = 3x US-tech).
KORRELACIOS_CSOPORTOK = {
    "US_INDEX":  ["QQQ", "SPY", "IWM", "DIA", "XLK"],
    "MEGA_TECH": ["AAPL", "MSFT", "NVDA", "AMZN", "META", "GOOGL", "AMD", "TSLA"],
    "NEMESFEM":  ["GLD", "SLV"],
    "ENERGIA":   ["XLE"],
    "PENZUGY":   ["XLF"],
    "KOTVENY":   ["TLT"],
}

# ALAPTERMÉK-TÉRKÉP — a tőkeáttételes és inverz ETF-ek, valamint a többes
# részvényosztályok ugyanarra az alaptermékre fogadnak, mint a "sima" párjuk.
#   termék -> az alaptermék képviselője (ezen keresztül számít a csoporttagság is)
#
# MIÉRT KELL (valós esetek):
#   2026-10-28  SOXS short + SOXL long ugyanabban a másodpercben: MINDKETTŐ a
#               félvezetők emelkedésére fogad (a SOXS inverz) — kétszeres kitettség.
#   2026-10-30  TQQQ short + QQQ short egy másodpercen belül: ugyanaz a Nasdaq-100.
#   A régi csoport-lista csak a 2026 nyári termékkörre készült — a screener óta
#   kötött papírok többsége egyik csoportban sem szerepelt, így a szűrő nem fogta.
# Az ismeretlen párokat (pl. új tőkeáttételes termékek) a hozam-korreláció
# fogja meg (strategy.hozam_korrelacio) — ez a térkép a biztos, adatfüggetlen alap.
ALAPTERMEK = {
    # Nasdaq-100
    "QQQM": "QQQ", "TQQQ": "QQQ", "QLD": "QQQ", "SQQQ": "QQQ", "QID": "QQQ", "PSQ": "QQQ",
    # S&P 500
    "VOO": "SPY", "IVV": "SPY", "SPLG": "SPY", "SPXL": "SPY", "UPRO": "SPY", "SSO": "SPY",
    "SPXS": "SPY", "SPXU": "SPY", "SDS": "SPY", "SH": "SPY",
    # Russell 2000
    "TNA": "IWM", "UWM": "IWM", "TZA": "IWM", "TWM": "IWM", "RWM": "IWM",
    # Dow Jones
    "UDOW": "DIA", "DDM": "DIA", "SDOW": "DIA", "DXD": "DIA", "DOG": "DIA",
    # Félvezető ETF-ek
    "SMH": "SOXX", "SOXL": "SOXX", "SOXS": "SOXX",
    # Szektor ETF-ek tőkeáttételes párjai
    "TECL": "XLK", "TECS": "XLK", "FAS": "XLF", "FAZ": "XLF", "ERX": "XLE", "ERY": "XLE",
    # Nemesfém, kötvény
    "IAU": "GLD", "UGL": "GLD", "GLL": "GLD", "AGQ": "SLV", "ZSL": "SLV",
    "TMF": "TLT", "TMV": "TLT", "TBT": "TLT",
    # Részvényosztályok és egyedi részvényes tőkeáttételes ETF-ek
    "GOOG": "GOOGL", "TSLL": "TSLA", "NVDL": "NVDA", "MSTU": "MSTR", "MSTX": "MSTR",
    "MSTZ": "MSTR",
    # Egyedi részvényes tőkeáttételes / inverz ETF-ek (2026-12-17: MUU a MU
    # gyorsjelentés-napján nyitott, mert a tiltás nem öröklődött)
    "MUU": "MU", "NVDU": "NVDA", "NVD": "NVDA", "NVDS": "NVDA",
    "TSLQ": "TSLA", "TSLS": "TSLA", "AMDL": "AMD", "AAPU": "AAPL", "AMZU": "AMZN",
    "METU": "META", "MSFU": "MSFT", "GGLL": "GOOGL", "CONL": "COIN", "PLTU": "PLTR",
    # Bitcoin (spot és határidős ETF-ek, kriptó)
    "IBIT": "BTC/USD", "FBTC": "BTC/USD", "BITB": "BTC/USD", "ARKB": "BTC/USD",
    "GBTC": "BTC/USD", "BITO": "BTC/USD", "BITX": "BTC/USD", "SBIT": "BTC/USD",
    # Ether
    "ETHA": "ETH/USD", "FETH": "ETH/USD", "ETHE": "ETH/USD",
}

# INVERZ termékek — csak az indoklás szövegéhez (a szűrő iránytól függetlenül tilt:
# az azonos alaptermékre nyitott második pozíció vagy dupláz, vagy kioltja az elsőt).
INVERZ = {"SQQQ", "QID", "PSQ", "SPXS", "SPXU", "SDS", "SH", "TZA", "TWM", "RWM",
          "SDOW", "DXD", "DOG", "SOXS", "TECS", "FAZ", "ERY", "GLL", "ZSL", "TMV", "TBT",
          "MSTZ", "SBIT", "NVD", "NVDS", "TSLQ", "TSLS"}

# Index / szektor / árupiaci alaptermékek — ezeknek nincs gyorsjelentése, ezért
# a blackout-öröklés (data_sources.earnings_blackout_dontes) kihagyja őket.
INDEX_ALAPTERMEKEK = {"QQQ", "SPY", "IWM", "DIA", "SOXX", "XLK", "XLF", "XLE",
                      "GLD", "SLV", "TLT"}
