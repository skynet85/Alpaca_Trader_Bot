# crypto.py
# KRIPTÓ-KERESKEDÉS — a részvényektől ELTÉRŐ szabályok egy helyen.
#
# Miben más a kriptó (és miért kell külön kezelni):
#   - 24/7 kereskedés  -> nincs session-ablak, piaczárás, napvégi zárás, PDT
#   - NINCS short       -> csak long (a szabály ELADÁS jelzését kihagyjuk)
#   - TÖRT mennyiség    -> 0.001 BTC is vehető (nem egész darab)
#   - GTC megbízás      -> a DAY nem támogatott kriptóra
#   - NINCS bracket     -> a belépés market, a stop KÜLÖN megbízás
#   - szimbólumformátum -> "BTC/USD", nem "BTC"
#
# A stratégia LOGIKÁJA (pontozó, ATR-stop, trailing) változatlanul érvényes —
# csak a végrehajtási keret más. Ezért a stratégiát nem duplikáljuk.

from datetime import datetime, timedelta

import pandas as pd

# A '/' a kriptó-szimbólum biztos jele az Alpacánál (BTC/USD, ETH/USD).
CRYPTO_ASSETS = {
    "BTC/USD": "Bitcoin",
    "ETH/USD": "Ethereum",
    "SOL/USD": "Solana (magas volatilitás)",
    "LTC/USD": "Litecoin",
    "BCH/USD": "Bitcoin Cash",
    "AVAX/USD": "Avalanche (magas volatilitás)",
    "LINK/USD": "Chainlink",
    "UNI/USD": "Uniswap",
    "AAVE/USD": "Aave",
    "DOT/USD": "Polkadot",
}


def is_crypto(symbol):
    """Kriptó-szimbólum? (BTC/USD formátum a '/' jellel.)"""
    return isinstance(symbol, str) and "/" in symbol


_kripto_cache = {}


def elerheto_kriptok(trading_client, csak_usd=True, ttl=6 * 3600):
    """
    A brókernél TÉNYLEGESEN kereskedhető kriptó-párok — nem beégetett lista.

    MIÉRT DINAMIKUS: a kínálat változik (új párok jönnek, régiek eltűnnek), és a
    beégetett listám csak 10 párt tartalmazott, miközben az Alpaca lényegesen
    többet kínál. Így mindig az aktuális, valóban kereskedhető készletet látod.

    csak_usd: csak a USD-párok (BTC/USD). A kereszt-párok (BTC/ETH) likviditása
    gyengébb és a méretezés is bonyolultabb.
    Visszaad: rendezett szimbólumlista; hiba esetén a beégetett tartaléklista.
    """
    import time
    kulcs = f"kriptok_{csak_usd}"
    b = _kripto_cache.get(kulcs)
    if b and (time.time() - b[0]) < ttl:
        return b[1]

    try:
        from alpaca.trading.requests import GetAssetsRequest
        from alpaca.trading.enums import AssetClass, AssetStatus
        eszkozok = trading_client.get_all_assets(GetAssetsRequest(
            asset_class=AssetClass.CRYPTO, status=AssetStatus.ACTIVE))
        lista = []
        for a in eszkozok:
            s = getattr(a, "symbol", "")
            if not is_crypto(s) or not getattr(a, "tradable", False):
                continue
            if csak_usd and not s.endswith("/USD"):
                continue
            lista.append(s)
        lista = sorted(set(lista))
        if lista:
            _kripto_cache[kulcs] = (time.time(), lista)
            return lista
    except Exception:
        pass
    return sorted(CRYPTO_ASSETS.keys())      # tartalék: a beégetett lista


def fetch_crypto_bars(symbol, days, timeframe_str, end=None, api_key=None, secret_key=None):
    """
    Kriptó gyertyák — a StockHistoricalDataClient helyett a crypto klienssel.
    A kimenet ugyanolyan alakú (timestamp, open, high, low, close, volume),
    így az add_indicators és a teljes stratégia változtatás nélkül működik rajta.
    """
    from alpaca.data.historical.crypto import CryptoHistoricalDataClient
    from alpaca.data.requests import CryptoBarsRequest
    from alpaca.data.timeframe import TimeFrame, TimeFrameUnit

    tf = {"day": TimeFrame.Day, "hour": TimeFrame.Hour,
          "15min": TimeFrame(15, TimeFrameUnit.Minute),
          "minute": TimeFrame.Minute}[timeframe_str]
    client = CryptoHistoricalDataClient(api_key=api_key, secret_key=secret_key)
    start = datetime.now() - timedelta(days=days)
    kerés = CryptoBarsRequest(symbol_or_symbols=symbol, timeframe=tf, start=start, end=end)
    df = client.get_crypto_bars(kerés).df
    if df is None or df.empty:
        return pd.DataFrame()
    return df.reset_index()


def crypto_qty(cash, price, atr, risk_pct=1.0, sl_atr=2.0, max_position_pct=25.0,
               min_qty=0.0001, kerekites=6):
    """
    TÖRT pozícióméret kriptóra. A részvény risk_based_qty egész darabot ad —
    kriptónál ez elrontaná a méretezést (egy egész BTC ~$100k+).

    A kockázat-alapú méret és a kitettség-limit közül a KISEBBIK nyer, mint
    részvénynél; csak a kerekítés tört.
    Visszaad: (qty, kitettseg_limit_vagta_e)
    """
    if atr is None or pd.isna(atr) or atr <= 0 or price <= 0:
        return 0.0, False
    risk_amount = cash * (risk_pct / 100.0)
    risk_per_unit = sl_atr * atr
    kockazat_qty = risk_amount / risk_per_unit if risk_per_unit > 0 else 0.0
    max_qty = (cash * (max_position_pct / 100.0)) / price
    qty = round(min(kockazat_qty, max_qty), kerekites)
    if qty < min_qty:
        return 0.0, (max_qty < kockazat_qty)
    return qty, (max_qty < kockazat_qty)


def crypto_belepes_engedelyezett(dontes):
    """
    Kriptóra CSAK long (VÉTEL) megengedett — nincs short.
    Visszaad: (engedélyezett, indoklás)
    """
    if dontes == "ELADÁS":
        return False, "kriptó nem shortolható (csak long)"
    return True, ""


def submit_crypto_market(trading_client, symbol, qty):
    """
    Kriptó piaci VÉTEL, GTC időben-érvényességgel (a DAY nem támogatott).
    A kriptó nem támogat bracket megbízást, ezért a stopot KÜLÖN kezeljük.
    """
    from alpaca.trading.requests import MarketOrderRequest
    from alpaca.trading.enums import OrderSide, TimeInForce
    trading_client.submit_order(MarketOrderRequest(
        symbol=symbol, qty=round(float(qty), 6), side=OrderSide.BUY,
        time_in_force=TimeInForce.GTC))
    return True


def submit_crypto_stop(trading_client, symbol, qty, stop_price):
    """
    KÜLÖN stop-loss megbízás kriptó long pozícióhoz (eladási stop a bróker oldalán).
    Ez ad valódi védelmet 24/7, kikapcsolt app mellett is. Hiba esetén False.
    """
    from alpaca.trading.requests import StopOrderRequest
    from alpaca.trading.enums import OrderSide, TimeInForce
    from core.strategy import ar_tizedesek
    try:
        # FIGYELEM: itt NEM szabad fixen 2 tizedesre kerekíteni. A pipeline
        # gondosan kiszámolt, árszinthez igazított stopját ($0,4088) a 2 tizedes
        # visszakerekítené a belépési árra ($0,41) — vagyis a védelem elveszne.
        trading_client.submit_order(StopOrderRequest(
            symbol=symbol, qty=round(float(qty), 6), side=OrderSide.SELL,
            time_in_force=TimeInForce.GTC,
            stop_price=round(float(stop_price),
                             ar_tizedesek(stop_price, crypto=True))))
        return True
    except Exception:
        return False
