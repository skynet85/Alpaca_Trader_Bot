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
