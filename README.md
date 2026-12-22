# Alpaca Kereskedő Bot

Napon belüli (intraday), szabályalapú trendkövető kereskedő bot amerikai részvényekre
és ETF-ekre, [Alpaca](https://alpaca.markets) papír-számlához. Python, Streamlit-felület,
fejléc nélküli (headless) futtató, opcionális helyi LLM-vétó.

> **English summary.** Rule-based intraday trend-following bot for US stocks/ETFs on an
> Alpaca *paper* account. 15-minute bars, MACD trigger confirmed by hard gates (ADX, ATR
> percentile, volume) and three directional votes (SMA50, SMA200, RSI), ATR-based
> bracket orders, breakeven + chandelier trailing, end-of-day flat. Includes a Streamlit
> app, a headless runner, a watchdog, backtests and 830+ tests. Code comments and docs
> are in Hungarian. **Not investment advice — educational/research use only.**

> ⚠️ **Nem befektetési tanács.** A kód papír-számlára készült, oktatási és kutatási
> céllal. A tőzsdei kereskedés a tőke elvesztéséhez vezethet. A múltbeli (főleg a
> szimulált) teljesítmény nem garancia a jövőre. Használat saját felelősségre.

---

## Hogyan működik (röviden)

```
termékkör → jelöltszűrő → szabály-jel → irány 3/3 → AI-vétó → kiosztás → végrehajtás → kilépés
```

| Lépés | Szabály |
|---|---|
| **Jelöltszűrő** | forgalom ≥ $20M / gyertya, ár ≥ $5, ATR az ár 0,45–4%-a |
| **Trigger** | MACD-kereszt a lezárt 15 perces gyertyán |
| **Kemény kapuk** | ADX, ATR-percentilis, relatív forgalom |
| **Irány** | SMA50, SMA200, RSI — mindhárom egyirányú (3/3) |
| **Idő** | új belépés csak NY 10:00–14:00 között; gyorsjelentés körül tiltás (az alaptermék tiltását a tőkeáttételes ETF-ek is öröklik); adathiánynál tilt (fail-closed) |
| **AI-vétó** | opcionális helyi LLM (LM Studio); ellentétes irányú válasz blokkol |
| **Kiosztás** | pontszám-rangsor, max. 3 egyidejű pozíció, korreláció-őr (azonos alaptermék, \|ρ\| ≥ 0,97) |
| **Végrehajtás** | limit a középáron, GTC bracket; spread ≤ 10% ATR, elmozdulás ≤ 50% ATR; 90 mp alatt nem teljesült belépő törölve |
| **Kockázat** | 1% célkockázat, 25% kitettségi plafon; stop 2×ATR, cél 4×ATR (2R) |
| **Kilépés** | breakeven +1R-nél, chandelier trailing 3×ATR, profit-védő, napvégi zárás 25 perccel zárás előtt |

Részletek: [`STRATEGIA.md`](STRATEGIA.md) · üzemeltetés: [`RUNBOOK.md`](RUNBOOK.md).

---

## Telepítés

```bash
python -m venv venv
venv\Scripts\activate          # Windows  (Linux/macOS: source venv/bin/activate)
pip install -r requirements.txt
copy .env.example .env         # Linux/macOS: cp .env.example .env
```

A `.env`-be írd be az Alpaca **papír**-számla kulcsait. A többi kulcs opcionális
(FRED, Finnhub, Telegram, SMTP) — nélkülük a bot fut, csak az adott kiegészítő funkció alszik.
A `.env` a `.gitignore`-ban van, soha ne kerüljön verziókezelésbe.

## Használat

| Parancs | Mit csinál |
|---|---|
| `streamlit run app.py` | Kereskedő felület (elemzés, döntés, végrehajtás) |
| `python runner.py --symbols QQQ SPY IWM` | Headless futtató — `--live` nélkül csak jelez (dry-run) |
| `python felugyelo.py` | Felügyelő: riaszt, ha a bot áll, de pozíció van nyitva |
| `streamlit run dashboard.py --server.port 8502` | Monitor (equity, döntések, hibák) |
| `streamlit run simulator.py --server.port 8503` | Múltbeli visszajátszás |
| `python backtest.py --symbol QQQ --days 365` | Backtest |
| `python walkforward.py --symbol QQQ --days 720` | Túlillesztés-ellenőrzés |
| `python -m pytest tests` | Tesztek |

Windows-ütemezés (hétköznap automatikus indítás): `utemezes_beallitas.bat`, lásd a RUNBOOK-ot.

## Felépítés

```
strategy.py        A kereskedési logika egyetlen forrása (indikátorok, pontozás,
                   belépési ablak, blackout, trailing) — élő futás és backtest közös
pipeline.py        Kanonikus döntési lánc (jel → irány → vétó)
jeloltek.py        Jelöltszűrő (forgalom, ár, ATR-sáv)
execution.py       Megbízás-kezelés (limit, bracket, drift- és spread-szűrő)
assets.py          Termékkör, alaptermék- és inverz-térkép
data_sources.py    FRED makró-rezsim, Finnhub gyorsjelentés-naptár (fail-closed)
app.py / runner.py Streamlit-felület / headless futtató
felugyelo.py       Watchdog · eles_zar.py: egypéldányos éles zár
trade_stream.py    Valós idejű kitöltés-értesítés (WebSocket) + REST-egyeztetés
trade_logger.py    Naplózás CSV-be (logs/ — nincs verziókezelve)
backtest*.py       Visszamérések · walkforward.py: validáció
tests/             830+ teszt (hálózat és API-kulcs nélkül futnak)
kereskedo_v2/      Kísérleti FastAPI + frontend változat (külön projekt)
```

## Fontos tudnivalók

- **Adat:** ingyenes Alpaca csomagon valós időben csak IEX-adat jön (a forgalom kis része);
  ez a spread- és drift-szűrők kalibrálását befolyásolja.
- **PDT-szabály:** $25 000 alatti éles számlán 5 naponként csak 3 daytrade engedélyezett.
- **Biztonság:** a kulcsok csak a helyi `.env`-ben vannak; a kódban nincs beégetett titok.

## Licenc

[MIT](LICENSE) — a licenc pénzügyi felelősségkizárást is tartalmaz.
