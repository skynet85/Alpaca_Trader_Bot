# Kereskedő v2 — server/kliens

A Streamlit-alapú kereskedő bot server/kliens újratervezése: **FastAPI**
backend + **React (TypeScript)** frontend, valós idejű **WebSocket**
frissítéssel. A döntési logika a v1-ből átemelt, 508 teszttel fedett `core`
csomag.

Teljes, futó alkalmazás: a döntés → végrehajtás → pozíciókezelés → perzisztencia
lánc mock-módban végponttól végpontig működik és ellenőrzött. Az élesítéshez
elég a `TRADING_MODE` átállítása. Amit még paper-számlán kell kipróbálni, azt az
`ARCHITEKTURA.md` „Mi van kész és mi hiányzik" szakasza sorolja fel.

> Mock-módban minden funkció él Alpaca nélkül is: a motor a valódi pipeline-t
> futtatja szintetikus árakon, nyit és zár pozíciókat, mozgatja a stopokat, és
> menti az ügyleteket. A dashboard így azonnal „élő".

## Gyors indítás (mock mód — nem kell Alpaca)

### 1. Backend

```bash
cd backend
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                 # marad TRADING_MODE=mock
uvicorn app.main:app --reload                        # http://localhost:8000
```

Ellenőrzés: nyisd meg a `http://localhost:8000/docs` címet — ott az összes
végpont kipróbálható.

### 2. Frontend

```bash
cd frontend
npm install
npm run dev                                          # http://localhost:5173
```

Nyisd meg a `http://localhost:5173` címet. Kattints az **Indít** gombra: a
motor elindul, és a pozíciók, jelzések, jelöltek élőben frissülnek WebSocketen.

## Élesítés (paper vagy live)

A `backend/.env`-ben:

```
TRADING_MODE=paper          # vagy: live
ALPACA_API_KEY=...
ALPACA_SECRET_KEY=...
```

Ehhez a `pip install alpaca-py` is kell (a requirements tartalmazza). Ha a
kulcs hiányzik vagy hibás, a backend biztonságosan visszaesik mock-módba, és
ezt a felület jelzi — a szerver sosem dől el amiatt, hogy a bróker nincs
beállítva.

## Szerkezet

```
kereskedo_v2/
├── ARCHITEKTURA.md          # a részletes terv (rétegek, adatfolyam, szerződés)
├── backend/
│   ├── core/                # a v1 tiszta döntési logikája (alpaca nélkül importálható)
│   ├── app/
│   │   ├── main.py          # FastAPI belépés + /ws
│   │   ├── engine.py        # a teljes döntés→végrehajtás→kezelés ciklus
│   │   ├── broker.py        # Alpaca / mock bróker (megbízás, stop, zárás)
│   │   ├── marketdata.py    # gyertyaadat (Alpaca / szintetikus)
│   │   ├── store.py         # SQLite perzisztencia
│   │   ├── hub.py           # WebSocket-elosztó
│   │   ├── schemas.py       # API-szerződés (Pydantic)
│   │   └── routers/         # REST: control, positions, candidates, config, history
│   ├── tests/test_smoke.py  # szerver-füstteszt (teljes mock lánc)
│   └── requirements.txt
├── frontend/
│   └── src/
│       ├── App.tsx          # Élő / Beállítás nézetek
│       ├── useLiveFeed.ts   # WebSocket-állapot
│       ├── api.ts, types.ts # REST kliens + a szerződés tükre
│       └── components/      # pozíciók, jelzések, jelöltek, config, watchlist, history
└── scripts/
    └── check_contract.py    # a backend↔frontend API-szerződés ellenőrzése
```

## Ellenőrzések

```bash
# a szerverréteg összeáll és a mock ciklus lefut (fastapi nélkül is a core rész):
cd backend && python tests/test_smoke.py

# a backend és a frontend API-szerződése egyezik:
python scripts/check_contract.py

# a frontend típusai fordulnak:
cd frontend && npm run build
```

## Miért így

A tervezési döntések és a v1→v2 átállás indoklása az `ARCHITEKTURA.md`-ben.
Röviden: a döntési logika nem ismeri a felületet (ezt a v1 is követte, itt
architektúra-szinten kikényszerítve), az Alpaca egyetlen rétegbe (`broker.py`)
zárva, a kulcs sosem hagyja el a szervert, és a kliens nem kérdezget — a
szerver push-ol.
