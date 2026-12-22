# simulation.py
# SZIMULÁCIÓS MOTOR — a bot visszajátszása múltbeli adaton úgy, mintha ÉLESBEN futna.
#
# ALAPELV: NINCS LOOKAHEAD. A virtuális óra egy múltbeli időpontot mutat, és a
# rendszer kizárólag az addig ismert adatot látja — pont úgy, ahogy élesben.
#
# Mit ad "élethűen":
#   - virtuális óra (SimOra), amit a stratégia ugyanúgy használ, mint az igazit
#   - gyertyák az adott pillanatig (a formálódó gyertyát ugyanúgy elhagyjuk)
#   - POINT-IN-TIME hírek: az Alpaca hír-API start/end paraméterrel, tehát az
#     LLM pontosan azokat a híreket kapja, amik AKKOR léteztek
#   - szimulált bróker: bracket stop/cél, trailing stop, P/L, equity-görbe
#
# Az indikátorokat a TELJES adatsoron előre kiszámoljuk, mert minden indikátor
# kizárólag visszafelé néz (SMA, RSI, MACD, ATR, ADX, percentilis) — így a
# szeletelés matematikailag azonos azzal, mintha minden lépésben újraszámolnánk.

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
from dataclasses import dataclass, field

import pandas as pd

from strategy import add_indicators, uj_trailing_stop


# ----------------------------------------------------------------------
# VIRTUÁLIS ÓRA
# ----------------------------------------------------------------------
class SimOra:
    """A szimuláció 'most'-ja. Minden időfüggő döntés ezt használja."""

    def __init__(self, kezdet):
        self.most = pd.Timestamp(kezdet)
        if self.most.tzinfo is None:
            self.most = self.most.tz_localize("UTC")

    def allit(self, ts):
        ts = pd.Timestamp(ts)
        self.most = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")

    def __repr__(self):
        return f"SimOra({self.most:%Y-%m-%d %H:%M} UTC)"


# ----------------------------------------------------------------------
# SZIMULÁLT POZÍCIÓ ÉS BRÓKER
# ----------------------------------------------------------------------
@dataclass
class SimPozicio:
    symbol: str
    qty: float                 # + long, - short
    avg_entry_price: float
    current_price: float
    stop: float = None
    tp: float = None
    entry_atr: float = None
    extremum: float = None
    belepes_ido: object = None

    @property
    def oldal(self):
        return "long" if self.qty > 0 else "short"

    @property
    def unrealized_pl(self):
        return (self.current_price - self.avg_entry_price) * self.qty

    @property
    def unrealized_plpc(self):
        alap = abs(self.avg_entry_price * self.qty)
        return (self.unrealized_pl / alap) if alap else 0.0


@dataclass
class SimBroker:
    """
    Szimulált papírszámla. Ugyanazt a felületet adja, amit az élő app használ:
    pozíciók, bracket megbízás, zárás, számlaállapot.
    """
    kezdo_toke: float = 100_000.0
    slippage_bps: float = 5.0
    keszpenz: float = None
    poziciok: dict = field(default_factory=dict)
    trade_naplo: list = field(default_factory=list)
    equity_naplo: list = field(default_factory=list)
    nap_eleji_equity: float = None
    aktualis_nap: object = None

    def __post_init__(self):
        if self.keszpenz is None:
            self.keszpenz = self.kezdo_toke
        if self.nap_eleji_equity is None:
            self.nap_eleji_equity = self.kezdo_toke

    # --- számlaállapot ---
    def equity(self):
        return self.keszpenz + sum(p.current_price * p.qty for p in self.poziciok.values())

    def vasarloero(self):
        return max(0.0, self.keszpenz)

    def napi_pnl(self):
        return self.equity() - self.nap_eleji_equity

    def get_all_positions(self):
        return list(self.poziciok.values())

    # --- megbízások ---
    def submit_bracket_order(self, symbol, dontes, qty, stop, tp, ar, atr=None, ido=None):
        """Piaci belépés + bracket stop/cél. A fill az adott ár + slippage."""
        if qty < 1 or symbol in self.poziciok:
            return False
        slip = self.slippage_bps / 10_000.0
        if dontes == "VÉTEL":
            fill = ar * (1 + slip)
            elojeles = qty
            self.keszpenz -= qty * fill
        else:
            fill = ar * (1 - slip)
            elojeles = -qty
            self.keszpenz += qty * fill

        self.poziciok[symbol] = SimPozicio(
            symbol=symbol, qty=elojeles, avg_entry_price=fill, current_price=ar,
            stop=stop, tp=tp, entry_atr=atr, extremum=ar, belepes_ido=ido)
        self.trade_naplo.append({
            "idopont": ido, "symbol": symbol, "esemeny": "BELÉPÉS", "irany": dontes,
            "qty": qty, "ar": round(fill, 4), "stop": stop, "tp": tp, "pnl": 0.0})
        return True

    def close_position(self, symbol, ar=None, ok="kézi", ido=None):
        p = self.poziciok.get(symbol)
        if p is None:
            return False
        ar = p.current_price if ar is None else ar
        slip = self.slippage_bps / 10_000.0
        fill = ar * (1 - slip) if p.qty > 0 else ar * (1 + slip)
        pnl = (fill - p.avg_entry_price) * p.qty
        self.keszpenz += p.qty * fill
        self.trade_naplo.append({
            "idopont": ido, "symbol": symbol, "esemeny": "ZÁRÁS", "irany": ok,
            "qty": abs(p.qty), "ar": round(fill, 4), "stop": p.stop, "tp": p.tp,
            "pnl": round(pnl, 2)})
        del self.poziciok[symbol]
        return True

    # --- gyertyánkénti karbantartás ---
    def gyertya_feldolgozas(self, symbol, gyertya, ido, trail_atr=0.0,
                            breakeven=True, sl_atr=2.0):
        """
        Egy új gyertya hatása a nyitott pozícióra: stop/cél érintés (konzervatívan
        a stopot nézve előbb), majd trailing stop és extrémum frissítés.
        """
        p = self.poziciok.get(symbol)
        if p is None:
            return None

        low, high, close = float(gyertya["low"]), float(gyertya["high"]), float(gyertya["close"])
        kilepes, ok = None, None
        if p.qty > 0:
            if p.stop is not None and low <= p.stop:
                kilepes, ok = p.stop, "STOP"
            elif p.tp is not None and high >= p.tp:
                kilepes, ok = p.tp, "CÉL"
        else:
            if p.stop is not None and high >= p.stop:
                kilepes, ok = p.stop, "STOP"
            elif p.tp is not None and low <= p.tp:
                kilepes, ok = p.tp, "CÉL"

        if kilepes is not None:
            self.close_position(symbol, ar=kilepes, ok=ok, ido=ido)
            return ok

        # nincs kilépés — ár és trailing frissítése
        p.current_price = close
        p.extremum = max(p.extremum, close) if p.qty > 0 else min(p.extremum, close)
        if p.entry_atr:
            from crypto import is_crypto
            uj = uj_trailing_stop(p.oldal, p.avg_entry_price, p.entry_atr, p.extremum,
                                  p.stop, trail_atr=trail_atr, breakeven=breakeven,
                                  sl_atr=sl_atr, crypto=is_crypto(symbol))
            if uj is not None:
                p.stop = uj
        return None

    def arak_frissitese(self, arak):
        """Nyitott pozíciók árának frissítése (ha nem volt új gyertya)."""
        for sym, ar in arak.items():
            if sym in self.poziciok:
                self.poziciok[sym].current_price = float(ar)

    def equity_rogzites(self, ido):
        self.equity_naplo.append({"idopont": ido, "equity": self.equity(),
                                  "keszpenz": self.keszpenz, "poziciok": len(self.poziciok)})

    def napvaltas_ellenorzes(self, ido, ny_tz):
        """Új kereskedési nap kezdetén nullázza a napi PnL alapot."""
        nap = pd.Timestamp(ido).tz_convert(ny_tz).date()
        if nap != self.aktualis_nap:
            self.aktualis_nap = nap
            self.nap_eleji_equity = self.equity()
            return True
        return False


# ----------------------------------------------------------------------
# ADATBETÖLTÉS ÉS SZELETELÉS
# ----------------------------------------------------------------------
def adatok_betoltese(symbols, kezdet, veg, timeframe_str, fetch_fuggveny, halado=None):
    """
    Historikus gyertyák + ELŐRE kiszámolt indikátorok szimbólumonként.
    fetch_fuggveny(symbol, napok, timeframe) -> DataFrame (a backtest.fetch_data).
    Az indikátorok kizárólag visszafelé néznek, ezért az előszámítás nem okoz
    lookahead-et: a szeletelés ugyanazt adja, mint a lépésenkénti újraszámolás.
    """
    kezdet = pd.Timestamp(kezdet, tz="UTC") if pd.Timestamp(kezdet).tzinfo is None else pd.Timestamp(kezdet)
    veg = pd.Timestamp(veg, tz="UTC") if pd.Timestamp(veg).tzinfo is None else pd.Timestamp(veg)

    # BEMELEGÍTÉS: az SMA200 és az ATR-percentilis (rolling 100) együtt ~300 lezárt
    # gyertyát kíván, mielőtt az ELSŐ érvényes jel megszülethet. Ezt naptári napra
    # kell váltani, és ez IDŐSÍKONKÉNT gyökeresen más:
    #   napi:   300 kereskedési nap  -> ~420 naptári nap
    #   órás:   300 / 6.5 per nap    -> ~46 kereskedési nap -> ~65 naptári nap
    #   15 perc: 300 / 26 per nap    -> ~12 kereskedési nap -> ~17 naptári nap
    # Enélkül a szimulált időszakban minden sor NaN indikátort kapna, és SOHA
    # nem születne jelzés — a szimuláció "fut, de nem történik semmi".
    bemelegites_nap = {"day": 700, "hour": 120, "15min": 45, "minute": 20}.get(timeframe_str, 120)
    napok = (pd.Timestamp.now(tz="UTC") - kezdet).days + bemelegites_nap

    adat = {}
    # A lekérdezés végét a szimuláció végére korlátozzuk: gyorsabb, és nem ütközik
    # az ingyenes csomag "utolsó 15 perc" korlátjába.
    veg_kerés = min(veg, pd.Timestamp.now(tz="UTC") - pd.Timedelta(minutes=20))
    for i, s in enumerate(symbols, 1):
        if halado:
            halado(i, len(symbols), s)
        try:
            df = fetch_fuggveny(s, napok, timeframe_str, end=veg_kerés.to_pydatetime())
        except TypeError:      # régebbi fetch_data, ami nem ismeri az end paramétert
            df = fetch_fuggveny(s, napok, timeframe_str)
        if df is None or df.empty:
            continue
        df = df.copy()
        df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
        df = df.sort_values("timestamp").reset_index(drop=True)
        df = add_indicators(df)
        adat[s] = df[df["timestamp"] <= veg].reset_index(drop=True)
    return adat


def gyertyak_eddig(df, ts, csak_lezart=True, gyertya_perc=60):
    """
    A megadott időpontig ISMERT gyertyák. Ha csak_lezart, a még formálódó
    gyertyát elhagyjuk — ugyanaz a szabály, mint az élő appban.
    """
    if df is None or df.empty:
        return None
    ts = pd.Timestamp(ts)
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    resz = df[df["timestamp"] <= ts]
    if resz.empty:
        return None
    if csak_lezart and not resz.empty:
        utolso = resz["timestamp"].iloc[-1]
        if utolso + pd.Timedelta(minutes=gyertya_perc) > ts:
            resz = resz.iloc[:-1]
    return resz.reset_index(drop=True) if len(resz) >= 2 else None


def idopontok(adat, kezdet, veg):
    """A szimuláció lépései: az összes gyertya-időbélyeg az intervallumban."""
    ossz = set()
    for df in adat.values():
        m = df[(df["timestamp"] >= pd.Timestamp(kezdet)) & (df["timestamp"] <= pd.Timestamp(veg))]
        ossz |= set(m["timestamp"].tolist())
    return sorted(ossz)


# ----------------------------------------------------------------------
# POINT-IN-TIME HÍREK (az LLM élethű bemenete)
# ----------------------------------------------------------------------
def hirek_pont_ideju(symbol, ts, news_client, news_request_cls, limit=5, napok_vissza=3):
    """
    A megadott IDŐPONTIG megjelent hírek — se előbb, se később.
    Ez teszi élethűvé az LLM bemenetét: pontosan azt látja, amit akkor láthatott.
    Hiba esetén üres szöveg (a szimuláció nem áll meg külső hiba miatt).
    """
    try:
        ts = pd.Timestamp(ts)
        if ts.tzinfo is None:
            ts = ts.tz_localize("UTC")
        kerés = news_request_cls(symbols=symbol,
                                 start=(ts - pd.Timedelta(days=napok_vissza)).to_pydatetime(),
                                 end=ts.to_pydatetime(),
                                 limit=limit)
        valasz = news_client.get_news(kerés)
        df = valasz.df
        if df is None or df.empty:
            return "Nincsenek friss hírek."
        return "".join(f"- {h}\n" for h in df["headline"].head(limit))
    except Exception:
        return "Nincsenek friss hírek."
