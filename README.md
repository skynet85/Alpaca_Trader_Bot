# Alpaca Kereskedő Bot

[![Tesztek](https://github.com/skynet85/Alpaca_Trader_Bot/actions/workflows/tesztek.yml/badge.svg)](https://github.com/skynet85/Alpaca_Trader_Bot/actions/workflows/tesztek.yml)
[![CodeQL](https://github.com/skynet85/Alpaca_Trader_Bot/actions/workflows/codeql.yml/badge.svg)](https://github.com/skynet85/Alpaca_Trader_Bot/actions/workflows/codeql.yml)

Napon belüli (intraday), szabályalapú trendkövető kereskedő bot amerikai részvényekre
és ETF-ekre, [Alpaca](https://alpaca.markets) papír-számlához. Python, Streamlit-felület,
böngésző nélküli (headless) futtató, opcionális helyi LLM-vétó.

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

Részletek: [`docs/STRATEGIA.md`](docs/STRATEGIA.md) · üzemeltetés: [`docs/RUNBOOK.md`](docs/RUNBOOK.md).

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
| `streamlit run kutatas/simulator.py --server.port 8503` | Múltbeli visszajátszás |
| `python backtest.py --symbol QQQ --days 365` | Backtest |
| `python kutatas/walkforward.py --symbol QQQ --days 720` | Túlillesztés-ellenőrzés |
| `python -m pytest tests` | Tesztek (pytest nélkül: `python run_tests.py`) |

Windows-ütemezés (hétköznap automatikus indítás): `utemezes_beallitas.bat`, lásd a RUNBOOK-ot.

## Felépítés

```
.                    AZ ÉLŐ BOT — csak az, ami a kereskedéshez kell
├─ app.py              Streamlit-felület
├─ runner.py           headless futtató
├─ felugyelo.py        watchdog · eles_zar.py: egypéldányos éles zár
├─ dashboard.py        monitor
├─ strategy.py         a kereskedési logika egyetlen forrása (élő és backtest közös)
├─ pipeline.py         kanonikus döntési lánc (jel → irány → vétó)
├─ jeloltek.py         jelöltszűrő (forgalom, ár, ATR-sáv)
├─ execution.py        megbízás-kezelés (limit, bracket, drift- és spread-szűrő)
├─ assets.py           termékkör, alaptermék- és inverz-térkép
├─ data_sources.py     FRED makró-rezsim, Finnhub gyorsjelentés-naptár (fail-closed)
├─ trade_stream.py     valós idejű kitöltés-értesítés · rekonciliacio.py: REST-egyeztetés
├─ trade_logger.py     naplózás a logs/ mappába (nincs verziókezelve)
├─ backtest.py         a közös backtest-motor (az app is használja)
├─ *.bat               Windows-indítás és ütemezés
├─ kutatas/            backtest-változatok, walk-forward, szimulátor, A/B-kiértékelés
├─ tests/              830+ teszt (hálózat és API-kulcs nélkül futnak)
├─ docs/               STRATEGIA.md, RUNBOOK.md
├─ eszkozok/           segédscriptek (commit, MCP-bekötés)
└─ .github/            automatikus tesztek, CodeQL kódellenőrzés, Dependabot
```

A kutatási scriptek a gyökérből is futtathatók: `python kutatas/backtest_portfolio.py`.

## Fontos tudnivalók

- **Adat:** ingyenes Alpaca csomagon valós időben csak IEX-adat jön (a forgalom kis része);
  ez a spread- és drift-szűrők kalibrálását befolyásolja.
- **Daytrade-szabály (USA):** a $25 000-os PDT-minimumot és a daytrade-számlálást a FINRA
  2026. június 4-től napközbeni margin-követelmény váltotta fel; a brókerek 2027. október
  20-ig állhatnak át ([FINRA 26-10](https://www.finra.org/rules-guidance/notices/26-10)).
- **Biztonság:** a kulcsok csak a helyi `.env`-ben vannak; a kódban nincs beégetett titok.

## Licenc

[MIT](LICENSE) — a licenc pénzügyi felelősségkizárást is tartalmaz.
