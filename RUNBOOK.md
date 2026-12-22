# Alpaca Kereskedő Bot — Üzemeltetési útmutató

*Türelmes, alacsony-kockázatú üzemmód. A prop/gyors-hozam utat lezártuk (négy szigorú teszt, négy „nem"); ez a bot a szerény, de valódi élt viszi.*

---

## ⛔ Leállítás — A LEGFONTOSABB SZABÁLY

**Az appot NE állítsd le a napvégi zárás (kb. 21:45 CEST) előtt, ha nyitott pozíció van.**

2026-08-26-án az app 21:42-kor állt le — 3 perccel a napvégi zárás előtt. A TSLA
short éjszakára nyitva maradt, és a (akkor még DAY érvényű) stop éjfélkor lejárt:
a pozíció reggelig védtelen volt. Azóta három védelem épült be, de a szabály marad:

1. **Leállítás előtt nézd meg az oldalsáv „Vészhelyzet" dobozát** — piros, ha nyitott
   pozíció van; zöld, ha biztonságos a leállítás.
2. Ha zárni akarsz és menni: **„MINDEN POZÍCIÓ LEZÁRÁSA"** gomb, majd leállítás.
3. A bracket stopok már **GTC**-k (éjszaka is élnek), tehát a stop-védelem leállított
   app mellett is megmarad — de a trailing és a napvégi zárás NEM fut app nélkül.
4. A felügyelő (`felugyelo.py`) riaszt, ha a bot áll, de a brókernél pozíció van
   nyitva — stop nélküli pozíciónál kiemelt (🚨) riasztással.

## Napi indítás

Két terminál kell. Munkakönyvtár: `D:\Alpaca_Kereskedo_Bot`.

**1) A bot** — válaszd az egyiket:

- Felület (ajánlott): `py -m streamlit run app.py`
- Headless daemon: `py runner.py --symbols QQQ SPY IWM --live`
  (a `--live` nélkül *dry-run*: csak jelez, nem küld megbízást)

**2) A felügyelő** (külön terminál, a bot MELLETT):

- `py felugyelo.py`

Ha a botot szándékosan leállítod, a felügyelőt is állítsd le (Ctrl+C), különben riaszt, hogy a bot nem frissül.

*(Opcionális: az LLM B-ág csak akkor él, ha fut az LM Studio. Nélküle a naplóban „No models loaded" hibák jelennek meg — ez ÁRTALMATLAN, a szabály-alapú A-ág megy tovább.)*

---

## Ütemezett indulás böngésző nélkül (2026-11-14-től)

**Miért:** 73 kereskedési napból 29-en a bot 10:30 ET után indult, pedig a jelek
41%-a 10:00–10:30 között jön. A Streamlit-app ráadásul csak nyitott böngészőfüllel fut.

**Fájlok**

- `bot_inditas.bat` — elindítja a `runner.py`-t (és éles módban a felügyelőt). A
  tőzsdezárás után a runner magától kilép; hiba esetén a szkript 5-ször újraindítja.
- `utemezes_beallitas.bat` — EGYSZER kell lefuttatni: létrehozza a `KereskedoBot`
  feladatot a Feladatütemezőben (hétköznap 14:15, helyi idő).
- `utemezes_torles.bat` — az ütemezés törlése.

**Bevezetés két lépésben**

1. **Próba (alap, `ELES=0`)** — a runner csak jelez: megbízást nem küld, a brókernél
   semmit nem módosít, és külön naplóba ír (`logs\dryrun`). Futhat az éles app MELLETT.
   Egy-két nap után vesd össze a `logs\dryrun\trades_A.csv` jelöltjeit az appéval.
2. **Éles (`ELES=1` a `bot_inditas.bat`-ban)** — innentől a runner kereskedik.
   Az appot megfigyelésre és kézi zárásra továbbra is megnyithatod, de ott az
   „Éles Végrehajtás” ilyenkor **letiltva** (egypéldányos éles-zár: két éles bot
   duplán kötne). Ha az appban kereskednél, előbb állítsd le a runnert (Ctrl+C).

**Amit tudni kell**

- A gépnek 14:15-kor bekapcsolva, a felhasználónak bejelentkezve kell lennie.
- A runner beállításai a `bot_inditas.bat` elején vannak (termékek, screener, LLM).
  Alapból **LLM nélkül** fut: a 3/3-as belépésnél az AI „várj”-ja úgysem blokkol.
- A runnerben NINCS meg az app minden őre: nincs hiányzó-stop pótlás és 3 ügynökös
  LLM-elemzés. A stop a bracket része (GTC), a felügyelő a stop nélküli pozícióra riaszt.
- Hibák: `logs\runner_hiba.log` (konzolhibák) és `logs\hibak.csv`.

---

## Mi fut automatikusan (nem kell foglalkoznod vele)

- **Rekonciliáció** — a REST-alapú biztonsági háló: ha a valós idejű stream leszakad (mint 07-28-án), ~45 mp-en belül pótolja a kimaradt kilépéseket, értesít, és újracsatlakoztatja a streamet.
- **Heartbeat** — a bot életjele; ebből tudja a felügyelő, hogy él és eléri a brókert.
- **8 kockázati őr** — pozíciólimit, korreláció, session-ablak (belépés 10:00–14:00 ET, 2026-12-19 óta), earnings-blackout, napi limitek, stb.
- **Trailing stop + napvégi zárás** — a nyitott pozíciók automatikus kezelése.
- **Napi elemzés** — hétköznap este (piaczárás után) automatikusan jön egy digest a napról. Nem kell kézzel kérned.

---

## Mire számíts (reális kép)

A stratégia éle a **6/6 konfluencia-jelzésekben** van — ezek **ritkák**. Ezért:

- **Sok a flat nap** (0 kötés). Ez teljesen **NORMÁLIS**, nem hiba.
- Kevés trade, alacsony drawdown.
- Elvárás: **~0,5%/hó** nagyságrend. $2000-on ez ~$10/hó — a növekedés **befizetésből** jön, nem a hozam hajszolásából.
- Egy-egy mínuszos nap belefér; egyetlen trade eredményéből ne vonj le következtetést.

---

## Mikor avatkozz be

Alapból **hagyd dolgozni.** Csak akkor lépj közbe, ha:

- **A felügyelő riaszt** — a bot elfagyott/összeomlott, vagy a bróker nem elérhető. Nézd meg a bot terminálját, indítsd újra, ha kell.
- **Rekonciláció-figyelmeztetés** a felületen — a stream leszakadt, de a háló pótolt. Nézz rá a pozíciókra a brókernél, hogy minden stimmel.
- **A bot terminálja hibát dob és leáll** — indítsd újra (`py -m streamlit run app.py`).

---

## Kulcs-beállítások — ezeket NE piszkáld

- **min_score = 6** és **kriptó trend-szűrő BE.** A visszamérés egyértelmű: a min_score csökkentése vagy a kriptó-szűrő kikapcsolása **rontana** (a fő veszteségforrásokat hozná vissza).
- **Profit-védő:** jelenleg BE. A backtest szerint a maximális hozamhoz inkább KI (`--no-profit-vedelem`), mert levágja a nyerőket — de ha a nyereség bebiztosításának pszichés komfortja fontosabb, hagyd BE. A te döntésed.

---

## Amit lezártunk (ne térj vissza rá pénzzel)

A prop / gyors-nagy-hozam út: **négy szigorú, walk-forward teszt, négy „nem"** (fade/breakout, ORB=túlillesztés, momentum=túl vékony, pairs=nincs él). **Ne fizess eval-díjat** erre — a saját, kemény adatunk nem támogatja. A kutatószkriptek megmaradtak, ha később kíváncsi leszel, de élesbe nem visszük.

---

## Napi rutin (röviden)

1. Reggel: indítsd a botot + felügyelőt (ha nem futnak).
2. Nap közben: hagyd dolgozni; a felügyelő szól, ha baj van.
3. Este: jön az **automatikus digest** — olvasd el, ennyi.

*Pre-flight: 41 modul fordul, statikus ellenőrzések zöldek. A teljes tesztcsomag Windowson: `py -m pytest -q` (várható: ~517 zöld).*
