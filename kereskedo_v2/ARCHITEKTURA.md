# Kereskedő v2 — architektúra

A v1 egyetlen Streamlit-folyamat volt: a felület, a döntési logika és a
bróker-hívások ugyanabban a szkriptben, fentről lefelé újrafuttatva minden
interakciónál. Ez sok csendes hiba forrása volt (modulnév-árnyékolás, csak
bizonyos állapotban jelentkező bug, tesztelhetetlen UI-ba ágyazott logika).

A v2 szétválasztja a rendszert három, egymástól független rétegre. A vezérelv
ugyanaz, mint a v1-ben már bevált: **a döntési logika nem ismeri a felületet.**
Itt ezt architektúra-szinten is kikényszerítjük.

## A három réteg

```
┌─────────────────────────────┐         ┌──────────────────────────────┐
│      React kliens (FE)       │  HTTP   │      FastAPI szerver (BE)     │
│                              │◄──────► │                              │
│  App · komponensek           │  REST   │  routers/  (REST végpontok)  │
│  useLiveFeed (WebSocket)     │         │  main.py   (/ws végpont)     │
│  api.ts (REST)               │◄══════  │  hub.py    (WS elosztó)      │
│  types.ts (szerződés)        │   WS    │  engine.py (kereskedő ciklus)│
└─────────────────────────────┘  push   │  broker.py (Alpaca / mock)   │
                                         │                              │
                                         │  ┌────────────────────────┐  │
                                         │  │  core/  (v1 logika)     │  │
                                         │  │  pipeline · strategy    │  │
                                         │  │  jeloltek · orders      │  │
                                         │  │  execution · crypto     │  │
                                         │  └────────────────────────┘  │
                                         └──────────────────────────────┘
```

### 1. `core/` — a tiszta döntési logika

A v1-ből átemelt, 508 teszttel fedett modulok: `pipeline`, `strategy`,
`jeloltek`, `orders`, `execution`, `crypto`, `position_state`, `assets`,
`data_sources`. Nincs bennük UI, hálózat vagy bróker: adat megy be, döntés jön
ki. Az Alpacát lustán, függvényen belül importálják, ezért **a csomag alpaca
nélkül is betölthető** — ez a szerver tesztelhetőségének alapja.

Az egyetlen módosítás az átemeléskor: a modul-közti importok `core.` prefixet
kaptak (pl. `from core.strategy import ...`), a `data_sources` API-kulcsai
pedig környezeti változóból jönnek. A logika egyetlen sora sem változott.

### 2. `app/` — a szerverréteg

- **`broker.py`** — az EGYETLEN hely, ahol az Alpaca API él. Absztrakt
  felület (`Broker`), két megvalósítással: `MockBroker` (szintetikus, élethű
  adat) és `AlpacaBroker` (valódi paper/live). A `trading_mode` dönti el,
  melyik fut. A motor nem tudja, melyik van mögötte.
- **`engine.py`** — a kereskedési ciklus, aszinkron háttérfeladatként. A
  brókert és a `core` logikát hívja, az eredményt a hubon teszi közzé. A
  döntéseket a VALÓDI `pipeline.vegleges_dontes` és `jeloltek.megfelel` hozza.
- **`hub.py`** — WebSocket-elosztó (publish/subscribe). A motor közzétesz, a
  hub minden csatlakozott böngészőhöz eljuttatja. Egy lassú kliens nem fékezi
  a motort.
- **`routers/`** — REST-végpontok, szűk témánként (health, control, positions,
  candidates).
- **`schemas.py`** — az API-szerződés (Pydantic). Ez a közös igazság a
  klienssel.

### 3. `frontend/` — a React kliens

- **`useLiveFeed.ts`** — a valós idejű állapot egyetlen forrása. A `/ws`-re
  csatlakozik, feldolgozza a push-eseményeket, automatikusan újracsatlakozik.
- **`api.ts`** — vékony REST-kliens a vezérléshez és az első betöltéshez.
- **`types.ts`** — a `schemas.py` tükörképe. A `check_contract.py` őrzi az
  egyezést.
- **`components/`** — pozíciók, jelzés-folyam, jelöltszűrő, vezérlősáv, napló.

## Adatfolyam (egy ciklus)

1. A motor (időzítve vagy kézi „egy ciklus"-ra) lefut.
2. Lekéri a pozíciókat a brókertől → kiszámolja a P/L-t és az R-többszöröst.
3. Lefuttatja a `jeloltek` szűrőt → mi kereskedhető egyáltalán.
4. A `pipeline` döntést hoz → jelzés stop/cél szintekkel.
5. Minden lépés eredményét **közzéteszi a hubon**.
6. A hub minden csatlakozott klienshez **pusholja** az eseményt.
7. A `useLiveFeed` frissíti az állapotot → a React újrarajzol.

A kliens **soha nem kérdezget** (poll) a friss adatért — a szerver küldi.
A REST csak vezérlésre (indít/leállít) és az oldal első képére kell.

## Az API-szerződés

REST:

| Metódus | Útvonal | Válasz |
|---|---|---|
| GET | `/api/health` | `{ok, mod, kliensek, ido}` |
| GET | `/api/status` | `MotorStatusz` |
| POST | `/api/control` | `MotorStatusz` (parancs: indit/leallit/egy_ciklus) |
| GET | `/api/positions` | `Pozicio[]` |
| GET | `/api/candidates` | `Jelolt[]` |
| POST | `/api/candidates/check` | `Jelolt` (egy papír kipróbálása) |
| GET / PUT | `/api/config` | `Parameterek` (stratégia-beállítások) |
| GET / PUT | `/api/watchlist` | `Watchlist` (figyelt termékek) |
| GET | `/api/trades` | `Ugylet[]` (lezárt ügyletek) |
| GET | `/api/equity` | `EquityPont[]` (equity-görbe) |
| GET | `/api/stats` | `Statisztika` (összegzés) |

WebSocket (`/ws`), szerver → kliens push, `WsEsemeny` burokban:

| `tipus` | `data` |
|---|---|
| `statusz` | `MotorStatusz` |
| `pozíciók` | `Pozicio[]` |
| `jelzés` | `Jelzes` |
| `jelöltek` | `Jelolt[]` |
| `napló` | `{szint, szoveg}` |
| `ügylet` | `Ugylet` (egy lezárt pozíció) |

## Üzemmódok

| `TRADING_MODE` | Bróker | Pénz | Mikor |
|---|---|---|---|
| `mock` | szintetikus | nincs | fejlesztés, bemutató, teszt |
| `paper` | Alpaca paper | virtuális | integráció, éles próba |
| `live` | Alpaca live | **valódi** | éles kereskedés |

A mock-mód a kulcs: a teljes rendszer (backend + frontend) elindul és „él"
Alpaca-kulcs és -telepítés nélkül. Így fejleszthető és bemutatható a felület,
mielőtt bármi valódihoz kötnénk.

## Biztonság

Az Alpaca-kulcs **soha nem hagyja el a szervert.** A React kliens kizárólag a
saját backendünkkel beszél; a bróker-hitelesítést a backend tartja (`.env`,
ami nem kerül verziókezelőbe). A v1-ben a kulcs a felülettel egy folyamatban
volt — itt architektúra-szinten elválik.

## Mi van kész és mi hiányzik

Kész és mock-módban végponttól végpontig ellenőrzött:

- **Teljes döntési lánc**: jelöltszűrő → indikátor → pipeline → méretezés →
  stop/cél, mind a valódi core modulokkal.
- **Végrehajtás**: bracket (részvény) és market+stop (kriptó) a brókeren át.
- **Pozíciókezelés**: trailing stop, breakeven, hiányzó stop automatikus
  pótlása, stop/cél kiütés.
- **A 8 kockázati/időzítési őr bekötve** (mind a motor ciklusában, teszttel
  fedve): spread-szűrő, limit áras belépés, session-szűrő (NY 10–15:30),
  időalapú kilépés, napi veszteség/profit limit, makró-rezsim kockázati
  szorzó, korrelációs konfliktus, earnings-blackout.
- **Perzisztencia**: SQLite (döntések, ügyletek, equity-görbe, statisztika).
- **Konfiguráció és watchlist** élő szerkesztése, a motor azonnal reagál.
- **Frontend**: élő dashboard + beállítás/történet nézet.

A teljes v1 funkciófelület átültetve és bekötve (mind a motor ciklusába,
tesztekkel fedve):

- **3. szint**: napvégi zárás (EOD), abszolút napi $ profit/veszteség-stop,
  eszközosztály-váltó (Mind/Részvény/Kriptó + auto-kriptó), **LLM A/B réteg**
  (funda/kvant/kockázat ágensek, a szabály-jelzést vétózzák), élő screener,
  valós idejű trade-stream, értesítések, és az elemző eszközök
  (backtest, walk-forward, compare A/B, attribution) REST-végpontként.

Az `AlpacaBroker`, `AlpacaData`, `AlpacaScreener`, `AlpacaTradeStream` és az
LLM valódi API-kódja megvan, de **éles kapcsolaton még nem futott** — ezt
paper-számlán / futó LM Studióval kell először kipróbálni. Hátralévő:

- **Éles integráció-teszt** paper-számlán és futó LLM-mel (a mock-lánc
  bizonyított; az élő API- és LLM-válaszok alakját kell valós hívásokkal
  egyeztetni).
- **Hitelesítés**, ha nem csak lokálisan fut.
