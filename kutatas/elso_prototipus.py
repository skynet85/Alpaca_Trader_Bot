import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
import os
from dotenv import load_dotenv
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame
from datetime import datetime, timedelta

# 1. Kulcsok betöltése és kliensek inicializálása (.env-ből, nem kódba égetve!)
load_dotenv()
API_KEY = os.getenv("ALPACA_API_KEY")
SECRET_KEY = os.getenv("ALPACA_SECRET_KEY")

if not API_KEY or not SECRET_KEY:
    raise RuntimeError("Hiányzó Alpaca kulcsok! Állítsd be őket a .env fájlban.")

data_client = StockHistoricalDataClient(api_key=API_KEY, secret_key=SECRET_KEY)

# A fő termék a Nasdaq, amit a részvénypiacon a QQQ ETF-fel modellezünk
symbol = "QQQ" 

# 2. Adatok lekérése (Daytradinghez finomabb, 1 órás idősíkot használunk az elmúlt 14 napra)
start_date = (datetime.now() - timedelta(days=14)).strftime('%Y-%m-%d')
request_params = StockBarsRequest(
    symbol_or_symbols=symbol,
    timeframe=TimeFrame.Hour, 
    start=start_date 
)
bars = data_client.get_stock_bars(request_params)
df = bars.df.copy()

# 3. VOLUMEN PROFIL SZÁMÍTÁSA
precision = 1.0 
df['price_level'] = (df['close'] / precision).round() * precision
profile = df.groupby('price_level')['volume'].sum()

# Point of Control (POC) megkeresése
poc_price = profile.idxmax()
poc_volume = profile.max()

print(f"\n--- SMC VOLUMEN PROFIL ELEMZÉS ({symbol} - Nasdaq-100 ETF) ---")
print(f"Vizsgált időszak: Elmúlt 14 nap (Órás gyertyák)")
print(f"Legerősebb intézményi árszint (POC): {poc_price} USD (Volumen: {poc_volume:,.0f} db részvény)")

# 4. Kereskedési logika Smart Money (SMC) alapokon
latest_close = df['close'].iloc[-1]
print(f"Jelenlegi ár: {latest_close} USD")

if latest_close > poc_price:
    print("Állapot: Az ár a POC felett van. Bikapiac (Uptrend).")
    print("Logika: A POC egy erős TÁMASZ. Várjuk meg, amíg az ár visszateszteli (visszaesik) a POC-hoz, és ott nyissunk LONG (vételi) pozíciót.")
elif latest_close < poc_price:
    print("Állapot: Az ár a POC alatt van. Medvepiac (Downtrend).")
    print("Logika: A POC egy erős ELLENÁLLÁS. Várjuk meg, amíg az ár visszateszteli (felmegy) a POC-hoz, és ott nyissunk SHORT (eladási) pozíciót.")
else:
    print("Állapot: Az ár pontosan a POC szintjén mozog (Egyensúlyi zóna).")