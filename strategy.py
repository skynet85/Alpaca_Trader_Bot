# strategy.py
# EGYETLEN FORRÁS a kereskedési logikához: indikátorok + pontozó (konfluencia) belépési
# rendszer. Ezt használja a backtest.py ÉS az élő app.py is — amit a backtestben mérsz,
# pontosan az fut élesben (A ág).
#
# ARCHITEKTÚRA: a belépés "trigger + szavazatok" modell.
#   - TRIGGER: MACD-kereszteződés (e nélkül nincs belépés-vizsgálat).
#   - SZAVAZATOK (irányonként max 6 pont):
#       1. Trend (SMA50):        ár a trend jó oldalán
#       2. Nagy idősík (SMA200): hosszabb trend is egyezik (napi trend proxy órás adaton)
#       3. ADX > 20:             van valódi trend, nem oldalazás
#       4. RSI-szűrő:            nem túlvett (long) / nem túladott (short)
#       5. Volumen:              a jel-gyertya volumene az átlag felett (intézményi részvétel)
#       6. Volatilitás-rezsim:   ATR percentilis egészséges sávban (se halott, se pánik piac)
#   - Belépés, ha a pontszám >= min_score (alapból 4). A küszöb backtesttel hangolható.

from datetime import time as dtime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

MAX_SCORE = 6

NY_TZ = ZoneInfo("America/New_York")

# A volatilitás-rezsim határai (ATR percentilis a saját 100-gyertyás múltjához képest)
ATR_PCT_MIN = 0.20   # ez alatt "halott" a piac — trend-stratégiának nincs tere
ATR_PCT_MAX = 0.95   # e felett pánik/hírsokk — stop-kicsapás és slippage kockázat


# ----------------------------------------------------------------------
# INDIKÁTOROK — közös számítás a backtest és az élő app számára
# ----------------------------------------------------------------------
def add_indicators(df):
    """Bemenet: OHLCV DataFrame ('open','high','low','close','volume').
    Kimenet: ugyanaz + sma20, sma50, sma200, rsi, macd, signal, atr, adx, vol_sma20, atr_pct."""
    df = df.copy()

    # Mozgóátlagok (SMA200 = nagy idősík trend-proxyja órás gyertyákon ~1 hónap)
    df['sma20'] = df['close'].rolling(20).mean()
    df['sma50'] = df['close'].rolling(50).mean()
    df['sma200'] = df['close'].rolling(200).mean()

    # RSI (14) — nullával osztás kivédve
    delta = df['close'].diff()
    gain = delta.where(delta > 0, 0).rolling(14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
    rs = gain / loss.replace(0, np.nan)
    df['rsi'] = (100 - 100 / (1 + rs)).fillna(100)

    # MACD (12, 26, 9)
    ema12 = df['close'].ewm(span=12, adjust=False).mean()
    ema26 = df['close'].ewm(span=26, adjust=False).mean()
    df['macd'] = ema12 - ema26
    df['signal'] = df['macd'].ewm(span=9, adjust=False).mean()

    # True Range és ATR(14)
    hl = df['high'] - df['low']
    hc = (df['high'] - df['close'].shift()).abs()
    lc = (df['low'] - df['close'].shift()).abs()
    tr = pd.concat([hl, hc, lc], axis=1).max(axis=1)
    df['atr'] = tr.rolling(14).mean()

    # ADX (14) — Wilder-féle simítással
    up = df['high'].diff()
    down = -df['low'].diff()
    plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0.0), index=df.index)
    minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0.0), index=df.index)
    atr_w = tr.ewm(alpha=1 / 14, adjust=False).mean()
    plus_di = 100 * plus_dm.ewm(alpha=1 / 14, adjust=False).mean() / atr_w
    minus_di = 100 * minus_dm.ewm(alpha=1 / 14, adjust=False).mean() / atr_w
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    df['adx'] = dx.ewm(alpha=1 / 14, adjust=False).mean()

    # Volumen-átlag a megerősítéshez
    df['vol_sma20'] = df['volume'].rolling(20).mean()

    # ATR percentilis a saját 100-gyertyás múltjához képest (0..1).
    # Vektorizált rangsor — a korábbi .apply(lambda) 140x lassabb volt, és nagy
    # adatnál (szimuláció, percenkénti gyertya) az egész betöltést megfogta.
    df['atr_pct'] = df['atr'].rolling(100).rank(pct=True)

    return df


# ----------------------------------------------------------------------
# PONTOZÓ BELÉPÉSI RENDSZER
# ----------------------------------------------------------------------
def score_entry(prev, row, allow_short=True, min_score=4,
                rsi_long_max=70, rsi_short_min=30, adx_min=20):
    """
    prev, row: az előző és az aktuális gyertya (dict-szerű, pl. pandas Series
    az add_indicators oszlopaival).

    Visszaad: (dontes, score, MAX_SCORE, reszletek)
      dontes:    'VÉTEL' / 'ELADÁS' / 'KIVÁRÁS'
      score:     az elért pontszám a trigger irányában (0, ha nincs trigger)
      reszletek: lista, melyik szabály szavazott ('+ Trend (SMA50)' / '- ADX gyenge' ...)
    """
    reszletek = []

    # --- TRIGGER: MACD-kereszteződés ---
    try:
        bull_cross = prev['macd'] < prev['signal'] and row['macd'] > row['signal']
        bear_cross = prev['macd'] > prev['signal'] and row['macd'] < row['signal']
    except (KeyError, TypeError):
        return "KIVÁRÁS", 0, MAX_SCORE, ["hiányzó adat"]

    if not bull_cross and not (bear_cross and allow_short):
        return "KIVÁRÁS", 0, MAX_SCORE, ["nincs MACD-kereszteződés"]

    irany = "VÉTEL" if bull_cross else "ELADÁS"
    price = row['close']
    score = 0

    def szavazat(feltetel, nev):
        nonlocal score
        if pd.notna(feltetel) and bool(feltetel):
            score += 1
            reszletek.append(f"+ {nev}")
        else:
            reszletek.append(f"- {nev}")

    # 1. Trend (SMA50)
    if irany == "VÉTEL":
        szavazat(price > row['sma50'], "Trend (ár > SMA50)")
    else:
        szavazat(price < row['sma50'], "Trend (ár < SMA50)")

    # 2. Nagy idősík trend (SMA200)
    if irany == "VÉTEL":
        szavazat(price > row['sma200'], "Nagy idősík (ár > SMA200)")
    else:
        szavazat(price < row['sma200'], "Nagy idősík (ár < SMA200)")

    # 3. ADX trenderő
    szavazat(row['adx'] > adx_min, f"ADX > {adx_min} (van trend)")

    # 4. RSI-szűrő
    if irany == "VÉTEL":
        szavazat(row['rsi'] < rsi_long_max, f"RSI < {rsi_long_max} (nem túlvett)")
    else:
        szavazat(row['rsi'] > rsi_short_min, f"RSI > {rsi_short_min} (nem túladott)")

    # 5. Volumen-megerősítés
    szavazat(row['volume'] > row['vol_sma20'], "Volumen átlag felett")

    # 6. Volatilitás-rezsim
    ap = row.get('atr_pct') if hasattr(row, 'get') else row['atr_pct']
    szavazat(pd.notna(ap) and ATR_PCT_MIN <= ap <= ATR_PCT_MAX,
             "Volatilitás egészséges sávban")

    # ATR nélkül nincs értelmezhető stop → kivárás
    if pd.isna(row['atr']) or row['atr'] <= 0:
        return "KIVÁRÁS", score, MAX_SCORE, reszletek + ["- nincs érvényes ATR"]

    dontes = irany if score >= min_score else "KIVÁRÁS"
    return dontes, score, MAX_SCORE, reszletek


# Az irányos modell max pontszáma (3 irányos szavazat: SMA50, SMA200, RSI)
MAX_SCORE_IRANYOS = 3


def score_entry_iranyos(prev, row, allow_short=True, min_score=3,
                        rsi_long_max=70, rsi_short_min=30, adx_min=20,
                        volumen_kapu=True, volatilitas_kapu=True):
    """ALTERNATÍV pontozó a peer-kritikára ("MACD/SMA átfed; ADX/ATR iránytalan,
    azt méretezésre/szűrésre kéne, nem szavazásra").

    KÜLÖNBSÉG a score_entry-hez képest: az IRÁNYTALAN jelek (ADX, volatilitás-rezsim,
    volumen) itt KEMÉNY KAPUK — ha bármelyik bukik, nincs belépés. Csak a IRÁNYOS
    jelek SZAVAZNAK: SMA50, SMA200, RSI (max 3). Így a "minőség/erő" kapu elválik az
    "iránytól", és lazább iránykapu (pl. 2/3) mellett is a kapuk tartják a minőséget.

    FONTOS ekvivalencia: 6/6 score_entry == ez a modell min_score=3-mal (mindkettő
    megköveteli mind a 3 kaput ÉS mind a 3 irányos jelet). A különbség csak akkor
    jelentkezik, ha az irányos küszöböt lazítod (2/3, 1/3) — akkor TÖBBET kereskedsz,
    de a kapuk (ADX/vol/volumen) továbbra is szűrnek.

    Visszaad: (dontes, irany_score, MAX_SCORE_IRANYOS, reszletek).
    """
    reszletek = []

    # --- TRIGGER: MACD-kereszteződés (ugyanaz, mint score_entry) ---
    try:
        bull_cross = prev['macd'] < prev['signal'] and row['macd'] > row['signal']
        bear_cross = prev['macd'] > prev['signal'] and row['macd'] < row['signal']
    except (KeyError, TypeError):
        return "KIVÁRÁS", 0, MAX_SCORE_IRANYOS, ["hiányzó adat"]

    if not bull_cross and not (bear_cross and allow_short):
        return "KIVÁRÁS", 0, MAX_SCORE_IRANYOS, ["nincs MACD-kereszteződés"]

    irany = "VÉTEL" if bull_cross else "ELADÁS"
    price = row['close']

    # --- KEMÉNY KAPUK (iránytalan jelek): bármelyik bukása -> KIVÁRÁS ---
    # 1. ADX trenderő
    adx = row['adx']
    if not (pd.notna(adx) and adx > adx_min):
        return "KIVÁRÁS", 0, MAX_SCORE_IRANYOS, reszletek + [f"- KAPU: ADX <= {adx_min} (nincs trend)"]
    reszletek.append(f"+ KAPU: ADX > {adx_min}")

    # 2. Volatilitás-rezsim
    if volatilitas_kapu:
        ap = row.get('atr_pct') if hasattr(row, 'get') else row['atr_pct']
        if not (pd.notna(ap) and ATR_PCT_MIN <= ap <= ATR_PCT_MAX):
            return "KIVÁRÁS", 0, MAX_SCORE_IRANYOS, reszletek + ["- KAPU: volatilitás a sávon kívül"]
        reszletek.append("+ KAPU: volatilitás egészséges")

    # 3. Volumen-megerősítés
    if volumen_kapu:
        if not (pd.notna(row['volume']) and pd.notna(row['vol_sma20']) and row['volume'] > row['vol_sma20']):
            return "KIVÁRÁS", 0, MAX_SCORE_IRANYOS, reszletek + ["- KAPU: volumen átlag alatt"]
        reszletek.append("+ KAPU: volumen átlag felett")

    # ATR nélkül nincs értelmezhető stop → kivárás
    if pd.isna(row['atr']) or row['atr'] <= 0:
        return "KIVÁRÁS", 0, MAX_SCORE_IRANYOS, reszletek + ["- nincs érvényes ATR"]

    # --- IRÁNYOS SZAVAZATOK (max 3): SMA50, SMA200, RSI ---
    score = 0

    def szavazat(feltetel, nev):
        nonlocal score
        if pd.notna(feltetel) and bool(feltetel):
            score += 1
            reszletek.append(f"+ {nev}")
        else:
            reszletek.append(f"- {nev}")

    if irany == "VÉTEL":
        szavazat(price > row['sma50'], "Trend (ár > SMA50)")
        szavazat(price > row['sma200'], "Nagy idősík (ár > SMA200)")
        szavazat(row['rsi'] < rsi_long_max, f"RSI < {rsi_long_max} (nem túlvett)")
    else:
        szavazat(price < row['sma50'], "Trend (ár < SMA50)")
        szavazat(price < row['sma200'], "Nagy idősík (ár < SMA200)")
        szavazat(row['rsi'] > rsi_short_min, f"RSI > {rsi_short_min} (nem túladott)")

    dontes = irany if score >= min_score else "KIVÁRÁS"
    return dontes, score, MAX_SCORE_IRANYOS, reszletek


def macd_parameterezve(df, gyors=12, lassu=26, jel=9):
    """MACD újraszámolása TETSZŐLEGES paraméterekkel, a meglévő oszlopok mellé.

    MIÉRT: az add_indicators a klasszikus 12/26/9-et számolja. A "késleltetett a
    rendszer" kritika méréséhez gyorsabb paraméterezés is kell (pl. 6/13/5), amit
    így nem kell az egész indikátor-készlettel újraszámolni.
    Visszaad: (macd_sorozat, jel_sorozat) — pandas Series-ek.
    """
    e_gyors = df["close"].ewm(span=gyors, adjust=False).mean()
    e_lassu = df["close"].ewm(span=lassu, adjust=False).mean()
    m = e_gyors - e_lassu
    return m, m.ewm(span=jel, adjust=False).mean()


def score_entry_gyors(prev, row, allow_short=True, min_score=6,
                      rsi_long_max=70, rsi_short_min=30, adx_min=20,
                      trigger="kereszt", macd_oszlop="macd", jel_oszlop="signal"):
    """A 6/6 pontozó GYORSABB TRIGGERREL — a "lagging indikátor" kritika mérésére.

    A szavazatok VÁLTOZATLANOK; kizárólag a belépés IDŐZÍTÉSE (a trigger) más:

      trigger="kereszt"    — a jelenlegi: a MACD ténylegesen átmetszi a jelvonalat.
                             Megbízhatóbb, de a mozgás egy része már lement.
      trigger="hiszto"     — a MACD-hisztogram (macd − jel) FORDULÁSA: a különbség
                             még negatív, de már NŐ (long). Ez ELŐBB jelez, mint a
                             tényleges kereszteződés — cserébe több téves jelzés.

    A `macd_oszlop`/`jel_oszlop` paraméterrel más (gyorsabb) MACD-paraméterezés is
    beköthető, ha a DataFrame-be előre kiszámoltuk (lásd macd_parameterezve).

    ŐSZINTÉN: a korábbi belépés NEM ingyenes. Hamarabb szállsz be, de gyakrabban
    olyan fordulatra, ami nem valósul meg. Hogy megéri-e, azt CSAK a visszamérés
    (és walk-forward) döntheti el — ezért készült ez a függvény.
    """
    reszletek = []
    try:
        pm, pj = prev[macd_oszlop], prev[jel_oszlop]
        rm, rj = row[macd_oszlop], row[jel_oszlop]
    except (KeyError, TypeError):
        return "KIVÁRÁS", 0, MAX_SCORE, ["hiányzó adat"]

    if pd.isna(pm) or pd.isna(pj) or pd.isna(rm) or pd.isna(rj):
        return "KIVÁRÁS", 0, MAX_SCORE, ["hiányzó adat"]

    if trigger == "hiszto":
        # a hisztogram fordulása: még a rossz oldalon van, de már a jó irányba tart
        h_elozo, h_most = pm - pj, rm - rj
        bull = h_most > h_elozo and h_most < 0
        bear = h_most < h_elozo and h_most > 0
    else:
        bull = pm < pj and rm > rj
        bear = pm > pj and rm < rj

    if not bull and not (bear and allow_short):
        return "KIVÁRÁS", 0, MAX_SCORE, [f"nincs jel ({trigger})"]

    irany = "VÉTEL" if bull else "ELADÁS"
    price = row["close"]
    score = 0

    def szavazat(feltetel, nev):
        nonlocal score
        if pd.notna(feltetel) and bool(feltetel):
            score += 1
            reszletek.append(f"+ {nev}")
        else:
            reszletek.append(f"- {nev}")

    if irany == "VÉTEL":
        szavazat(price > row["sma50"], "Trend (ár > SMA50)")
        szavazat(price > row["sma200"], "Nagy idősík (ár > SMA200)")
        szavazat(row["rsi"] < rsi_long_max, f"RSI < {rsi_long_max}")
    else:
        szavazat(price < row["sma50"], "Trend (ár < SMA50)")
        szavazat(price < row["sma200"], "Nagy idősík (ár < SMA200)")
        szavazat(row["rsi"] > rsi_short_min, f"RSI > {rsi_short_min}")
    szavazat(row["adx"] > adx_min, f"ADX > {adx_min}")
    szavazat(row["volume"] > row["vol_sma20"], "Volumen átlag felett")
    ap = row.get("atr_pct") if hasattr(row, "get") else row["atr_pct"]
    szavazat(pd.notna(ap) and ATR_PCT_MIN <= ap <= ATR_PCT_MAX, "Volatilitás sávban")

    if pd.isna(row["atr"]) or row["atr"] <= 0:
        return "KIVÁRÁS", score, MAX_SCORE, reszletek + ["- nincs érvényes ATR"]

    return (irany if score >= min_score else "KIVÁRÁS"), score, MAX_SCORE, reszletek


def score_entry_auto(prev, row, allow_short=True, min_score=2,
                     rezsim_adx_kuszob=25.0, strict_min_score=6,
                     rsi_long_max=70, rsi_short_min=30, adx_min=20):
    """REZSIM-VÁLTÓ pontozó — a walk-forward tanulságára.

    A "kapu + 2/3 irány" modell ERŐS TRENDBEN volt jobb, OLDALAZÁSBAN rosszabb (több
    kötés, nagyobb szórás). Ez a scorer JELENKÉNT dönt a rezsimről az ADX-ből (trenderő,
    iránytalan — pont erre való):
      - ERŐS TREND (ADX >= rezsim_adx_kuszob):  a lazább KAPU+irányos modell (elég min_score/3),
      - OLDALAZÁS  (ADX <  rezsim_adx_kuszob):  a szigorú 6/6 (score_entry, strict_min_score).

    Így a lazítás CSAK ott kap teret, ahol a teszt szerint segít; gyenge trendben a
    bizonyítottan jobb szigor véd. Determinisztikus: nincs jövőbe-látás, csak a
    jel-gyertya ADX-e dönt.

    Visszaad: (dontes, score, max_score, reszletek) — a választott modell alakjában
    (a max_score 3 vagy 6, a rezsimtől függően; a fogyasztók ezt kezelik).
    """
    adx = row.get('adx') if hasattr(row, 'get') else row['adx']
    eros_trend = pd.notna(adx) and adx >= rezsim_adx_kuszob
    if eros_trend:
        d, sc, mx, r = score_entry_iranyos(
            prev, row, allow_short=allow_short, min_score=min_score,
            rsi_long_max=rsi_long_max, rsi_short_min=rsi_short_min, adx_min=adx_min)
        return d, sc, mx, [f"[REZSIM: erős trend, ADX={adx:.0f}>={rezsim_adx_kuszob:.0f} -> kapu+{min_score}/3]"] + list(r)
    d, sc, mx, r = score_entry(
        prev, row, allow_short=allow_short, min_score=strict_min_score,
        rsi_long_max=rsi_long_max, rsi_short_min=rsi_short_min, adx_min=adx_min)
    adx_txt = f"{adx:.0f}" if pd.notna(adx) else "n/a"
    return d, sc, mx, [f"[REZSIM: oldalazás, ADX={adx_txt}<{rezsim_adx_kuszob:.0f} -> szigorú 6/6]"] + list(r)


# ----------------------------------------------------------------------
# POZÍCIÓMÉRET ÉS BRACKET SZINTEK (változatlan logika)
# ----------------------------------------------------------------------
def ar_tizedesek(ar, crypto=False):
    """
    Hány tizedesre kerekítsünk? A szabály ESZKÖZOSZTÁLYONKÉNT más.

    RÉSZVÉNY — SEC "sub-penny" szabály (Rule 612):
      1 dollár FELETT csak egész cent (2 tizedes) adható meg. Négy tizedessel
      a bróker elutasítja: "sub-penny increment does not fulfill minimum
      pricing criteria". 1 dollár alatt 4 tizedes megengedett.

    KRIPTÓ — nincs sub-penny korlát, és SZÜKSÉG is van a finomabb felbontásra:
      egy $0,41-es ADA-nál a 2 tizedes kerekítés a stopot RÁEJTENÉ a belépési
      árra (stop == belépés), egy SHIB-nél pedig 0,0-ra.
    """
    ar = abs(float(ar or 0))
    if not crypto:
        return 2 if ar >= 1.0 else 4
    if ar >= 100:
        return 2
    if ar >= 1:
        return 4
    if ar >= 0.01:
        return 6
    return 8


def tickre_kerekit(szint, crypto=False):
    """
    Egy árszintet a SAJÁT árszintjének megfelelő tickre kerekít.

    FONTOS: nem a belépési ár, hanem MAGA A SZINT dönt. Egy $0,87-es papír célja
    lehet $1,04 — az már a sub-penny határ FELETT van, tehát egész cent kell.
    (Valós eset: ZCMD 0,8734 -> cél 1,0374, amit a bróker elutasítana.)
    """
    if szint is None:
        return None
    return round(float(szint), ar_tizedesek(szint, crypto=crypto))


def atr_bracket(price, atr, decision, sl_atr=2.0, tp_atr=4.0, crypto=False):
    """
    ATR-alapú stop-loss / take-profit a belépési ár körül.
    Minden szint a SAJÁT árszintjének tickjére kerekül (lásd tickre_kerekit).
    Ha a kerekítés után a stop egybeesne a belépéssel, (None, None)-t adunk —
    ilyen pozíciót nem szabad nyitni.
    """
    if decision not in ("VÉTEL", "ELADÁS"):
        return None, None
    if decision == "VÉTEL":
        stop = tickre_kerekit(price - sl_atr * atr, crypto)
        tp = tickre_kerekit(price + tp_atr * atr, crypto)
        ervenyes = stop < price < tp
    else:
        stop = tickre_kerekit(price + sl_atr * atr, crypto)
        tp = tickre_kerekit(price - tp_atr * atr, crypto)
        ervenyes = tp < price < stop
    if not ervenyes or stop <= 0 or tp <= 0:
        return None, None
    return stop, tp


def risk_based_qty(cash, price, atr, risk_pct=1.0, sl_atr=2.0):
    """Pozíciónként a tőke risk_pct %-át kockáztatjuk a stop-távolságig."""
    if atr is None or pd.isna(atr) or atr <= 0 or price <= 0:
        return 0
    risk_amount = cash * (risk_pct / 100.0)
    risk_per_share = sl_atr * atr
    qty = int(risk_amount // risk_per_share) if risk_per_share > 0 else 0
    qty = min(qty, int(cash // price))
    return max(qty, 0)


# ----------------------------------------------------------------------
# DAYTRADE-SZABÁLYOK
# ----------------------------------------------------------------------
# BELÉPÉSI ABLAK (NY idő). Az ablak csak az ÚJ belépéseket korlátozza — a nyitott
# pozíciók kezelése (stop, trailing, profit-védő, napvégi zárás 15:35) változatlan.
# 2026-12-19: az utolsó belépés 15:30-ról 14:00-ra került. Indok (182 kötés, 265 jel):
#   - a 14:00 ET utáni valós kötések: 22 db, átlag −0,21R, −$1 578;
#   - szimulációban a szűrő +0,03R/kötés (bootstrap CI +0,007…+0,053), mindkét
#     félévben azonos irányban; 8 tesztelt szűrő Holm-korrekciója után NEM szignifikáns.
#   Alacsony költségű változtatás (a jelek ~9%-a esik ki) — tovább mérjük.
BELEPES_KEZDES = dtime(10, 0)
UTOLSO_BELEPES = dtime(14, 0)


def session_ok(ts, kezdes=BELEPES_KEZDES, zaras=UTOLSO_BELEPES, crypto=False):
    """
    Kereskedési idő-szűrő (kemény szabály, nem szavazat):
    csak New York-i idő szerint hétköznap, 10:00–14:00 között engedélyez belépést.
    A nyitás utáni első fél óra (zaj, széles spread) és a délutáni szakasz kimarad
    (a 14:00 utáni belépések az adatok alapján gyengébbek — lásd fent).
    Naiv (időzóna nélküli) időbélyeget UTC-nek tekint (az Alpaca UTC-t ad).

    KRIPTÓ: 24/7 kereskedés, nincs idő-ablak -> mindig True.
    """
    if crypto:
        return True
    ts = pd.Timestamp(ts)
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    ny = ts.tz_convert(NY_TZ)
    if ny.weekday() >= 5:  # szombat/vasárnap
        return False
    return kezdes <= ny.time() <= zaras


# Legalább ennyi idő legyen a belépés és a napvégi zárás kezdete között (egy 15 perces
# gyertya) — különben a pozíciót nyitás után azonnal zárnánk.
BELEPES_ZARAS_PUFFER_PERC = 15


def zaras_miatt_tiltott(nyitva, kovetkezo_zaras, eod_perc, most=None,
                        puffer_perc=BELEPES_ZARAS_PUFFER_PERC):
    """Túl közel van-e a tőzsdezárás egy ÚJ belépéshez? Visszaad: (tiltva, indok).

    MIÉRT (2026-11-27, INTC): rövidített napon a tőzsde 13:00 ET-kor zárt, a fix
    belépési ablak viszont ezt nem tudja — a bot 13:01-kor megbízást küldött, és a
    napvégi zárás (12:35) után is nyithatott volna. A VALÓS zárási időt nézzük.
    Zárt piac vagy ismeretlen zárási idő -> tiltás (fail-closed).
    """
    if not nyitva or kovetkezo_zaras is None:
        return True, "piac zárva"
    z = pd.Timestamp(kovetkezo_zaras)
    m = pd.Timestamp.now(tz="UTC") if most is None else pd.Timestamp(most)
    z = z.tz_localize("UTC") if z.tzinfo is None else z
    m = m.tz_localize("UTC") if m.tzinfo is None else m
    hatra = (z - m).total_seconds() / 60.0
    if hatra <= 0:
        return True, "piac zárva"
    if hatra <= eod_perc + puffer_perc:
        return True, f"túl közel a tőzsdezárás ({hatra:.0f} perc)"
    return False, ""


def uj_trailing_stop(oldal, entry_price, entry_atr, extremum, jelenlegi_stop,
                     trail_atr=3.0, breakeven=True, sl_atr=2.0, crypto=False):
    """
    ÉLŐ trailing stop — pontosan ugyanaz a logika, mint a backtest kilépéseinél,
    hogy az élő futás és a mért eredmény ne térjen el.

    oldal: 'long' vagy 'short'
    extremum: a belépés óta látott legmagasabb ár (long) / legalacsonyabb ár (short)
    Két szabály:
      1. Breakeven: ha a nyereség elérte az 1R-t (sl_atr * ATR), a stop a belépési árra ugrik
      2. Chandelier trailing: a stop az extrémumtól trail_atr * ATR távolságra követ

    A stop KIZÁRÓLAG a nyereség irányába mozdulhat (long: felfelé, short: lefelé) —
    így soha nem növeljük a kockázatot egy már nyitott pozíción.
    Visszaad: az új stop ár, vagy None, ha nem kell módosítani.
    """
    if entry_atr is None or entry_atr <= 0 or jelenlegi_stop is None:
        return None

    r_tav = sl_atr * entry_atr
    jelolt = jelenlegi_stop

    # A minimális lépés a tick-méretből következik: egy $0,41-es kriptónál az
    # 1 centes küszöb a stopot befagyasztaná (a teljes 1R kb. 1 cent), egy
    # részvénynél viszont pont 1 cent a legkisebb értelmes lépés.
    MIN_LEPES = 10 ** (-ar_tizedesek(entry_price, crypto=crypto))

    if oldal == "long":
        if breakeven and extremum >= entry_price + r_tav:
            jelolt = max(jelolt, entry_price)
        if trail_atr > 0:
            jelolt = max(jelolt, extremum - trail_atr * entry_atr)
        # ELŐBB kerekítünk, UTÁNA hasonlítunk — különben a kerekítés visszavehetné a javulást
        jelolt = tickre_kerekit(jelolt, crypto)
        if jelolt >= jelenlegi_stop + MIN_LEPES:
            return jelolt
    else:
        if breakeven and extremum <= entry_price - r_tav:
            jelolt = min(jelolt, entry_price)
        if trail_atr > 0:
            jelolt = min(jelolt, extremum + trail_atr * entry_atr)
        jelolt = tickre_kerekit(jelolt, crypto)
        if jelolt <= jelenlegi_stop - MIN_LEPES:
            return jelolt
    return None


def blackout_aktiv(ts, esemeny_datumok, ora_elotte=24, ora_utana=12):
    """
    ESEMÉNY-BLACKOUT (kemény szabály): earnings vagy makró-esemény körül nem lépünk be.
    Ez a legjobb ár/érték kockázatcsökkentő — a legnagyobb egyedi veszteségek
    tipikusan esemény-gap-ekből származnak, és a szabály ingyenes adatból megy.

    ts: a vizsgált időpont. esemeny_datumok: datetime/date lista (üres = nincs tiltás).
    Visszaad: (blackout_aktiv_e, indoklas)
    """
    if not esemeny_datumok:
        return False, ""

    ts = pd.Timestamp(ts)
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    ts = ts.tz_convert(NY_TZ)

    for esemeny in esemeny_datumok:
        e = pd.Timestamp(esemeny)
        if e.tzinfo is None:
            e = e.tz_localize(NY_TZ)
        else:
            e = e.tz_convert(NY_TZ)
        if (e - pd.Timedelta(hours=ora_elotte)) <= ts <= (e + pd.Timedelta(hours=ora_utana)):
            return True, f"esemény-blackout ({e.date()})"
    return False, ""


# Hozam-korreláció küszöbe (|ρ|), afelett két termék "gyakorlatilag ugyanaz".
# KALIBRÁLÁS (2026-10-05..30, 15 perces hozamok, döntési napló):
#   QQQ/TQQQ +0,999 · SPY/VOO +0,998 · SOXL/SOXS −0,994 · GOOG/GOOGL +0,983   <- ugyanaz
#   TQQQ/SOXL +0,966 · SOXL/AMD +0,946 · SPY/QQQ +0,930 · SNDK/MU +0,908
#   QQQ/NVDA +0,896 · INTC/AMD +0,859 · AMD/MU +0,796                         <- rokon
# A 0,97-es küszöb a két csoport között húzódik: a tőkeáttételes/inverz párokat és a
# részvényosztályokat megfogja, a szektortársakat (pl. AMD + MU) NEM tiltja — az már
# stratégiai döntés volna, amit előbb vissza kellene mérni.
MAX_HOZAM_KORRELACIO = 0.97


def kanonikus(symbol, alaptermek=None):
    """A termék alaptermék-képviselője (TQQQ -> QQQ, SOXS -> SOXX, GOOG -> GOOGL).
    Ismeretlen termék önmaga."""
    if alaptermek is None:
        import assets as _assets
        alaptermek = getattr(_assets, "ALAPTERMEK", {})
    return alaptermek.get(symbol, symbol)


def hozam_korrelacio(a, b, n=120, min_n=30):
    """Két termék gyertyánkénti hozamának korrelációja (Pearson ρ), vagy None.

    a, b: OHLCV DataFrame ('timestamp' + 'close' oszloppal) VAGY időindexes záróár-Series.
    Csak a mindkét terméknél meglévő gyertyákat veti össze (időbélyeg szerint),
    az utolsó n hozamon. Kevés közös adat (< min_n) vagy nulla szórás -> None:
    bizonytalan mérés alapján nem tiltunk.
    """
    def _sorozat(x):
        if x is None:
            return None
        if isinstance(x, pd.Series):
            s = x
        else:
            if "close" not in x:
                return None
            idx = x["timestamp"] if "timestamp" in x else x.index
            s = pd.Series(np.asarray(x["close"], dtype=float), index=pd.Index(idx))
        s = s[~s.index.duplicated(keep="last")].sort_index()
        return s.astype(float)

    try:
        sa, sb = _sorozat(a), _sorozat(b)
        if sa is None or sb is None:
            return None
        egyutt = pd.concat([sa, sb], axis=1, join="inner").dropna()
        hozam = egyutt.pct_change().replace([np.inf, -np.inf], np.nan).dropna().tail(n)
        if len(hozam) < min_n:
            return None
        if hozam.iloc[:, 0].std() == 0 or hozam.iloc[:, 1].std() == 0:
            return None
        rho = float(hozam.iloc[:, 0].corr(hozam.iloc[:, 1]))
        return rho if np.isfinite(rho) else None
    except Exception:
        return None


def korrelacios_konfliktus(symbol, foglalt_symbolok, csoportok, max_egy_csoportbol=1,
                           hozamok=None, max_korrelacio=None, alaptermek=None):
    """
    KORRELÁCIÓ-SZŰRŐ: ugyanarra a mozgásra ne nyíljon több pozíció.

    symbol: a belépni készülő termék. foglalt_symbolok: a már nyitott + a most
    kiosztott (+ a függő belépővel foglalt) termékek. csoportok: {csoportnév: [symbol, ...]}.

    Három szint, ebben a sorrendben:
      1. AZONOS ALAPTERMÉK (assets.ALAPTERMEK): tőkeáttételes/inverz ETF és a
         "sima" párja, részvényosztályok (SOXL+SOXS, QQQ+TQQQ, GOOG+GOOGL).
         Iránytól függetlenül tilt: a második pozíció vagy megduplázza az elsőt,
         vagy kioltja.
      2. KORRELÁCIÓS CSOPORT: egy csoportból legfeljebb max_egy_csoportbol pozíció.
         A tagságot az alaptermék-képviselő dönti el (a TQQQ a QQQ csoportjában van).
      3. HOZAM-KORRELÁCIÓ (opcionális): ha hozamok = {symbol: df} és max_korrelacio
         meg van adva, |ρ| >= max_korrelacio esetén tilt. Ez fogja meg a térképen
         nem szereplő párokat (új tőkeáttételes termékek, ADR-ek).

    Visszaad: (konfliktus_van_e, indoklás).
    """
    foglalt = [s for s in (foglalt_symbolok or []) if s != symbol]
    if not foglalt:
        return False, ""

    # 1) azonos alaptermék
    alap = kanonikus(symbol, alaptermek)
    import assets as _assets
    inverz_halmaz = getattr(_assets, "INVERZ", set())
    for s in sorted(foglalt):
        if kanonikus(s, alaptermek) == alap:
            inverz = [x for x in (symbol, s) if x in inverz_halmaz]
            megj = f" — inverz termék: {', '.join(inverz)}" if inverz else ""
            return True, f"azonos alaptermék ({alap}): már nyitva {s}{megj}"

    # 2) korrelációs csoport — az alaptermék-képviselőn keresztül
    for nev, tagok in (csoportok or {}).items():
        if alap not in tagok:
            continue
        azonos = [s for s in foglalt if kanonikus(s, alaptermek) in tagok]
        if len(azonos) >= max_egy_csoportbol:
            return True, f"korreláció ({nev}: már nyitva {', '.join(sorted(azonos))})"

    # 3) hozam-korreláció
    if hozamok and max_korrelacio is not None and max_korrelacio < 1.0:
        sajat = hozamok.get(symbol)
        for s in sorted(foglalt):
            rho = hozam_korrelacio(sajat, hozamok.get(s))
            if rho is not None and abs(rho) >= max_korrelacio:
                return True, (f"hozam-korreláció ρ={rho:+.2f} a(z) {s} termékkel "
                              f"(küszöb {max_korrelacio:.2f}) — gyakorlatilag ugyanaz a fogadás")
    return False, ""


def veto_dontes(a_dontes, a_pont, a_max_pont, b_dontes,
                veto_bypass_kuszob=5, veto_ellentmondas_blokkol=True):
    """
    Az LLM-vétó KÖZÖS logikája — az élő app és a szimulátor is ezt használja,
    hogy a visszajátszás tényleg ugyanazt a stratégiát mutassa.

    Nagy meggyőződésnél (pontszám >= küszöb) az LLM puszta óvatoskodása
    (KIVÁRÁS) nem blokkol — csak a konkrét, ellentétes irányú döntése.

    SKÁLÁZÁS (fontos a kapu/auto konfluencia-módokhoz): a küszöb a 6 pontos
    skálához készült. A kapu+irányos modellben a maximum 3 — ott egy 5-ös küszöböt
    SOHA nem lehetne elérni, így a vétó-mentesség némán kikapcsolna, és az LLM
    puszta óvatoskodása még a tökéletes 3/3 jelzést is blokkolná. Ezért ha a
    modell maximuma eltér 6-tól, a küszöböt ARÁNYOSAN skálázzuk
    (pl. 5/6 -> 3/3-as skálán 2,5 -> a 3/3 vétó-mentes marad).
    Visszaad: (végleges_döntés, megjegyzés)
    """
    if a_dontes not in ("VÉTEL", "ELADÁS"):
        return a_dontes, ""
    if b_dontes is None:                       # nincs LLM a láncban
        return a_dontes, ""

    kuszob = veto_bypass_kuszob
    if a_max_pont and a_max_pont != MAX_SCORE:
        kuszob = veto_bypass_kuszob * (a_max_pont / MAX_SCORE)
    nagy_meggyozodes = a_pont >= kuszob
    ellentmond = b_dontes in ("VÉTEL", "ELADÁS") and b_dontes != a_dontes

    if nagy_meggyozodes and not (ellentmond and veto_ellentmondas_blokkol):
        return a_dontes, f"vétó-mentes ({a_pont}/{a_max_pont} pont)"
    if ellentmond:
        return "KIVÁRÁS", f"LLM vétó (ellentmond: {b_dontes})"
    if b_dontes == "KIVÁRÁS":
        return "KIVÁRÁS", f"LLM vétó (KIVÁRÁS, {a_pont}/{a_max_pont} pont)"
    return a_dontes, ""


def pozicio_meret(portfolio, price, atr, risk_pct, sl_atr,
                  max_position_pct, kockazat_szorzo=1.0):
    """
    A pozícióméret KÖZÖS számítása: a kockázat-alapú méret és a %-os
    kitettség-limit közül mindig a KISEBBIK nyer.

    Visszaad: (qty, kockazat_qty, max_qty, limit_vagta)
    """
    effektiv_risk = risk_pct * kockazat_szorzo
    kockazat_qty = risk_based_qty(portfolio, price, atr,
                                  risk_pct=effektiv_risk, sl_atr=sl_atr)
    max_qty = int(portfolio * (max_position_pct / 100.0) // price) if price > 0 else 0
    qty = min(kockazat_qty, max_qty)
    return qty, kockazat_qty, max_qty, (qty < kockazat_qty)


def ervenyes_trailing_stop(uj_stop, jelenlegi_ar, oldal, regi_stop, crypto=False):
    """A trailing stopot a bróker által ELFOGADHATÓ tartományba vágja, és biztosítja,
    hogy CSAK a nyereség irányába mozduljon.

    MIÉRT: az Alpaca elutasítja a piaci ár túloldalára eső stopot
    ("stop_loss.stop_price must be <= base_price - 0.01"). Ez akkor fordul elő, ha az
    ár a chandelier-trail által kívánt szint alá esik (long) — ekkor a trail effektíve
    kiütve. Ilyenkor a stopot a piac közelébe (ár ∓ 1 tick) vágjuk: érvényes lesz, és a
    következő tick kiszállat — pontosan a trail szándéka szerint.

    Visszaad: (ervenyes_stop, mozdithato). mozdithato=False, ha nem javítana a régin
    (soha nem mozdítjuk a stopot rossz irányba)."""
    lepes = 0.01 if not crypto else max(round(jelenlegi_ar * 5e-4, 8), 1e-6)
    if oldal == "long":
        s = min(uj_stop, jelenlegi_ar - lepes)
        s = s if crypto else round(s, 2)
        mozdithato = regi_stop is None or s > regi_stop
    else:
        s = max(uj_stop, jelenlegi_ar + lepes)
        s = s if crypto else round(s, 2)
        mozdithato = regi_stop is None or s < regi_stop
    return s, mozdithato


def tarthato_overnight(nyereseg_r, earnings_kozel, tartott_napok,
                       min_nyereseg_r=1.0, max_napok=3):
    """Eldönti, egy STOCK-pozíció a napvégi záráskor TARTHATÓ-e overnight (swing-mód).

    A bevált swing-szabályok alapján (nem a 6/6 intraday él része — ez KÜLÖN, opcionális,
    NEM visszamért üzemmód):
      - CSAK erős NYERŐT tartunk (let winners run); a vesztest EOD-nál zárjuk.
      - EARNINGS / bináris esemény előtt SOHA — a gap átugorhatja a stopot, ez a fő overnight-kockázat.
      - MAX `max_napok` napig; utána kényszerzárás.
    A bróker-oldali stop overnight is aktív marad, de a GAP ellen nem véd — ezért konzervatív.

    Visszaad: (tartsuk_e: bool, indok: str)."""
    if earnings_kozel:
        return False, "earnings közel — overnight TILTOTT (gap-kockázat)"
    if tartott_napok >= max_napok:
        return False, f"elérte a max {max_napok} tartási napot — zárás"
    if nyereseg_r < min_nyereseg_r:
        return False, f"nem elég erős nyerő ({nyereseg_r:+.2f}R < {min_nyereseg_r}R) — EOD-zárás"
    return True, f"erős nyerő ({nyereseg_r:+.2f}R) — tartás overnight (bróker-stop aktív, gap-kockázat!)"


def ido_alapu_kilepes_sim(belepes_ido, most, max_perc):
    """Időalapú kilépés — a szimulátor virtuális órájával is működik.
    Visszaad: (esedékes_e, eltelt_perc)"""
    if not max_perc or belepes_ido is None:
        return False, None
    b, m = pd.Timestamp(belepes_ido), pd.Timestamp(most)
    if b.tzinfo is None:
        b = b.tz_localize("UTC")
    if m.tzinfo is None:
        m = m.tz_localize("UTC")
    eltelt = (m - b).total_seconds() / 60.0
    return eltelt >= max_perc, eltelt


def napi_limitek(portfolio, risk_pct, veszteseg_szorzo=3.0, cel_szorzo=4.0):
    """
    Napi profitcél és veszteséglimit a TRADE-ENKÉNTI kockázatból származtatva.

    MIÉRT: 2026-07-20-án a napi veszteséglimit ($50) kisebb volt, mint egyetlen
    trade kockázata ($184–737). Így az első veszteséges trade azonnal leállította
    a napot — a botnak gyakorlatilag egy lövése volt naponta.

    ARÁNY: a bevett gyakorlat szerint a napi veszteséglimit a trade-enkénti
    kockázat 2–3-szorosa (a tőke ~2–3%-a, ha trade-enként 1%-ot kockáztatsz).
    Így egy-két rossz trade belefér, de egy rossz SOROZAT leállít.
    A profitcél magasabb szorzót kap, hogy egy nyertes trade után ne álljon le a nap.
    """
    trade_kockazat = portfolio * (risk_pct / 100.0)
    return {
        "trade_kockazat": trade_kockazat,
        "napi_max_veszteseg": trade_kockazat * veszteseg_szorzo,
        "napi_cel": trade_kockazat * cel_szorzo,
        "veszteseg_pct_tokebol": veszteseg_szorzo * risk_pct,
        "cel_pct_tokebol": cel_szorzo * risk_pct,
    }


def profit_vedelem_stop(napi_pnl, napi_csucs, aktivalas_usd=150.0, megtart_pct=50.0):
    """
    NAPI PROFIT-VÉDŐ ('give-back') TRAILING STOP a teljes napi eredményre.

    MIÉRT: 2026-07-24-én a nap +$498-ig ment, majd -$90-ra záródott — a nyereség
    teljesen visszaesett. Ez a stop a NAPI CSÚCS-eredményhez húz egy követő szintet:
    ha a profit a csúcs egy adott hányada alá esik, kiszállunk és leállítjuk a napot,
    bezsebelve a maradékot.

    napi_pnl:      a nap aktuális eredménye ($)
    napi_csucs:    a nap eddigi legmagasabb eredménye ($)
    aktivalas_usd: e profit FELETT élesedik a védelem (alatta hagyjuk lélegezni)
    megtart_pct:   a csúcs ennyi %-át tartjuk meg (50 -> a csúcs fele alá esve kiszáll)

    Visszaad: (kiszallas, kuszob) — kiszallas True, ha zárni és leállni kell aznapra.
    """
    if napi_csucs is None or napi_csucs < aktivalas_usd or napi_csucs <= 0:
        return False, None            # a védelem még nem élesedett
    kuszob = napi_csucs * (megtart_pct / 100.0)
    return (napi_pnl <= kuszob), round(kuszob, 2)


def toke_szukseglet(napi_cel, trades_per_day=2, win_rate=0.45, rr=2.0,
                    risk_pct=1.0, biztonsagi_szorzo=4.0):
    """
    Mekkora tőke kell egy adott NAPI profitcélhoz? — modellszámítás, nem garancia!

    Modell: várható érték trade-enként (R-ben) = win_rate*rr - (1-win_rate).
    Napi várható hozam a tőke %-ában = exp_R * trades_per_day * risk_pct.
    Elméleti minimum = napi_cel / napi_hozam. Az ajánlott tőke ennek többszöröse
    (biztonsagi_szorzo), mert a napi eredmény szór, az edge romolhat, és
    veszteség-sorozatok jönnek.

    MEGJEGYZÉS a tőkeminimumról: a PDT-szabályt (25 000 USD + 3 daytrade/5 nap)
    a FINRA 2026. június 4-én visszavonta. Margin-számlán már 2 000 USD a minimum,
    a napközbeni vásárlóerőt valós idejű intraday margin szabályozza. A gyakorlati
    minimum ettől függetlenül magasabb: kis tőkén a spread és a slippage
    felemészti a napi célt.
    """
    exp_r = win_rate * rr - (1 - win_rate)
    if exp_r <= 0:
        return None  # negatív várható értékű szabályra nincs értelmes tőke
    napi_hozam_arany = exp_r * trades_per_day * (risk_pct / 100.0)
    elmeleti = napi_cel / napi_hozam_arany
    return {
        "elmeleti_minimum": elmeleti,
        "ajanlott_toke": elmeleti * biztonsagi_szorzo,
        "pdt_minimum": 2_000.0,   # margin-számla minimuma (a PDT 25 000 megszűnt)
        "vart_R_per_trade": exp_r,
        "napi_hozam_pct": napi_hozam_arany * 100,
    }
