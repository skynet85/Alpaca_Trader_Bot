# jeloltek.py
# JELÖLTSZŰRŐ — kereskedhető-e egyáltalán ez a papír, MIELŐTT elemeznénk?
#
# A PROBLÉMA (2026-07-22): a bot 45 irányjelzést adott, amiből 1 lett pozíció.
# A screener rendszeresen olcsó, illikvid mikrocapeket hozott (INLF, ZCMD,
# LABT, CHAI, SXTC), a stratégia lelkesen adott rájuk 6/6 pontot, aztán a
# spread-szűrő kidobta őket. Egyedül az INLF 8 jelzést és 8 LLM-hívást evett
# meg — olyan papírra, amit soha nem fogunk megkötni.
#
# EZ NEM STRATÉGIAI KÉRDÉS. A stratégia jól működött: a jelzések valósak
# voltak, a szűrők helyesen fogták meg őket. A baj az, hogy ezek a papírok
# BE SEM KERÜLHETNÉNEK a jelöltlistába.
#
# A KÜSZÖBÖK EMPIRIKUSAK, nem tippeltek. A 2026-07-22-én elemzett 30 részvény
# adata kézi címkézés nélkül kettéválik:
#
#     18 kereskedhető :  ATR%  0,13– 2,37 %   forgalom  $33,4M–849,9M
#     12 problémás    :  ATR%  5,41–52,28 %   forgalom  $ 0,1M–  7,9M
#
# Mindhárom mutatóban valódi rés van (2,37 -> 5,41 %, ill. 7,9M -> 33,4M),
# a küszöbök ebbe a résbe esnek.
#
# A KERESKEDÉSI LOGIKA is ugyanide vezet: a stop 2×ATR távol van. Ha az ATR
# az ár 5%-a, a stop 10%-ra van, és egy ilyen papírnak szerkezetileg széles a
# spreadje. A spread-szűrő a spreadet az ATR 10%-ában maximálja, ami 5%-os
# ATR-nél épp az ár 0,5%-a — vagyis a két szűrő ott találkozik. Efelett a
# papír már nem daytrade-jelölt, hanem lottószelvény.
#
# EZ A MODUL TISZTA: nincs benne hálózat, UI vagy bróker-hívás.

from dataclasses import dataclass

# ---------------------------------------------------------------- küszöbök
# Az alapértelmezések a fenti mérésből származnak. Az `atr_pct` a DÖNTÉSI
# időkeret gyertyáira vonatkozik (alapban óra), nem napi ATR-re.
MIN_BAR_FORGALOM = 20_000_000.0   # $/gyertya — a rés 7,9M és 33,4M között
MAX_ATR_PCT = 4.0                 # % — a rés 2,37% és 5,41% között
MIN_AR = 5.0                      # $ — penny stockok tick- és spread-viszonyai
MAX_AR = 2000.0                   # $ — efelett egy pozíció sem fér a limitbe

# MINIMÁLIS VOLATILITÁS — 2026-11-14, a teljes futási történetből (141 valós kötés).
# Ahol a 15 PERCES ATR az ár 0,45%-a alatt volt (főleg GOOGL, AAPL, MSFT, részben
# SPY/QQQ), ott a stop (2×ATR) az ártól kevesebb mint ~0,9%-ra került:
#     ATR < 0,45% : 45 kötés, átlag −0,28R (1. félév −0,27R, 2. félév −0,29R), stop-arány 38%
#     ATR ≥ 0,45% : 96 kötés, átlag +0,08R,                                    stop-arány 21%
# Egyszeri tesztben p = 0,009, de ~20 összevetés egyike volt, a szimuláció pedig
# gyengébben mutatja (−0,03R vs +0,09R, p = 0,33) — tehát ÍGÉRETES, NEM BIZONYÍTOTT.
# Ezért: a Kuszobok alapja 0 (KI); az app és a runner adja meg kifejezetten, és a
# kiszűrt szabály-jel a naplóba kerül ("szabály-jel: ..."), hogy a hatás mérhető legyen.
# FIGYELEM: a küszöb a 15 perces gyertyákra van kalibrálva. Órás gyertyán az ATR
# nagyjából a duplája, ott ez a szűrő alig fog — külön kellene kalibrálni.
MIN_ATR_PCT = 0.45                # % — a 15 perces ATR az ár %-ában


@dataclass
class Kuszobok:
    """A szűrő beállításai. Kriptóra külön értékek kellenek (lásd kripto_kuszobok)."""
    min_bar_forgalom: float = MIN_BAR_FORGALOM
    max_atr_pct: float = MAX_ATR_PCT
    min_atr_pct: float = 0.0          # 0 = KI; az élő futás MIN_ATR_PCT-t ad meg
    min_ar: float = MIN_AR
    max_ar: float = MAX_AR
    forgalom_kotelezo: bool = True    # hiányzó forgalom-adat elutasít-e


def kripto_kuszobok():
    """
    Kriptóra a részvény-küszöbök értelmetlenek:
      - az ár bármi lehet ($0,17-es ADA és $66 000-es BTC egyaránt érvényes,
        mert a mennyiség tört lehet)
      - az Alpaca kriptó bar-jainak volumene gyakran 0 vagy hiányos, tehát a
        forgalom-adatra nem lehet elutasítást alapozni
    Az ATR%-korlát viszont MARAD: egy 20%-os ATR-ű token ugyanúgy
    kereskedhetetlen, mint egy ilyen részvény.
    """
    # A minimális volatilitás részvény-mérésből származik — kriptóra nem vonatkozik.
    return Kuszobok(min_bar_forgalom=0.0, max_atr_pct=MAX_ATR_PCT, min_atr_pct=0.0,
                    min_ar=0.0, max_ar=float("inf"), forgalom_kotelezo=False)


@dataclass
class Metrikak:
    """Egy jelölt likviditási képe."""
    symbol: str
    ar: float = 0.0
    bar_forgalom: float = None     # ár × gyertya-volumen
    atr_pct: float = None          # ATR az ár %-ában
    tradable: bool = True
    shortable: bool = True


def _szam(x):
    """float vagy None — NaN-t is None-ná alakít."""
    try:
        if x is None:
            return None
        f = float(x)
        return None if f != f else f          # NaN-teszt külső függvény nélkül
    except (TypeError, ValueError):
        return None


def metrikak(symbol, ar, volumen=None, atr=None, tradable=True, shortable=True):
    """Nyers adatból a szűréshez szükséges mutatók."""
    ar_ = _szam(ar) or 0.0
    vol = _szam(volumen)
    atr_ = _szam(atr)
    return Metrikak(
        symbol=symbol, ar=ar_,
        bar_forgalom=(ar_ * vol) if (vol is not None and ar_ > 0) else None,
        atr_pct=(atr_ / ar_ * 100.0) if (atr_ is not None and ar_ > 0) else None,
        tradable=bool(tradable), shortable=bool(shortable))


def megfelel(m: Metrikak, k: Kuszobok = None, irany=None):
    """
    Kereskedhető-e ez a jelölt? Visszaad: (megfelel, indok)

    irany: 'VÉTEL' / 'ELADÁS' / None — ELADÁS-nál a shortolhatóság is számít.

    ELV: csak akkor utasítunk el, ha VAN adatunk rá. Hiányzó mutató miatt nem
    dobunk ki egy papírt (kivéve ha a forgalom kötelező) — ugyanaz a
    graceful degradation, mint a spread-szűrőnél.
    """
    k = k or Kuszobok()

    if not m.tradable:
        return False, "nem kereskedhető az Alpacán"
    if irany == "ELADÁS" and not m.shortable:
        return False, "nem shortolható"

    if k.min_ar and m.ar and m.ar < k.min_ar:
        return False, f"túl olcsó (${m.ar:.2f} < ${k.min_ar:.0f})"
    if k.max_ar and m.ar and m.ar > k.max_ar:
        return False, f"túl drága (${m.ar:,.0f} > ${k.max_ar:,.0f})"

    if m.bar_forgalom is None:
        if k.forgalom_kotelezo and k.min_bar_forgalom > 0:
            return False, "nincs forgalom-adat"
    elif k.min_bar_forgalom and m.bar_forgalom < k.min_bar_forgalom:
        return False, (f"illikvid (${m.bar_forgalom/1e6:.1f}M/gyertya < "
                       f"${k.min_bar_forgalom/1e6:.0f}M)")

    if m.atr_pct is not None and k.max_atr_pct and m.atr_pct > k.max_atr_pct:
        return False, (f"túl volatilis (ATR az ár {m.atr_pct:.1f}%-a > "
                       f"{k.max_atr_pct:.0f}%) — szerkezetileg széles spread")

    if m.atr_pct is not None and k.min_atr_pct and m.atr_pct < k.min_atr_pct:
        return False, (f"túl csendes (ATR az ár {m.atr_pct:.2f}%-a < "
                       f"{k.min_atr_pct:.2f}%) — a stop túl közel kerülne az árhoz")

    return True, ""


def szabaly_jel_megjegyzes(dontes, pont, max_pont):
    """A jelöltszűrő által eldobott SZABÁLY-JEL nyoma a naplóban.

    A szűrő az LLM-hívás és a kiosztás ELŐTT dob, ezért a napló eddig csak annyit
    mutatott: KIVÁRÁS, 0 pont. Így utólag nem volt mérhető, mit ért volna a
    kiszűrt jel. Ez a rövid, géppel olvasható utótag megőrzi az irányt és a pontot:
        "; szabály-jel: VÉTEL 3/3"
    KIVÁRÁS-nál üres (nincs mit megőrizni).
    """
    if dontes not in ("VÉTEL", "ELADÁS"):
        return ""
    try:
        return f"; szabály-jel: {dontes} {int(pont)}/{int(max_pont)}"
    except (TypeError, ValueError):
        return f"; szabály-jel: {dontes}"


def szures(jeloltek, k: Kuszobok = None):
    """
    Metrikák listájának szűrése.
    Visszaad: (atengedett_symbolok, elutasitasok) — az elutasítás (symbol, indok).
    """
    at, el = [], []
    for m in jeloltek:
        ok, indok = megfelel(m, k)
        (at.append(m.symbol) if ok else el.append((m.symbol, indok)))
    return at, el


def osszefoglalo(elutasitasok):
    """Elutasítási okok darabszáma — a naplóhoz és a felülethez."""
    okok = {}
    for _s, indok in elutasitasok:
        kulcs = indok.split(" (")[0].split(" —")[0]
        okok[kulcs] = okok.get(kulcs, 0) + 1
    return dict(sorted(okok.items(), key=lambda x: -x[1]))
