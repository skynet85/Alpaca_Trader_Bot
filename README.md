# Alpaca Kereskedő Bot

Kvantitatív + LLM-alapú kereskedési platform Alpaca papírszámlához. A rendszer
**két döntési ágat futtat párhuzamosan** és mindkettőt naplózza, hogy mérhető legyen,
melyik hoz jobb döntéseket:

- **A ág** — backtestelt, pontozó (konfluencia) szabályrendszer, az LLM vétójogával
- **B ág** — tiszta LLM-döntés (három ügynök láncolata)

> ⚠️ **Ez nem befektetési tanács.** A kód papírkereskedésre készült. Éles tőke előtt
> hosszabb papír-forward teszt és walk-forward validáció erősen ajánlott.
> A múltbeli teljesítmény nem garancia a jövőre.

---

## 1. Telepítés

```bash
python -m venv venv
venv\Scripts\activate            # Windows
pip install -r requirements.txt
```

> **Fontos:** a projekt `venv`-jében eredetileg nem volt telepítve a `streamlit`,
> `plotly` és `streamlit-autorefresh`. A `requirements.txt` ezt orvosolja.

### API-kulcsok

Hozz létre egy `.env` fájlt a projekt gyökerében:

```ini
# Kötelező — Alpaca papírszámla (https://alpaca.markets)
ALPACA_API_KEY=...
ALPACA_SECRET_KEY=...

# Opcionális — ingyenes külső adatforrások (nélkülük is fut a bot)
FRED_API_KEY=            # https://fredaccount.stlouisfed.org/apikeys
FINNHUB_API_KEY=         # https://finnhub.io/register

# Kockázatkezelési alapértékek
MAX_POSITION_PCT=10
STOP_LOSS_PCT=2
TAKE_PROFIT_PCT=4
```

A `.env` és a `logs/` a `.gitignore`-ban van — kulcs sosem kerül verziókezelésbe.

### LLM (B ág)

A B ág egy helyi [LM Studio](https://lmstudio.ai) szerverre csatlakozik
(`http://localhost:1234/v1`). Ha nem fut, az A ág és a backtest ettől függetlenül működik.

---

## 2. Használat

| Parancs | Mit csinál |
|---|---|
| `streamlit run app.py` | A kereskedő alkalmazás (elemzés, A/B döntés, végrehajtás) |
| `streamlit run dashboard.py --server.port 8502` | Monitor-felület a futásokhoz |
| `python backtest.py --symbol QQQ --days 365` | Stratégia backtestelése |
| `python walkforward.py --symbol QQQ --days 720` | Túlillesztés-ellenőrzés |
| `python compare.py --simulate` | Az A/B kísérlet kiértékelése |
| `streamlit run simulator.py --server.port 8503` | **Szimulátor** — múltbeli visszajátszás élethűen |
| `python runner.py --symbols QQQ SPY` | **Headless futtató** (böngésző nélkül; `--live` nélkül dry-run) |
| `python attribution.py` | **Szabály-attribúció** — melyik szavazat ér valamit |
| `python run_tests.py` | Teszt-készlet (pytest nélkül is fut) |

### Ajánlott munkafolyamat

1. **Backtest** — `python backtest.py --symbol QQQ --days 365 --min-score 4`
   Próbáld több küszöbbel (3–6), nézd a Sharpe-t és a max visszaesést.
2. **Walk-forward** — `python walkforward.py --symbol QQQ --days 720`
   Ha az OOS eredmény negatív vagy sokkal gyengébb az IS-nél: **túlillesztés**, ne kereskedj vele.
3. **Papír-szimuláció** — indítsd az `app.py`-t piaci órákban, hagyd gyűlni a naplót.
4. **Kiértékelés** — `python compare.py --simulate`, legalább 30 trade után.

---

## 3. Architektúra

```
strategy.py       A kereskedési logika EGYETLEN forrása (indikátorok, pontozás,
                  trailing stop, session-ablak, blackout, tőke-kalkulátor).
                  Ezt használja a backtest ÉS az élő app — amit mérsz, az fut.
backtest.py       Esemény-alapú backtest motor + mérőszámok
walkforward.py    Gördülő tanító/teszt validáció (túlillesztés-ellenőrzés)
compare.py        Az A/B naplók kiértékelése, R-alapú összehasonlítás
app.py            Streamlit kereskedő felület (A/B döntés + végrehajtás)
dashboard.py      Streamlit monitor (equity, döntések, LLM-napló, hibák)
data_sources.py   FRED makró-rezsim, Finnhub naptár és szentiment
broker_info.py    Eszköz-ellenőrzés (shortolható?), kereskedési naptár, screener
trade_stream.py   WebSocket trade_updates — valós idejű kitöltés-értesítés
notifications.py  Telegram / e-mail értesítések
connection.py     LM Studio kapcsolat az ügynökökhöz
trade_logger.py   Teljes naplózás CSV-be
position_state.py Nyitott pozíciók állapota (belépési ATR, szélsőérték)
config.py         Kulcsok és beállítások, assets.py: kereskedhető eszközök
tests/            Teszt-készlet (94 teszt)
```

### A belépési szabály (A ág)

**Trigger:** MACD-kereszteződés. Utána 6 szabály szavaz, és a belépéshez a pontszámnak
el kell érnie a küszöböt (alapból 4/6):

1. Trend (ár az SMA50 jó oldalán) · 2. Nagy idősík (SMA200) · 3. ADX > 20 (van trend)
4. RSI-szűrő (nem túlvett/túladott) · 5. Volumen az átlag felett · 6. Egészséges volatilitás-rezsim

### Kockázatkezelés

- **Pozícióméret:** a tőke fix %-át kockáztatjuk a stop-távolságig (ATR-alapú)
- **Kilépés:** ATR-alapú stop + cél, **chandelier trailing stop**, **breakeven +1R-nél**
- **Napi limitek:** profitcél és max veszteség — elérve aznap nincs új belépés
- **Kemény kapuk:** piac zárva · PDT-limit · meglévő pozíció · pozíció-limit ·
  session-ablak (NY 10:00–15:30) · esemény-blackout · pánik rezsim (magas VIX)

---

## 4. Amit tudni érdemes

**Adatkorlát.** Az ingyenes Alpaca csomag valós időben csak az IEX adatait adja
(a forgalom ~2%-a), a teljes SIP-adat 15 perces késéssel jön. Ezért ingyenes
csomagon **az 1 órás idősík ajánlott**, nem a 15 perces.

**Tőkeigény.** A napi profitcélhoz szükséges tőkét az oldalsáv kalkulátora becsli.
A **PDT-szabály** miatt 25 000 USD alatt 5 kereskedési naponként csak 3 daytrade
fér bele — napi kereskedéshez gyakorlatilag minimum $25 000 kell.

**A backtest nem jóslat.** Reális slippage-dzsel számol, de a jövő nem a múlt.
Egy jó backtest szükséges, de nem elégséges feltétel.

**Naplók.** Minden futás a `logs/` mappába kerül: `trades_A.csv`, `trades_B.csv`
(döntések + indikátor-pillanatkép + pontszám), `llm_valaszok.csv`, `equity.csv`, `hibak.csv`.
