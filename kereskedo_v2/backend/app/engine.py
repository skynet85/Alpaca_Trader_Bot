"""
engine.py — a kereskedési MOTOR: a teljes döntés → végrehajtás → pozíciókezelés
lánc, aszinkron háttérfeladatként.

Ez a v1 app.py/runner.py ciklusának szerver-oldali, letisztázott megfelelője.
A döntéseket VÉGIG a valódi core modulok hozzák:

    jeloltek.megfelel     — kereskedhető-e a papír (likviditás, ár, volatilitás)
    strategy.add_indicators + pipeline.szabaly_jel — a szabály jelzése
    pipeline.vegleges_dontes — vétó + méretezés + stop/cél szintek
    execution.spread_ok   — a spread elfogadható-e (ha van quote)
    strategy.uj_trailing_stop + orders — a nyitott pozíció stopjának kezelése

A ciklus egyetlen lépése:
  1. (mock) árak léptetése + stop/cél kiütés kiértékelése
  2. nyitott pozíciók: trailing stop + hiányzó stop pótlása
  3. minden figyelt, nem-tartott papír: jelöltszűrő → jel → döntés → végrehajtás
  4. (mock) ha egy kör nem adott végrehajtható jelzést, egy [demó] belépés,
     hogy a végrehajtási és kezelési lánc láthatóan, valósan fusson
  5. események közzététele (pozíciók, jelöltek, jelzés, ügylet, státusz, napló)

Élesben a 4. lépés kimarad (settings.trading_mode != 'mock').
"""

import asyncio
import time
from datetime import datetime, timezone

import core.pipeline as pl
import core.jeloltek as jlt
import core.strategy as strat
import core.execution as ex
import core.data_sources as ds
import core.assets as assets

from .broker import broker_gyar, Broker, MockBroker, Megbizas
from .marketdata import data_gyar
from .hub import hub
from . import schemas as S
from . import store
from . import llm
from . import notifications as notif
from .screener import screener_gyar
from .stream import stream_gyar


ALAP_WATCHLIST = ["QQQ", "NVDA", "AMD", "SMCI", "TSLA", "AAPL", "MSFT", "SPY",
                  "BTC/USD", "ETH/USD", "SOL/USD"]


class Motor:
    def __init__(self, settings) -> None:
        self.settings = settings
        self.market = data_gyar(settings)
        self.broker: Broker = broker_gyar(settings, self.market)
        self.screener = screener_gyar(settings)
        self.stream = stream_gyar(settings, hub)
        self._mod = getattr(settings, "trading_mode", "mock")
        self.params = S.Parameterek(
            min_score=getattr(settings, "min_score", 4),
            kockazat_pct=getattr(settings, "kockazat_pct", 1.0),
            max_parhuzamos_pozicio=getattr(settings, "max_parhuzamos_pozicio", 3))
        self.watchlist = list(ALAP_WATCHLIST)

        self._fut = False
        self._task: asyncio.Task | None = None
        self._indult: float | None = None
        self._ciklusok = 0
        self._utolso_ciklus: datetime | None = None
        self._demo_index = 0

        # --- a kockázati/időzítési őrök állapota ---
        self._belepes_ido: dict[str, datetime] = {}   # symbol -> nyitás ideje
        self._nap: str = ""                            # az aktuális kereskedési nap
        self._napi_realizalt: float = 0.0              # ma realizált P/L
        self._nap_leallt: bool = False                 # napi limit elérve?
        self._napi_csucs: float = 0.0                  # a nap eddigi legjobb P/L (profit-védő)
        self._profit_vedelem_kilepett: bool = False    # a profit-védő kiszállt-e ma
        self._rezsim: dict = {"rezsim": "ISMERETLEN", "kockazat_szorzo": 1.0}
        self._rezsim_frissitve: float = 0.0
        self._earnings: dict[str, list] = {}           # symbol -> earnings dátumok (cache)
        store.init()

    # ----------------------------------------------------------- vezérlés
    async def indit(self) -> None:
        if self._fut:
            return
        self._fut = True
        self._indult = time.monotonic()
        try:
            self.stream.indit(asyncio.get_running_loop())   # élő fill-stream (élesben)
        except Exception:
            pass
        self._task = asyncio.create_task(self._hurok())
        await self._statusz("motor elindult")

    async def leallit(self) -> None:
        self._fut = False
        if self._task:
            self._task.cancel(); self._task = None
        try:
            self.stream.leallit()
        except Exception:
            pass
        await self._statusz("motor leállt")

    async def egy_ciklus(self) -> None:
        await self._ciklus()

    def beallit_params(self, uj: S.Parameterek) -> None:
        self.params = uj

    def beallit_watchlist(self, symbols: list[str]) -> None:
        self.watchlist = [s.strip().upper() if "/" not in s else s.strip()
                          for s in symbols if s.strip()]

    def screener_futtat(self, hozzaad: bool = False) -> list[dict]:
        """A screener lefuttatása. hozzaad=True esetén az átengedett neveket a
        watchlisthez adja (duplikátum nélkül)."""
        at, reszletek = self.screener.jeloltek(self.params)
        if hozzaad and at:
            meglevo = set(self.watchlist)
            self.watchlist += [s for s in at if s not in meglevo]
        return reszletek

    # ----------------------------------------------------------- státusz
    def statusz_modell(self) -> S.MotorStatusz:
        szla = None
        try:
            szla = self.broker.szamla()
        except Exception:
            pass
        return S.MotorStatusz(
            allapot="fut" if self._fut else "áll",
            mod=self._mod if self._mod in ("mock", "paper", "live") else "mock",
            fut_ota_mp=round(time.monotonic() - self._indult, 1) if self._indult else 0.0,
            ciklusok=self._ciklusok,
            nyitott_poziciok=len(self._poz_biztos()),
            utolso_ciklus=self._utolso_ciklus,
            portfolio_ertek=szla.portfolio_ertek if szla else None,
            napi_pl=szla.napi_pl if szla else None, uzenet="")

    async def _statusz(self, uzenet: str = "") -> None:
        m = self.statusz_modell(); m.uzenet = uzenet
        await hub.kozzetesz("statusz", m)

    async def _naplo(self, szint: str, szoveg: str) -> None:
        await hub.kozzetesz("napló", {"szint": szint, "szoveg": szoveg})

    # ------------------------------------------------------------- ciklus
    async def _hurok(self) -> None:
        try:
            while self._fut:
                await self._ciklus()
                await asyncio.sleep(max(2, int(self.settings.ciklus_masodperc)))
        except asyncio.CancelledError:
            pass

    async def _ciklus(self) -> None:
        self._ciklusok += 1
        self._utolso_ciklus = datetime.now(timezone.utc)
        if isinstance(self.broker, MockBroker):
            self.broker.nonce(self._ciklusok)
            if hasattr(self.market, "lep"):
                self.market.lep()          # az élő árak egy simán léptetett lépése

        self._napi_nullazas()              # új nap -> a napi számlálók nullázása
        self._rezsim_frissit()             # makró-rezsim (ritkán, gyorsítótárazva)
        await self._napvegi_zaras()        # a piaczárás előtt minden részvény zárása

        # 1. stop/cél kiütés (mock) — a realizált P/L a napi limitbe számít
        if isinstance(self.broker, MockBroker):
            for z in self.broker.kiertekel():
                store.ugylet(z.symbol, z.qty, z.belepes_ar, z.kilepes_ar, z.pl, z.ok)
                self._napi_realizalt += z.pl
                self._belepes_ido.pop(z.symbol, None)
                notif.zaras(z.symbol, z.ok, z.pl)
                await hub.kozzetesz("ügylet", self._ugylet_modell(z))
                await self._naplo("info", f"{z.symbol} zárva — {z.ok} ({z.pl:+.2f})")
            self._napi_ellenoriz()

        # 1b. NAPI PROFIT-VÉDŐ (trailing give-back): a napi csúcs alá esve zár + leáll
        await self._profit_vedelem()

        # 2. nyitott pozíciók kezelése (trailing + hiányzó stop pótlása)
        await self._poziciokat_kezel()

        # 3. új belépések
        tortent_belepes = await self._belepeseket_keres()

        # 4. mock demó-belépés, ha semmi nem történt
        if not tortent_belepes and isinstance(self.broker, MockBroker):
            await self._demo_belepes()

        # 5. események
        await hub.kozzetesz("pozíciók", self._poz_modell())
        await hub.kozzetesz("jelöltek", self._jeloltek_modell())
        szla = self.broker.szamla()
        store.equity_pont(szla.portfolio_ertek, szla.napi_pl)
        await self._statusz(f"{self._ciklusok}. ciklus kész")

    # ------------------------------------------------------- pozíciókezelés
    async def _poziciokat_kezel(self) -> None:
        most = datetime.now(timezone.utc)
        for p in self._poz_biztos():
            oldal = "long" if p.qty > 0 else "short"

            # IDŐALAPÚ KILÉPÉS: ha a pozíció túl régóta él, zárjuk.
            if self.params.ido_kilepes_perc > 0:
                be = self._belepes_ido.get(p.symbol)
                if be and strat.ido_alapu_kilepes_sim(be, most, self.params.ido_kilepes_perc):
                    ok, uz = self.broker.zar(p.symbol, ok="időalapú kilépés")
                    if ok:
                        self._belepes_ido.pop(p.symbol, None)
                        if isinstance(self.broker, MockBroker) and self.broker._zarasok:
                            z = self.broker._zarasok[-1]
                            store.ugylet(z.symbol, z.qty, z.belepes_ar, z.kilepes_ar, z.pl, z.ok)
                            self._napi_realizalt += z.pl
                            await hub.kozzetesz("ügylet", self._ugylet_modell(z))
                            self._napi_ellenoriz()
                        await self._naplo("info", f"⏱️ {p.symbol} zárva — időalapú kilépés")
                    continue
            entry_atr = abs(p.belepes_ar - (getattr(self.broker, "_stopok", {}).get(p.symbol, p.belepes_ar))) \
                / max(self.params.sl_atr, 0.1) or (p.belepes_ar * 0.01)
            # hiányzó stop pótlása — a rendszer alapszabálya
            if not self.broker.van_stop(p.symbol):
                stop = (p.belepes_ar - self.params.sl_atr * entry_atr if oldal == "long"
                        else p.belepes_ar + self.params.sl_atr * entry_atr)
                ok, uz = self.broker.stop_potlas(p.symbol, stop)
                # A sikertelenség nem mindig baj: ha nincs mit védeni, az nem hiba.
                szint = "warn" if ok else ("info" if "[NEM-VÉDTELEN]" in str(uz) else "error")
                await self._naplo(szint, f"{p.symbol} hiányzó stop pótlása: {uz}")
                continue
            # trailing stop
            jelenlegi_stop = getattr(self.broker, "_stopok", {}).get(p.symbol)
            uj = strat.uj_trailing_stop(
                oldal, p.belepes_ar, entry_atr, p.jelenlegi_ar, jelenlegi_stop,
                trail_atr=self.params.trail_atr, breakeven=self.params.breakeven,
                sl_atr=self.params.sl_atr, crypto=p.is_crypto)
            if uj is not None:
                # a piac túloldalára eső stopot a piac közelébe vágjuk (Alpaca-kompatibilis),
                # és csak a nyereség irányába mozdítunk
                uj, mozdithato = strat.ervenyes_trailing_stop(
                    uj, p.jelenlegi_ar, oldal, jelenlegi_stop, crypto=p.is_crypto)
                if mozdithato:
                    ok, uz = self.broker.stop_csere(p.symbol, uj)
                    if ok:
                        await self._naplo("info", f"🔒 {p.symbol}: stop feljebb húzva → {uj}")

    # ---------------------------------------------------------- belépések
    async def _belepeseket_keres(self) -> bool:
        # NAPI LIMIT: ha ma elértük a veszteséglimitet vagy a profitcélt, ma
        # már nem lépünk be (a nyitott pozíciók kezelése tovább fut).
        if self.params.napi_limit_szuro and self._nap_leallt:
            return False
        # MAKRÓ PÁNIK: 0-s kockázati szorzónál egyáltalán nincs belépés.
        if self.params.makro_rezsim_szuro and self._rezsim.get("kockazat_szorzo", 1.0) <= 0:
            return False

        tartott = {p.symbol for p in self._poz_biztos()}
        szabad = self.params.max_parhuzamos_pozicio - len(tartott)
        if szabad <= 0:
            return False
        most = datetime.now(timezone.utc)
        tortent = False
        for symbol in self._aktiv_watchlist():
            if szabad <= 0:
                break
            if symbol in tartott:
                continue
            kripto = "/" in symbol

            # SESSION-SZŰRŐ: részvény csak a kereskedési ablakban (kriptó 24/7).
            if self.params.session_szuro and not kripto and not strat.session_ok(most):
                continue
            # KORRELÁCIÓ: egy korrelációs csoportból csak egy pozíció.
            if self.params.korrelacio_szuro and strat.korrelacios_konfliktus(
                    symbol, tartott, assets.KORRELACIOS_CSOPORTOK):
                continue
            # EARNINGS-BLACKOUT: esemény körül nem lépünk be (részvény).
            if self.params.earnings_blackout and not kripto and \
                    strat.blackout_aktiv(most, self._earnings_datumok(symbol)):
                continue

            d = self._elemez(symbol)
            if d is None:
                continue
            jel, p = d

            # --- B ÁG (LLM): a szabály-jelzést VÉTÓZHATJA. Külön szálon fut,
            # hogy ne blokkolja az event loopot; ha nem elérhető, b marad None
            # és a lánc az A ággal fut tovább (a v1 viselkedése).
            b_dontes, b_ok = None, ""
            if self.params.llm_szuro and jel.dontes in ("VÉTEL", "ELADÁS"):
                b = await asyncio.to_thread(self._llm_b_ag, jel)
                if b is not None:
                    b_dontes, b_ok = b.dontes, b.indok

            dontes = pl.vegleges_dontes(jel, self.broker.szamla().portfolio_ertek, p,
                                        b_dontes=b_dontes)
            store.dontes(symbol, dontes.dontes, jel.pont, jel.max_pont, jel.ar,
                         dontes.stop, dontes.tp, False,
                         f"A:{jel.dontes} B:{b_dontes or '—'} → {dontes.dontes}")
            if not pl.belepesre_kesz(dontes):
                # a jelzést akkor is közzétesszük, ha a vétó KIVÁRÁST csinált —
                # így az A/B eltérés látszik a felületen
                if jel.dontes in ("VÉTEL", "ELADÁS"):
                    await hub.kozzetesz("jelzés", self._jelzes_modell(
                        jel, dontes, False, dontes.megjegyzes, b_dontes, b_ok))
                continue

            # SPREAD-SZŰRŐ + LIMIT ÁR: csak ha van quote (élő). Mockban nincs
            # quote -> a spread_ok graceful átenged, a belépés market.
            quote = self._quote(symbol)
            if self.params.spread_szuro and quote.get("elerheto"):
                ok_sp, indok = ex.spread_ok(quote, jel.atr,
                                            max_spread_atr_pct=self.params.max_spread_atr_pct,
                                            referencia_ar=jel.elo_ar)
                if not ok_sp:
                    store.dontes(symbol, "KIVÁRÁS", jel.pont, jel.max_pont, jel.ar,
                                 None, None, False, f"spread: {indok}")
                    await self._naplo("info", f"📏 {symbol} kihagyva — {indok}")
                    continue
            limit_ar = None
            if quote.get("elerheto"):
                limit_ar, _forras = ex.belepesi_limit_ar(quote, dontes.dontes, symbol=symbol,
                                                         atr=jel.atr, referencia_ar=jel.elo_ar)

            ok = await self._vegrehajt(jel, dontes, limit_ar=limit_ar,
                                       b_dontes=b_dontes, b_ok=b_ok)
            if ok:
                tortent = True
                szabad -= 1
                tartott.add(symbol)
        return tortent

    def _elemez(self, symbol) -> tuple | None:
        """A teljes valódi döntési lánc egy papírra. None, ha nincs mit tenni."""
        try:
            df = self.market.bars(symbol, self.params_gyertya(),
                                  **({"nonce": self._ciklusok} if isinstance(self.broker, MockBroker) else {}))
        except TypeError:
            df = self.market.bars(symbol, self.params_gyertya())
        except Exception:
            return None
        if df is None or getattr(df, "empty", True) or len(df) < 210:
            return None
        df = strat.add_indicators(df)

        # MAKRÓ REZSIM: a kockázati szorzó a méretezésbe folyik (pánikban 0 -> nincs méret)
        szorzo = self._rezsim.get("kockazat_szorzo", 1.0) if self.params.makro_rezsim_szuro else 1.0
        p = pl.Parameterek(min_score=self.params.min_score, allow_short=self.params.allow_short,
                           risk_pct=self.params.kockazat_pct, sl_atr=self.params.sl_atr,
                           tp_atr=self.params.tp_atr, max_position_pct=self.params.max_position_pct,
                           kockazat_szorzo=szorzo,
                           kripto_trend_szuro=self.params.kripto_trend_szuro)
        jel = pl.szabaly_jel(df, symbol, p)
        if not jel.ervenyes:
            return None

        # jelöltszűrő — kereskedhető-e egyáltalán
        if self.params.jelolt_szuro:
            latest = jel.latest
            metr = jlt.metrikak(symbol, jel.ar, volumen=latest.get("volume"), atr=jel.atr,
                                shortable=(not jel.is_crypto))
            kuszob = (jlt.kripto_kuszobok() if jel.is_crypto else jlt.Kuszobok(
                min_bar_forgalom=self.params.min_forgalom_m * 1e6,
                max_atr_pct=self.params.max_atr_pct, min_ar=self.params.min_ar))
            ok, _ = jlt.megfelel(metr, kuszob, irany=jel.dontes)
            if not ok:
                return None

        # A végső döntést (vétóval, méretezéssel) a hívó hozza, mert az
        # függhet a B ág (LLM) döntésétől is. Itt csak a szabály-jelet + a
        # paramétereket adjuk vissza.
        return jel, p

    def _llm_b_ag(self, jel):
        """A B ág (LLM) lekérdezése egy jelre. Szinkron — szálon hívjuk.
        A friss hír offline üres; a kvant ágens az indikátorokat kapja."""
        latest = jel.latest
        indik = {k: (round(float(latest[k]), 4) if latest.get(k) == latest.get(k) else None)
                 for k in ("rsi", "macd", "signal", "sma50", "sma200", "atr")
                 if k in getattr(latest, "index", [])}
        try:
            hirek = ds.szentiment_szoveg(jel.symbol) if hasattr(ds, "szentiment_szoveg") else ""
        except Exception:
            hirek = ""
        return llm.b_ag_dontes(jel.symbol, hirek, indik, jel.dontes,
                               self.broker.szamla().portfolio_ertek)

    async def _vegrehajt(self, jel, dontes, limit_ar=None, b_dontes=None, b_ok="") -> bool:
        m = Megbizas(symbol=jel.symbol, oldal="buy" if dontes.dontes == "VÉTEL" else "sell",
                     qty=dontes.qty, tipus="limit" if limit_ar else "market",
                     limit_ar=limit_ar, stop_ar=dontes.stop, cel_ar=dontes.tp,
                     is_crypto=jel.is_crypto)
        ok, uz = self.broker.belepes(m)
        if ok:
            self._belepes_ido[jel.symbol] = datetime.now(timezone.utc)
        store.dontes(jel.symbol, dontes.dontes, jel.pont, jel.max_pont, jel.ar,
                     dontes.stop, dontes.tp, ok, uz)
        await hub.kozzetesz("jelzés", self._jelzes_modell(jel, dontes, ok, uz, b_dontes, b_ok))
        if ok:
            notif.belepes(jel.symbol, dontes.dontes, dontes.qty, jel.ar,
                          dontes.stop, dontes.tp)
        await self._naplo("info" if ok else "warn",
                          f"{'✅' if ok else '⚠️'} {dontes.dontes} {jel.symbol} "
                          f"{dontes.qty:g} db — {uz}")
        return ok

    async def _demo_belepes(self) -> None:
        """Mock-only: a valódi pipeline döntése egy forgó papíron, hogy a
        végrehajtási lánc látható legyen akkor is, ha épp nincs organikus jel."""
        tartott = {p.symbol for p in self._poz_biztos()}
        if len(tartott) >= self.params.max_parhuzamos_pozicio:
            return
        jeloltek = [s for s in self._aktiv_watchlist() if s not in tartott]
        if not jeloltek:
            return
        symbol = jeloltek[self._demo_index % len(jeloltek)]
        self._demo_index += 1
        try:
            ar = self.market.utolso_ar(symbol, nonce=self._ciklusok)
        except Exception:
            ar = self.market.utolso_ar(symbol)
        kripto = "/" in symbol
        atr = ar * 0.01
        jel = pl.Jel(symbol=symbol, ervenyes=True, dontes="VÉTEL", pont=5, max_pont=6,
                     ar=ar, elo_ar=ar, atr=atr, is_crypto=kripto)
        p = pl.Parameterek(min_score=1, risk_pct=self.params.kockazat_pct,
                           sl_atr=self.params.sl_atr, tp_atr=self.params.tp_atr,
                           max_position_pct=self.params.max_position_pct)
        dontes = pl.vegleges_dontes(jel, self.broker.szamla().portfolio_ertek, p)
        if pl.belepesre_kesz(dontes):
            m = Megbizas(symbol=symbol, oldal="buy", qty=dontes.qty, tipus="market",
                         stop_ar=dontes.stop, cel_ar=dontes.tp, is_crypto=kripto)
            ok, uz = self.broker.belepes(m)
            if ok:
                self._belepes_ido[symbol] = datetime.now(timezone.utc)
                notif.belepes(symbol, "VÉTEL", dontes.qty, ar, dontes.stop, dontes.tp)
            store.dontes(symbol, "VÉTEL", 5, 6, ar, dontes.stop, dontes.tp, ok, "[demó] " + uz)
            await hub.kozzetesz("jelzés", self._jelzes_modell(jel, dontes, ok, "[demó] " + uz))
            await self._naplo("info", f"[demó] ✅ VÉTEL {symbol} {dontes.qty:g} db — {uz}")

    def params_gyertya(self) -> int:
        return 60

    # -------------------------------------------------------- az őrök segédei
    def _napi_nullazas(self) -> None:
        """Új kereskedési nap: a napi realizált P/L és a leállás nullázása."""
        ma = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if ma != self._nap:
            self._nap = ma
            self._napi_realizalt = 0.0
            self._nap_leallt = False
            self._napi_csucs = 0.0
            self._profit_vedelem_kilepett = False

    def _napi_ellenoriz(self) -> None:
        """A napi veszteséglimit / profitcél elérésekor leállítja a mai belépést.
        Kétféle limit: az ARÁNYOS (× trade-kockázat) és az ABSZOLÚT ($). Amelyik
        előbb teljesül, az állít le."""
        if self.params.napi_limit_szuro:
            portfolio = self.broker.szamla().portfolio_ertek or 100_000.0
            lim = strat.napi_limitek(portfolio, self.params.kockazat_pct,
                                     self.params.veszteseg_szorzo, self.params.cel_szorzo)
            if self._napi_realizalt <= -lim["napi_max_veszteseg"] or \
                    self._napi_realizalt >= lim["napi_cel"]:
                self._nap_leallt = True
        # abszolút $ stop (0 = kikapcsolva)
        if self.params.napi_max_veszteseg_usd > 0 and \
                self._napi_realizalt <= -self.params.napi_max_veszteseg_usd:
            self._nap_leallt = True
        if self.params.napi_cel_usd > 0 and self._napi_realizalt >= self.params.napi_cel_usd:
            self._nap_leallt = True

    async def _profit_vedelem(self) -> None:
        """Napi profit-védő: a nap eredménye követi a csúcsot; ha a csúcs egy
        hányada alá esik, ZÁRJUK az összes pozíciót és leállítjuk a napot."""
        if not self.params.profit_vedelem or self._profit_vedelem_kilepett:
            return
        try:
            napi_pl = self.broker.szamla().napi_pl
        except Exception:
            return
        self._napi_csucs = max(self._napi_csucs, napi_pl)
        ki, kuszob = strat.profit_vedelem_stop(
            napi_pl, self._napi_csucs, self.params.profit_aktivalas_usd,
            self.params.profit_megtart_pct)
        if not ki:
            return
        folytat = getattr(self.params, "profit_folytatas", False)
        allapot_uz = "pozíciók zárása (a nap folytatódik)" if folytat else "kiszállás + leállás"
        await self._naplo("warn", f"🛡️ Profit-védő: csúcs +${self._napi_csucs:.0f}, "
                                  f"küszöb ${kuszob:.0f}, most +${napi_pl:.0f} — {allapot_uz}")
        for p in list(self._poz_biztos()):
            ok, uz = self.broker.zar(p.symbol, ok="profit-védő kiszállás")
            if ok:
                self._belepes_ido.pop(p.symbol, None)
                if isinstance(self.broker, MockBroker) and self.broker._zarasok:
                    z = self.broker._zarasok[-1]
                    store.ugylet(z.symbol, z.qty, z.belepes_ar, z.kilepes_ar, z.pl, z.ok)
                    self._napi_realizalt += z.pl
                    await hub.kozzetesz("ügylet", self._ugylet_modell(z))
        if folytat:
            # FOLYTATÁS: csúcs újraélesítés a mostani szintre, a nap MEGY tovább (churn ellen)
            self._napi_csucs = napi_pl
            notif.napi_limit(f"Profit-védő zárás (+${napi_pl:.0f}) — a kereskedés folytatódik.")
        else:
            self._profit_vedelem_kilepett = True
            self._nap_leallt = True                # ma nincs több belépés
            notif.napi_limit(f"Profit-védő kiszállás — napi csúcs +${self._napi_csucs:.0f} alá esett.")

    def _aktiv_watchlist(self) -> list[str]:
        """A figyelt lista az eszközosztály-választás szerint szűrve.
        auto_kripto: ha a részvénypiac zárva (NY session-en kívül), csak kriptó."""
        oszt = self.params.eszkozosztaly
        if self.params.auto_kripto and not strat.session_ok(datetime.now(timezone.utc)):
            oszt = "kripto"
        if oszt == "kripto":
            return [s for s in self.watchlist if "/" in s]
        if oszt == "reszveny":
            return [s for s in self.watchlist if "/" not in s]
        return list(self.watchlist)

    async def _napvegi_zaras(self) -> None:
        """A piaczárás előtt eod_perc_zaras_elott perccel minden RÉSZVÉNY
        pozíciót zárunk (a kriptó 24/7, azt nem). A zárási idő a session vége
        (NY 15:30); a mock ezt használja, élesben a bróker-naptár pontosítja."""
        if not self.params.eod_zaras:
            return
        most = datetime.now(timezone.utc)
        # hány perc a session (NY 15:30) végéig?
        ny = most.astimezone(strat.NY_TZ) if hasattr(strat, "NY_TZ") else most
        zaras = ny.replace(hour=15, minute=30, second=0, microsecond=0)
        hatra = (zaras - ny).total_seconds() / 60.0
        if not (0 < hatra <= self.params.eod_perc_zaras_elott):
            return
        held = 0
        for p in self._poz_biztos():
            if p.is_crypto:
                continue
            # OVERNIGHT (swing): az erős nyerőt (max_db-ig) bent hagyjuk — opcionális, gap-kockázat!
            if getattr(self.params, "overnight_tartas", False) and held < getattr(self.params, "overnight_max_db", 1):
                entry_atr = abs(p.belepes_ar - getattr(self.broker, "_stopok", {}).get(p.symbol, p.belepes_ar)) \
                    / max(self.params.sl_atr, 0.1) or (p.belepes_ar * 0.01)
                R1 = self.params.sl_atr * entry_atr * abs(p.qty)
                nyereseg = (p.jelenlegi_ar - p.belepes_ar) * p.qty
                nyereseg_r = (nyereseg / R1) if R1 > 0 else 0.0
                tartott = 0
                bi = self._belepes_ido.get(p.symbol)
                if bi is not None:
                    try:
                        tartott = (datetime.now(timezone.utc).date() - bi.date()).days
                    except Exception:
                        tartott = 0
                earn = False
                try:
                    earn = strat.blackout_aktiv(datetime.now(timezone.utc),
                                                self._earnings_datumok(p.symbol),
                                                getattr(self.params, "overnight_earnings_ora", 48))[0]
                except Exception:
                    earn = False
                tart, indok = strat.tarthato_overnight(
                    nyereseg_r, earn, tartott,
                    min_nyereseg_r=getattr(self.params, "overnight_min_r", 1.0),
                    max_napok=getattr(self.params, "overnight_max_napok", 3))
                if tart:
                    held += 1
                    await self._naplo("info", f"🌙 {p.symbol} overnight TARTVA — {indok}")
                    continue
            ok, uz = self.broker.zar(p.symbol, ok="napvégi zárás")
            if ok:
                self._belepes_ido.pop(p.symbol, None)
                if isinstance(self.broker, MockBroker) and self.broker._zarasok:
                    z = self.broker._zarasok[-1]
                    store.ugylet(z.symbol, z.qty, z.belepes_ar, z.kilepes_ar, z.pl, z.ok)
                    self._napi_realizalt += z.pl
                    await hub.kozzetesz("ügylet", self._ugylet_modell(z))
                await self._naplo("warn", f"🌙 {p.symbol} zárva — napvégi zárás")

    def _rezsim_frissit(self) -> None:
        """Makró-rezsim ritkán (≥15 percenként), gyorsítótárazva. Offline semleges."""
        if not self.params.makro_rezsim_szuro:
            self._rezsim = {"rezsim": "KIKAPCSOLVA", "kockazat_szorzo": 1.0}
            return
        if time.monotonic() - self._rezsim_frissitve < 900 and self._rezsim_frissitve:
            return
        try:
            self._rezsim = ds.macro_rezsim()
        except Exception:
            self._rezsim = {"rezsim": "ISMERETLEN", "kockazat_szorzo": 1.0}
        self._rezsim_frissitve = time.monotonic()

    def _earnings_datumok(self, symbol: str) -> list:
        """Earnings-dátumok, symbolonként gyorsítótárazva (offline üres lista)."""
        if symbol not in self._earnings:
            try:
                self._earnings[symbol] = ds.earnings_datumok(symbol)
            except Exception:
                self._earnings[symbol] = []
        return self._earnings[symbol]

    def _quote(self, symbol: str) -> dict:
        """Bid/ask a spread-szűrőhöz és a limit árhoz. Mockban nincs -> üres
        dict (a spread_ok ilyenkor graceful átenged, a belépés market)."""
        if self._mod == "mock":
            return {"elerheto": False}
        try:
            return ex.get_quote(symbol, self.settings.alpaca_api_key,
                                self.settings.alpaca_secret_key)
        except Exception:
            return {"elerheto": False}

    # ------------------------------------------------------------- modellek
    def _poz_biztos(self):
        try:
            return self.broker.poziciok()
        except Exception:
            return []

    def _poz_modell(self) -> list[S.Pozicio]:
        ki = []
        stopok = getattr(self.broker, "_stopok", {})
        celok = getattr(self.broker, "_celok", {})
        for p in self._poz_biztos():
            oldal = "long" if p.qty > 0 else "short"
            lebego = (p.jelenlegi_ar - p.belepes_ar) * p.qty
            alap = abs(p.belepes_ar * p.qty) or 1.0
            stop = stopok.get(p.symbol)
            # Az R-többszörös a KEZDETI kockázathoz mér (belépéskori stop), nem a
            # trailinggel elmozdított jelenlegihez — különben a nyerő pozíció
            # negatív R-t mutatna, amint a stop a belépés fölé húzódik.
            kezdo_stop = getattr(self.broker, "_kezdo_stop", {}).get(p.symbol, stop)
            r = None
            if kezdo_stop is not None and abs(p.belepes_ar - kezdo_stop) > 1e-9:
                r = round((p.jelenlegi_ar - p.belepes_ar) / (p.belepes_ar - kezdo_stop), 2) \
                    if oldal == "long" else round((p.belepes_ar - p.jelenlegi_ar) / (kezdo_stop - p.belepes_ar), 2)
            ki.append(S.Pozicio(
                symbol=p.symbol, oldal=oldal, qty=abs(p.qty),
                belepes_ar=round(p.belepes_ar, 4), jelenlegi_ar=round(p.jelenlegi_ar, 4),
                lebego_pl=round(lebego, 2), lebego_pl_pct=round(lebego / alap * 100, 2),
                stop=stop, cel=celok.get(p.symbol), r_tobbszoros=r,
                stop_a_brokernel=self.broker.van_stop(p.symbol), is_crypto=p.is_crypto))
        return ki

    def _jeloltek_modell(self) -> list[S.Jelolt]:
        ki = []
        for symbol in self.watchlist:
            try:
                df = self.market.bars(symbol, 60, **({"nonce": self._ciklusok}
                                                     if isinstance(self.broker, MockBroker) else {}))
            except TypeError:
                df = self.market.bars(symbol, 60)
            except Exception:
                continue
            if df is None or getattr(df, "empty", True) or len(df) < 210:
                continue
            df = strat.add_indicators(df)
            latest = df.iloc[-1]
            ar = float(latest["close"])
            atr = float(latest["atr"]) if latest["atr"] == latest["atr"] else None
            kr = "/" in symbol
            metr = jlt.metrikak(symbol, ar, volumen=float(latest["volume"]), atr=atr, shortable=not kr)
            kuszob = (jlt.kripto_kuszobok() if kr else jlt.Kuszobok(
                min_bar_forgalom=self.params.min_forgalom_m * 1e6,
                max_atr_pct=self.params.max_atr_pct, min_ar=self.params.min_ar))
            ok, indok = jlt.megfelel(metr, kuszob)
            ki.append(S.Jelolt(
                symbol=symbol, ar=round(ar, 4),
                bar_forgalom_m=round(metr.bar_forgalom / 1e6, 1) if metr.bar_forgalom else None,
                atr_pct=round(metr.atr_pct, 2) if metr.atr_pct is not None else None,
                atengedve=ok, indok=indok))
        return ki

    def _jelzes_modell(self, jel, dontes, vegrehajtva, megj, b_dontes=None, b_ok="") -> S.Jelzes:
        return S.Jelzes(
            idopont=datetime.now(timezone.utc), symbol=jel.symbol, irany=dontes.dontes,
            pont=jel.pont, max_pont=jel.max_pont, ar=round(jel.ar, 4),
            stop=dontes.stop, cel=dontes.tp, is_crypto=jel.is_crypto,
            vegrehajtva=vegrehajtva, megjegyzes=megj,
            a_dontes=jel.dontes, b_dontes=b_dontes, b_ok=b_ok)

    def _ugylet_modell(self, z) -> S.Ugylet:
        return S.Ugylet(ido=z.ido.isoformat(), symbol=z.symbol, qty=z.qty,
                        belepes_ar=round(z.belepes_ar, 4), kilepes_ar=round(z.kilepes_ar, 4),
                        pl=z.pl, ok=z.ok)
