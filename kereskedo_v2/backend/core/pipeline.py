# pipeline.py
# A KERESKEDÉSI DÖNTÉS EGYETLEN, KANONIKUS IMPLEMENTÁCIÓJA.
#
# MIÉRT KELL: a döntési lépések (lezárt gyertya kiválasztása, pontozás, LLM-vétó,
# méretezés, stop/cél szintek) korábban HÁROM helyen éltek párhuzamosan —
# app.py, runner.py, simulator.py. Ez a rendszer legdrágább hibaosztálya volt:
#   - a backtest a kitettség-limitet nem alkalmazta (más méret, mint élesben)
#   - a szimulátor kimaradt a vétó-mentességből (más döntés, mint élesben)
#   - a kriptó-ág külön elágazásokat kívánt minden fogyasztóban
# Minden ilyen eltérés csendben torzította a mérést, amire a hangolást építjük.
#
# EZ A MODUL TISZTA: nincs benne UI, bróker-hívás, hálózat vagy naplózás.
# Csak adat megy be és döntés jön ki -> teljesen unit-tesztelhető, és minden
# fogyasztó (élő app, headless runner, szimulátor) ugyanezt hívja.
#
# A GUARDOK (piac nyitva, session, blackout, pozíció-limit) SZÁNDÉKOSAN kívül
# maradnak: azok élő bróker-állapotot igényelnek, ami fogyasztónként eltér.

from dataclasses import dataclass, field

import pandas as pd

from core.strategy import (atr_bracket, pozicio_meret, score_entry,
                           score_entry_iranyos, score_entry_auto, veto_dontes)
import core.crypto as cr


@dataclass
class Parameterek:
    """A döntést befolyásoló összes beállítás egy helyen."""
    # min_score=6: a portfólió-visszamérés szerint a stratégia éle kizárólag a
    # 6/6 konfluenciájú jelzésekben van (min_score=4: -11,7%, min_score=6: +4,4%).
    min_score: int = 6
    allow_short: bool = True
    risk_pct: float = 1.0
    sl_atr: float = 2.0
    tp_atr: float = 4.0
    max_position_pct: float = 25.0
    kockazat_szorzo: float = 1.0          # makró-rezsim (pánikban 0 -> nincs méret)
    veto_bypass_kuszob: int = 5
    veto_ellentmondas_blokkol: bool = True
    gyertya_perc: int = 60                # a formálódó gyertya felismeréséhez
    kripto_trend_szuro: bool = True       # kriptót csak emelkedő SMA200 felett
    # KONFLUENCIA-MÓD (opcionális, alap "6/6"): "kapu_2_3" = iránytalan jelek kemény KAPUK,
    # csak az irányos jelek szavaznak (elég 2/3); "auto" = rezsim-váltó (erős trendben kapu+2/3,
    # oldalazásban szigorú 6/6). Kísérleti — NEM alap. Lásd v1 pipeline.py.
    konfluencia_mod: str = "kapu_2_3"   # éles alap 2026-08-18-tól (lásd v1 pipeline.py)
    irany_kuszob: int = 2
    rezsim_adx_kuszob: float = 25.0


@dataclass
class Jel:
    """A szabály nyers jelzése — az LLM-vétó ELŐTT."""
    symbol: str
    ervenyes: bool = False
    ok: str = ""                          # miért nem érvényes
    dontes: str = "KIVÁRÁS"
    pont: int = 0
    max_pont: int = 0
    reszletek: list = field(default_factory=list)
    ar: float = 0.0                       # jel-ár (lezárt gyertya záróára)
    elo_ar: float = 0.0                   # legfrissebb ár (formálódó gyertyából)
    atr: float = 0.0
    is_crypto: bool = False
    latest: object = None                 # a jel-gyertya (indikátor-pillanatképhez)
    prev: object = None


@dataclass
class Dontes:
    """A végleges döntés — vétó és méretezés után."""
    symbol: str
    dontes: str = "KIVÁRÁS"
    megjegyzes: str = ""
    qty: float = 0.0
    stop: float = None
    tp: float = None
    limit_vagta: bool = False             # a kitettség-limit vágta a méretet?
    kockazat_qty: float = 0.0


def lezart_gyertyak(df, most=None, gyertya_perc=60):
    """
    A még FORMÁLÓDÓ utolsó gyertya elhagyása.

    Az Alpaca visszaadja az épp épülő gyertyát is: annak a volumene részleges,
    az indikátorai percről percre változnak (a MACD-kereszteződés "villog").
    A backtest lezárt gyertyákkal dolgozik — ezért az élő futásnak is azzal kell.
    Visszaad: (df_lezart, eldobtunk_e_egyet)
    """
    if df is None or len(df) < 3:
        return df, False
    most = pd.Timestamp.now(tz="UTC") if most is None else pd.Timestamp(most)
    if most.tzinfo is None:
        most = most.tz_localize("UTC")
    utolso = pd.Timestamp(df.iloc[-1]["timestamp"])
    if utolso.tzinfo is None:
        utolso = utolso.tz_localize("UTC")
    if utolso + pd.Timedelta(minutes=gyertya_perc) > most:
        return df.iloc[:-1].copy(), True
    return df, False


def szabaly_jel(df, symbol, p: Parameterek, most=None):
    """
    1. FÁZIS — a szabály jelzése (az LLM-hívás ELŐTT).

    A pontozó ingyen fut, az LLM drága: ezért előbb ez dönt, és csak akkor
    hívunk LLM-et, ha van mit vétózni.
    """
    is_cr = cr.is_crypto(symbol)
    if df is None or getattr(df, "empty", True):
        return Jel(symbol=symbol, ok="nincs adat", is_crypto=is_cr)

    elo_ar = float(df.iloc[-1]["close"])
    df_l, _eldobva = lezart_gyertyak(df, most=most, gyertya_perc=p.gyertya_perc)
    if df_l is None or len(df_l) < 2:
        return Jel(symbol=symbol, ok="túl kevés lezárt gyertya",
                   elo_ar=elo_ar, is_crypto=is_cr)

    latest, prev = df_l.iloc[-1], df_l.iloc[-2]
    if pd.isna(latest.get("atr")) or pd.isna(latest.get("sma200")):
        return Jel(symbol=symbol, ok="indikátor még nem érvényes (bemelegítés)",
                   elo_ar=elo_ar, is_crypto=is_cr)

    # KONFLUENCIA-MÓD: 6/6 (score_entry), kapu+irányos, vagy rezsim-váltó auto.
    # KRIPTÓ: nincs short -> a szabály ELADÁS jelzését el sem engedjük.
    _short = p.allow_short and not is_cr
    if p.konfluencia_mod == "kapu_2_3":
        dontes, pont, max_pont, reszletek = score_entry_iranyos(
            prev, latest, allow_short=_short, min_score=p.irany_kuszob)
    elif p.konfluencia_mod == "auto":
        dontes, pont, max_pont, reszletek = score_entry_auto(
            prev, latest, allow_short=_short, min_score=p.irany_kuszob,
            rezsim_adx_kuszob=p.rezsim_adx_kuszob, strict_min_score=p.min_score)
    else:
        dontes, pont, max_pont, reszletek = score_entry(
            prev, latest, allow_short=_short, min_score=p.min_score)

    # KRIPTÓ TREND-SZŰRŐ: kriptót csak emelkedő SMA200 felett veszünk.
    if p.kripto_trend_szuro and is_cr and dontes == "VÉTEL":
        sma200, sma200_elozo = latest.get("sma200"), prev.get("sma200")
        emelkedo_felett = (pd.notna(sma200) and pd.notna(sma200_elozo)
                           and float(latest["close"]) > sma200 and sma200 > sma200_elozo)
        if not emelkedo_felett:
            dontes = "KIVÁRÁS"
            reszletek = list(reszletek) + ["- kriptó trend-szűrő (nincs emelkedő SMA200 felett)"]

    return Jel(symbol=symbol, ervenyes=True, dontes=dontes, pont=pont,
               max_pont=max_pont, reszletek=reszletek,
               ar=float(latest["close"]), elo_ar=elo_ar, atr=float(latest["atr"]),
               is_crypto=is_cr, latest=latest, prev=prev)


def vegleges_dontes(jel: Jel, portfolio, p: Parameterek, b_dontes=None):
    """
    2. FÁZIS — LLM-vétó + méretezés + stop/cél szintek.

    b_dontes: az LLM (B ág) döntése, vagy None ha nincs LLM a láncban.
    """
    if not jel.ervenyes:
        return Dontes(symbol=jel.symbol, megjegyzes=jel.ok)

    # KÖZÖS vétó-logika (strategy.veto_dontes)
    vegleges, megj = veto_dontes(
        jel.dontes, jel.pont, jel.max_pont, b_dontes,
        veto_bypass_kuszob=p.veto_bypass_kuszob,
        veto_ellentmondas_blokkol=p.veto_ellentmondas_blokkol)

    stop, tp = atr_bracket(jel.ar, jel.atr, vegleges, sl_atr=p.sl_atr, tp_atr=p.tp_atr,
                           crypto=jel.is_crypto)

    # Ha az irányjelzés megvan, de nem képződött ÉRVÉNYES stop/cél (pl. olcsó
    # kriptónál a kerekítés összeejtené a stopot a belépéssel), akkor NEM lépünk be.
    # Stop nélküli pozíció a rendszer legfontosabb szabályát sértené.
    if vegleges in ("VÉTEL", "ELADÁS") and (stop is None or tp is None):
        return Dontes(symbol=jel.symbol, dontes="KIVÁRÁS",
                      megjegyzes="érvénytelen stop/cél az árszinten (túl kicsi ATR)")

    # MÉRETEZÉS: kriptónál tört, részvénynél egész — de a szabály ugyanaz:
    # a kockázat-alapú méret és a kitettség-limit közül a KISEBBIK nyer.
    if jel.is_crypto:
        qty, vagta = cr.crypto_qty(
            portfolio, jel.ar, jel.atr,
            risk_pct=p.risk_pct * p.kockazat_szorzo, sl_atr=p.sl_atr,
            max_position_pct=p.max_position_pct)
        kockazat_qty = qty
    else:
        qty, kockazat_qty, _max_qty, vagta = pozicio_meret(
            portfolio, jel.ar, jel.atr, p.risk_pct, p.sl_atr,
            p.max_position_pct, kockazat_szorzo=p.kockazat_szorzo)

    return Dontes(symbol=jel.symbol, dontes=vegleges, megjegyzes=megj,
                  qty=qty, stop=stop, tp=tp, limit_vagta=vagta,
                  kockazat_qty=kockazat_qty)


def belepesre_kesz(dontes: Dontes):
    """Van-e egyáltalán mit végrehajtani? (irány + pozitív méret)"""
    return dontes.dontes in ("VÉTEL", "ELADÁS") and dontes.qty > 0
