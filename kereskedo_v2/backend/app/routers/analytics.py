"""
analytics.py — elemző eszközök (a v1 backtest/walkforward/compare/attribution).

  GET /api/backtest?symbol=QQQ      -> BacktestEredmeny  (egy teljes backteszt)
  GET /api/walkforward?symbol=QQQ   -> WalkforwardAblak[] (gördülő ablakok)
  GET /api/compare                  -> OsszehasonlitasEredmeny (A/B a naplóból)
  GET /api/attribution?symbol=QQQ   -> AttributionSor[]   (min_score-küszöb hatása)

A bar-okat az app.marketdata adja (mockban szintetikus, élesben Alpaca), a
számítást a core.backtest végzi — ugyanaz a döntési logika, mint az élő A ágban.
"""

import math

from fastapi import APIRouter

import core.backtest as bt

from .. import schemas as S
from .. import store
from ..engine_singleton import get_motor

router = APIRouter(prefix="/api", tags=["analytics"])


def _bars(symbol: str):
    m = get_motor()
    try:
        return m.market.bars(symbol, 60)
    except Exception:
        return None


def _futtat(df, params, min_score=None) -> dict | None:
    return bt.backtest(
        df, capital=100_000.0, risk_pct=params.kockazat_pct,
        sl_atr=params.sl_atr, tp_atr=params.tp_atr,
        allow_short=params.allow_short, min_score=min_score or params.min_score,
        trail_atr=params.trail_atr, breakeven=params.breakeven,
        max_position_pct=params.max_position_pct)


@router.get("/backtest", response_model=S.BacktestEredmeny)
async def backtest(symbol: str = "QQQ") -> S.BacktestEredmeny:
    m = get_motor()
    df = _bars(symbol)
    ures = S.BacktestEredmeny(symbol=symbol, kezdo_toke=100000, zaro_toke=100000,
                              teljes_hozam_pct=0, sharpe=0, max_drawdown_pct=0,
                              trade_szam=0, talalati_arany_pct=0, profit_factor=0)
    if df is None or getattr(df, "empty", True):
        return ures
    r = _futtat(df, m.params)
    if r is None:
        return ures
    mt = r["metrics"]
    eq = list(r["equity"]["equity"]) if len(r["equity"]) else []
    # ~100 pontra ritkítjuk a görbét
    if len(eq) > 100:
        lep = math.ceil(len(eq) / 100)
        eq = eq[::lep]
    return S.BacktestEredmeny(
        symbol=symbol, kezdo_toke=mt["kezdo_toke"], zaro_toke=round(mt["zaro_toke"], 2),
        teljes_hozam_pct=round(mt["teljes_hozam_pct"], 2), sharpe=round(mt["sharpe"], 2),
        max_drawdown_pct=round(mt["max_drawdown_pct"], 2), trade_szam=mt["trade_szam"],
        talalati_arany_pct=round(mt["talalati_arany_pct"], 1),
        profit_factor=round(mt["profit_factor"], 2) if math.isfinite(mt["profit_factor"]) else 999.0,
        equity=[round(float(x), 2) for x in eq])


@router.get("/walkforward", response_model=list[S.WalkforwardAblak])
async def walkforward(symbol: str = "QQQ", ablakok: int = 4) -> list[S.WalkforwardAblak]:
    m = get_motor()
    df = _bars(symbol)
    if df is None or getattr(df, "empty", True) or len(df) < 250:
        return []
    ki = []
    n = len(df)
    meret = n // ablakok
    for i in range(ablakok):
        resz = df.iloc[i * meret:(i + 1) * meret].reset_index(drop=True)
        if len(resz) < 210:
            continue
        r = _futtat(resz, m.params)
        if r is None:
            continue
        mt = r["metrics"]
        ki.append(S.WalkforwardAblak(
            ablak=i + 1, hozam_pct=round(mt["teljes_hozam_pct"], 2),
            trade_szam=mt["trade_szam"], talalati_arany_pct=round(mt["talalati_arany_pct"], 1)))
    return ki


@router.get("/attribution", response_model=list[S.AttributionSor])
async def attribution(symbol: str = "QQQ") -> list[S.AttributionSor]:
    """A min_score-küszöb hatása: 1..6 pont mellett mennyit hoz a stratégia.
    Ez válaszolja meg a gyakorlati kérdést, hogy megéri-e szigorúbb küszöb."""
    m = get_motor()
    df = _bars(symbol)
    if df is None or getattr(df, "empty", True):
        return []
    ki = []
    for ms in range(1, 7):
        r = _futtat(df, m.params, min_score=ms)
        if r is None:
            continue
        mt = r["metrics"]
        ki.append(S.AttributionSor(
            min_score=ms, hozam_pct=round(mt["teljes_hozam_pct"], 2),
            trade_szam=mt["trade_szam"], talalati_arany_pct=round(mt["talalati_arany_pct"], 1)))
    return ki


@router.get("/compare", response_model=S.OsszehasonlitasEredmeny)
async def compare() -> S.OsszehasonlitasEredmeny:
    """A/B: a naplózott döntésekből (megjegyzés: 'A:x B:y → z') számolja, hányszor
    egyezett a szabály és az LLM, és hányszor vétózott az LLM."""
    a_db = b_db = egyezes = veto = 0
    for d in store.dontesek(5000):
        megj = d.get("megjegyzes") or ""
        if "A:" not in megj or "B:" not in megj:
            continue
        try:
            a = megj.split("A:")[1].split(" ")[0]
            b = megj.split("B:")[1].split(" ")[0]
        except IndexError:
            continue
        a_db += 1
        if b not in ("—", "None", ""):
            b_db += 1
            if a == b:
                egyezes += 1
            if a in ("VÉTEL", "ELADÁS") and b == "KIVÁRÁS":
                veto += 1
    return S.OsszehasonlitasEredmeny(
        a_dontesek=a_db, b_dontesek=b_db, egyezes=egyezes,
        egyezes_pct=round(egyezes / b_db * 100, 1) if b_db else None, b_vetozott=veto)
