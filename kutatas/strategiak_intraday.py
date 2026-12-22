# strategiak_intraday.py
# NAPON BELÜLI (intraday) index-futures stratégiák — jelzésgenerátorok.
#
# Mindegyik függvény EGY kereskedési nap bar-jait kapja (RTH, 'timestamp/open/high/
# low/close/volume'), és belépési jelzéseket ad vissza:
#   [{"i": bar_index, "irany": "long"/"short", "belep": ár, "stop": ár, "cel": ár}, ...]
# A tényleges kilépést (stop/cél/EOD) a backtest_futures motor szimulálja bar-ról bar-ra.
#
# A stratégiák TISZTÁK: nincs bennük Alpaca/hálózat, csak számítás — így gyorsan
# visszamérhetők és tesztelhetők. Mind napon belül lapos (EOD-zárás a motorban).

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
import numpy as np
import pandas as pd


def intraday_indik(nap):
    """Egy nap bar-jaihoz: VWAP (kumulált), gördülő ATR. Új DataFrame-et ad vissza."""
    d = nap.reset_index(drop=True).copy()
    tp = (d["high"] + d["low"] + d["close"]) / 3.0
    vol = d["volume"].where(d["volume"] > 0, np.nan)
    d["vwap"] = (tp * d["volume"]).cumsum() / vol.cumsum()
    prev = d["close"].shift(1)
    tr = pd.concat([(d["high"] - d["low"]).abs(),
                    (d["high"] - prev).abs(),
                    (d["low"] - prev).abs()], axis=1).max(axis=1)
    d["atr"] = tr.rolling(14, min_periods=3).mean()
    return d


def orb(nap, or_bars=2, sl_atr=1.0, tp_r=2.0):
    """OPENING RANGE BREAKOUT: az első `or_bars` bar sávjának kitörése. Napi 1 setup
    (az első kitörés). Stop = sl_atr*ATR, cél = tp_r*R."""
    d = intraday_indik(nap)
    if len(d) < or_bars + 2:
        return []
    or_h = d["high"].iloc[:or_bars].max()
    or_l = d["low"].iloc[:or_bars].min()
    for i in range(or_bars, len(d) - 1):
        row = d.iloc[i]
        atr = row["atr"]
        if not (atr == atr and atr > 0):
            continue
        c = row["close"]
        if c > or_h:
            stop = c - sl_atr * atr
            return [dict(i=i, irany="long", belep=c, stop=stop, cel=c + tp_r * sl_atr * atr)]
        if c < or_l:
            stop = c + sl_atr * atr
            return [dict(i=i, irany="short", belep=c, stop=stop, cel=c - tp_r * sl_atr * atr)]
    return []


def momentum(nap, don=6, sl_atr=1.5, tp_r=2.0):
    """MOMENTUM / Donchian-kitörés VWAP-trendszűrővel: N-bar csúcs fölé long (ha VWAP
    felett vagyunk), N-bar mély alá short (ha VWAP alatt). Több setup is lehet naponta;
    a motor egyszerre egy pozíciót enged."""
    d = intraday_indik(nap)
    jelek = []
    for i in range(don, len(d) - 1):
        row = d.iloc[i]
        atr = row["atr"]
        if not (atr == atr and atr > 0 and row["vwap"] == row["vwap"]):
            continue
        hh = d["high"].iloc[i - don:i].max()
        ll = d["low"].iloc[i - don:i].min()
        c = row["close"]
        if c > hh and c > row["vwap"]:
            jelek.append(dict(i=i, irany="long", belep=c,
                              stop=c - sl_atr * atr, cel=c + tp_r * sl_atr * atr))
        elif c < ll and c < row["vwap"]:
            jelek.append(dict(i=i, irany="short", belep=c,
                              stop=c + sl_atr * atr, cel=c - tp_r * sl_atr * atr))
    return jelek


def efficiency_ratio(close, n):
    """Kaufman efficiency ratio (0..1): a nettó irányú mozgás / az össz megtett út.
    Magas = erős trend; alacsony = oldalazás/zaj. A mean-reverzió trendben veszélyes."""
    net = (close - close.shift(n)).abs()
    ut = close.diff().abs().rolling(n).sum()
    return net / ut.replace(0, np.nan)


def vwap_reverzio(nap, tav_atr=1.5, sl_atr=1.0, er_ablak=10, er_max=None):
    """VWAP-REVERZIÓ: ha az ár tav_atr*ATR-rel a VWAP FÖLÖTT van -> short a visszatérésre
    (cél = VWAP); ha ennyivel ALATT -> long. Stop = sl_atr*ATR a kilengés irányában.

    TREND-REZSIM SZŰRŐ (er_max): ha meg van adva, erős trendben (efficiency ratio > er_max)
    NEM fademel — itt jönnek a mean-reverzió nagy veszteségei. Alapból KI (er_max=None),
    hogy a régi viselkedés változatlan maradjon."""
    d = intraday_indik(nap)
    er = efficiency_ratio(d["close"], er_ablak) if er_max is not None else None
    jelek = []
    for i in range(3, len(d) - 1):
        row = d.iloc[i]
        atr = row["atr"]
        vwap = row["vwap"]
        if not (atr == atr and atr > 0 and vwap == vwap):
            continue
        # erős trend -> kihagyjuk (NaN ER esetén: nincs infó, engedjük)
        if er is not None and er.iloc[i] == er.iloc[i] and er.iloc[i] > er_max:
            continue
        elteres = row["close"] - vwap
        if elteres >= tav_atr * atr:
            jelek.append(dict(i=i, irany="short", belep=row["close"],
                              stop=row["close"] + sl_atr * atr, cel=vwap))
        elif elteres <= -tav_atr * atr:
            jelek.append(dict(i=i, irany="long", belep=row["close"],
                              stop=row["close"] - sl_atr * atr, cel=vwap))
    return jelek


def orb_trend(nap, or_bars=1, cel_r=None, max_belep_bar=8):
    """TREND-IRÁNYÚ OPENING RANGE BREAKOUT (Zarattini-stílus). Az első `or_bars` bar
    a nyitó tartomány; a KITÖRÉS IRÁNYÁBA lépünk (long a teteje fölött, short az alja
    alatt). Stop = a nyitó tartomány ELLENkező széle. Kilépés: EOD-ig tartás
    (cel_r=None → a trendnapot végigüljük) vagy cel_r*R célár. Napi 1 setup, és csak
    a nyitás utáni első `max_belep_bar` báron belül lépünk be (különben kimarad)."""
    d = intraday_indik(nap)
    if len(d) < or_bars + 2:
        return []
    or_h = float(d["high"].iloc[:or_bars].max())
    or_l = float(d["low"].iloc[:or_bars].min())
    if not (or_h > or_l):
        return []
    veg = min(len(d) - 1, or_bars + max_belep_bar)
    for i in range(or_bars, veg):
        c = float(d["close"].iloc[i])
        if c > or_h:
            cel = c + cel_r * (c - or_l) if cel_r else None
            return [dict(i=i, irany="long", belep=c, stop=or_l, cel=cel)]
        if c < or_l:
            cel = c - cel_r * (or_h - c) if cel_r else None
            return [dict(i=i, irany="short", belep=c, stop=or_h, cel=cel)]
    return []


def trend_pullback(nap, sl_atr=1.0, cel_r=2.0, kozelseg_atr=0.35):
    """TREND-KÖVETŐ VWAP-PULLBACK (NEM fade). Uptrendben (ár a VWAP fölött + VWAP
    emelkedik) egy VWAP-ra való visszahúzódásnál LONG a trend irányába; tükörképe short.
    Stop = sl_atr*ATR, cél = cel_r*R. A trendnapokat használja ki — pont ellentéte a
    reverziónak, ami trendben vérzett."""
    d = intraday_indik(nap)
    slope = d["vwap"].diff()
    jelek = []
    for i in range(5, len(d) - 1):
        row = d.iloc[i]
        atr = row["atr"]
        vwap = row["vwap"]
        if not (atr == atr and atr > 0 and vwap == vwap):
            continue
        if abs(row["close"] - vwap) > kozelseg_atr * atr:      # csak VWAP közelében (pullback)
            continue
        felette = (d["close"].iloc[max(0, i - 5):i] > d["vwap"].iloc[max(0, i - 5):i]).mean()
        if slope.iloc[i] > 0 and felette >= 0.6:
            jelek.append(dict(i=i, irany="long", belep=row["close"],
                              stop=row["close"] - sl_atr * atr, cel=row["close"] + cel_r * sl_atr * atr))
        elif slope.iloc[i] < 0 and felette <= 0.4:
            jelek.append(dict(i=i, irany="short", belep=row["close"],
                              stop=row["close"] + sl_atr * atr, cel=row["close"] - cel_r * sl_atr * atr))
    return jelek


STRATEGIAK = {
    "ORB (opening range)": orb,
    "Momentum (Donchian+VWAP)": momentum,
    "VWAP-reverzió": vwap_reverzio,
    "Trend-ORB (Zarattini)": orb_trend,
    "Trend-pullback (VWAP)": trend_pullback,
}
