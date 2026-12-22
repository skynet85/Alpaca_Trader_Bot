# simulator.py
# SZIMULÁTOR FELÜLET — a bot visszajátszása múltbeli adaton, úgy, mintha most futna.
#
#   streamlit run kutatas/simulator.py --server.port 8503
#
# Ugyanaz a stratégia (strategy.py), ugyanaz a döntési lánc, ugyanaz a
# kockázatkezelés, mint élesben — csak virtuális órával, historikus adattal és
# szimulált brókerrel. Így kockázat nélkül nézheted végig, MIT csinálna a bot.

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
import time

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from alpaca.data.historical.news import NewsClient
from alpaca.data.requests import NewsRequest

from config import ALPACA_API_KEY, ALPACA_SECRET_KEY
from assets import TRADABLE_ASSETS
from strategy import (score_entry, atr_bracket, session_ok, napi_limitek,
                      veto_dontes, pozicio_meret, ido_alapu_kilepes_sim,
                      MAX_SCORE, NY_TZ)
import simulation as sim

st.set_page_config(page_title="Kereskedő Bot — Szimulátor", layout="wide")
st.title("🎬 Kereskedő Bot — Szimulátor")
st.caption("Múltbeli adat visszajátszása úgy, mintha élesben futna. "
           "Nincs valós megbízás, nincs kockázat.")


# ======================================================================
#  OLDALSÁV — a legfontosabb paraméterek
# ======================================================================
S = st.sidebar
S.header("🎛️ Szimuláció")

symbols = S.multiselect("Termékek", list(TRADABLE_ASSETS.keys()), default=["QQQ", "SPY", "IWM"])
timeframe_nev = S.selectbox("Idősík", ["hour", "15min", "day"], index=0)
_perc = {"hour": 60, "15min": 15, "day": 1440}[timeframe_nev]

ma = pd.Timestamp.now(tz="UTC").normalize()
c1, c2 = S.columns(2)
kezdet = c1.date_input("Kezdet", (ma - pd.Timedelta(days=20)).date())
veg = c2.date_input("Vég", ma.date())

S.divider()
S.subheader("⚙️ Stratégia")
min_score = S.slider(f"Belépési küszöb (max {MAX_SCORE})", 1, MAX_SCORE, 4)
allow_short = S.checkbox("Short engedélyezése", True)
session_szuro = S.checkbox("Kereskedési idő-szűrő (NY 10:00–14:00)", True)

S.subheader("🛡️ Kockázat")
kezdo_toke = S.number_input("Kezdő tőke ($)", 1000, 10_000_000, 100_000, step=10_000)
risk_pct = S.number_input("Kockázat / pozíció (%)", 0.1, 10.0, 1.0, 0.1)
max_position_pct = S.slider("Max. pozícióméret (% a tőkéből)", 1, 100, 25)
max_pozicio = S.number_input("Max. egyidejű pozíció", 1, 10, 3)
sl_atr = S.number_input("Stop-loss ATR szorzó", 0.5, 10.0, 2.0, 0.5)
tp_atr = S.number_input("Take-profit ATR szorzó", 0.5, 20.0, 4.0, 0.5)
trail_atr = S.number_input("Trailing ATR szorzó (0 = ki)", 0.0, 10.0, 3.0, 0.5)
breakeven = S.checkbox("Breakeven +1R-nél", True)
slippage_bps = S.number_input("Slippage (bázispont)", 0.0, 100.0, 5.0, 1.0)

S.subheader("📅 Napi limitek")
auto_limit = S.checkbox("Automatikus (kockázatból)", True)
if auto_limit:
    veszt_szorzo = S.slider("Veszteséglimit (× trade-kockázat)", 1.0, 6.0, 3.0, 0.5)
    cel_szorzo = S.slider("Profitcél (× trade-kockázat)", 1.0, 10.0, 4.0, 0.5)
else:
    napi_max_veszteseg_fix = S.number_input("Napi max veszteség ($)", 0, 100_000, 3000)
    napi_cel_fix = S.number_input("Napi profitcél ($)", 0, 100_000, 4000)
napvegi_zaras = S.checkbox("Napvégi zárás", True)

zaras_elott_perc = S.number_input("Napvégi zárás a piaczárás előtt (perc)", 1, 120, 15)
ido_kilepes_perc = S.number_input("Időalapú kilépés (perc, 0 = ki)", 0, 10_000, 0)
kockazat_szorzo = S.slider("Makró kockázati szorzó", 0.0, 1.0, 1.0, 0.5,
                           help="Élesben a FRED/VIX rezsim adja (nyugodt 1.0, stresszes 0.5, "
                                "pánik 0.0). A szimulációban kézzel állítod, mert a historikus "
                                "VIX point-in-time lekérése külön adatforrást igényelne.")

S.divider()
S.subheader("🤖 LLM")
veto_bypass_kuszob = S.slider("Vétó-mentesség ettől a pontszámtól", 1, MAX_SCORE + 1, 5,
                              help=f"{MAX_SCORE + 1} = a vétó mindig érvényes.")
veto_ellentmondas_blokkol = S.checkbox("Ellentétes irányú LLM-döntés blokkoljon", True)
llm_hasznalat = S.selectbox(
    "LLM-ügynökök", ["Kikapcsolva (csak szabály)", "Csak jelzésnél", "Minden lépésnél"], index=1,
    help="Az LLM POINT-IN-TIME híreket kap — pontosan azt, ami akkor létezett. "
         "Lassú: lépésenként 3 hívás.")
hirek_kellenek = S.checkbox("Point-in-time hírek betöltése", value=True,
                            help="Az LLM élethű bemenetéhez. Kikapcsolva gyorsabb.")

S.divider()
S.subheader("▶️ Lejátszás")
sebesseg = S.slider("Lépés / futtatás", 1, 200, 20,
                    help="Hány gyertyát dolgozzon fel egy körben.")
auto_play = S.checkbox("Automatikus lejátszás", False)


# ======================================================================
#  ÁLLAPOT
# ======================================================================
def alaphelyzet():
    for k in ["sim_adat", "sim_idok", "sim_index", "sim_broker", "sim_esemenyek",
              "sim_utolso", "sim_kesz"]:
        st.session_state.pop(k, None)


k1, k2, k3, k4 = st.columns([1, 1, 1, 3])
betolt = k1.button("📥 Betöltés", type="primary")
lepes = k2.button("▶️ Futtatás")
reset = k3.button("🔄 Alaphelyzet")

if reset:
    alaphelyzet()
    st.rerun()

if betolt:
    if not symbols:
        st.error("Válassz legalább egy terméket!")
    else:
        from backtest import fetch_data
        allapot = st.empty()
        sav = st.progress(0.0)

        def _halado(i, ossz, sym):
            allapot.info(f"📥 Letöltés: **{sym}** ({i}/{ossz}) — "
                         f"{timeframe_nev} gyertyák bemelegítéssel együtt")
            sav.progress((i - 1) / max(ossz, 1))

        adat = sim.adatok_betoltese(symbols, kezdet, veg, timeframe_nev, fetch_data,
                                    halado=_halado)
        sav.progress(1.0)
        allapot.empty()
        sav.empty()
        if True:
            if not adat:
                st.error("Nem sikerült adatot betölteni. Próbálj másik időszakot/terméket.")
            else:
                idok = sim.idopontok(adat, pd.Timestamp(kezdet, tz="UTC"),
                                     pd.Timestamp(veg, tz="UTC") + pd.Timedelta(days=1))
                st.session_state["sim_adat"] = adat
                st.session_state["sim_idok"] = idok
                st.session_state["sim_index"] = 0
                st.session_state["sim_broker"] = sim.SimBroker(
                    kezdo_toke=float(kezdo_toke), slippage_bps=float(slippage_bps))
                st.session_state["sim_esemenyek"] = []
                st.session_state["sim_kesz"] = False
                st.success(f"Betöltve: {len(adat)} termék, {len(idok)} lépés "
                           f"({idok[0]:%Y-%m-%d %H:%M} – {idok[-1]:%Y-%m-%d %H:%M} UTC)")

                # ADAT-ELÉGSÉGESSÉG: az SMA200 + ATR-percentilis miatt ~300 gyertya
                # bemelegítés kell. Ha nincs elég, a szimuláció "futna, de sosem
                # jelezne" — ezért ezt kimondjuk, nem hagyjuk némán elveszni.
                gond = []
                for s, df in adat.items():
                    ablakban = df[(df["timestamp"] >= pd.Timestamp(kezdet, tz="UTC"))]
                    ervenyes = ablakban.dropna(subset=["sma200", "atr_pct", "atr"])
                    arany = len(ervenyes) / max(len(ablakban), 1)
                    if arany < 0.5:
                        gond.append(f"{s}: {len(ervenyes)}/{len(ablakban)} használható gyertya")
                if gond:
                    st.warning(
                        "⚠️ **Kevés a bemelegítő adat** — a szimulált időszak nagy részében "
                        "az SMA200 / ATR-percentilis még nem érvényes, ezért ott nem lesz jelzés.\n\n"
                        + "\n".join(f"- {g}" for g in gond)
                        + "\n\nMegoldás: válassz **későbbi kezdődátumot**, rövidebb idősíkot "
                          "(15 perc), vagy olyan terméket, aminek hosszabb az előzménye.")
                else:
                    st.caption("✔ Elegendő bemelegítő adat — az indikátorok a teljes "
                               "szimulált időszakban érvényesek.")

adat = st.session_state.get("sim_adat")
idok = st.session_state.get("sim_idok")
broker = st.session_state.get("sim_broker")

if not adat or not idok or broker is None:
    st.info("👆 Állítsd be a paramétereket az oldalsávon, majd nyomd meg a **Betöltés** gombot.")
    st.stop()


# ======================================================================
#  EGY LÉPÉS VÉGREHAJTÁSA
# ======================================================================
def llm_valaszok(symbol, ts, price, rsi, macd, signal, sma20, sma50, portfolio, keszpenz):
    """A három ügynök meghívása point-in-time hírekkel. Hiba esetén semleges válasz."""
    from connection import ask_agent
    hirek = "Nincsenek friss hírek."
    if hirek_kellenek:
        hirek = sim.hirek_pont_ideju(symbol, ts, NEWS_CLIENT, NewsRequest)
    try:
        funda = ask_agent("Fundamentalis_Elemzo",
                          f"Elemezd ezeket a friss híreket a(z) {symbol} piacán:\n{hirek}")
        kvant = ask_agent("Kvantitativ_Elemzo",
                          f"A {symbol} ára ${price:.2f}. RSI: {rsi:.1f}, MACD: {macd:.2f}, "
                          f"Signal: {signal:.2f}, SMA20: {sma20:.2f}, SMA50: {sma50:.2f}. "
                          "Értelmezd a nyers adatokat!")
        kock = ask_agent("Kockazat_Kezelo",
                         f"Portfólió: ${portfolio:,.2f}, Szabad tőke: ${keszpenz:,.2f}. "
                         f"Ár: ${price:.2f}. Fundamentális: {funda} | Kvantitatív: {kvant} "
                         "Hozz végleges döntést! (Formátum: DÖNTÉS: | MENNYISÉG:)")
        return hirek, funda, kvant, kock
    except Exception as e:
        return hirek, f"(LLM hiba: {e})", "", ""


NEWS_CLIENT = NewsClient(api_key=ALPACA_API_KEY, secret_key=ALPACA_SECRET_KEY)


def egy_lepes(ts):
    """Egy virtuális időpont feldolgozása — pontosan az élő logika sorrendjében."""
    esemenyek = []
    broker.napvaltas_ellenorzes(ts, NY_TZ)

    # 1. Nyitott pozíciók karbantartása az új gyertyával (stop/cél/trailing)
    for symbol, df in adat.items():
        sor = df[df["timestamp"] == ts]
        if sor.empty:
            continue
        ok = broker.gyertya_feldolgozas(symbol, sor.iloc[0], ts, trail_atr=trail_atr,
                                        breakeven=breakeven, sl_atr=sl_atr)
        if ok:
            esemenyek.append({"ido": ts, "symbol": symbol, "tipus": ok,
                              "uzenet": f"{symbol} kilépés: {ok}"})

    # 2. Napi limitek
    equity = broker.equity()
    if auto_limit:
        lim = napi_limitek(equity, risk_pct, veszt_szorzo, cel_szorzo)
        n_cel, n_veszt = lim["napi_cel"], lim["napi_max_veszteseg"]
    else:
        n_cel, n_veszt = napi_cel_fix, napi_max_veszteseg_fix
    napi_pnl = broker.napi_pnl()
    napi_stop = (n_cel > 0 and napi_pnl >= n_cel) or (n_veszt > 0 and napi_pnl <= -n_veszt)

    # 3a. Időalapú kilépés (mint élesben)
    if ido_kilepes_perc:
        for symbol, p in list(broker.poziciok.items()):
            esedekes, eltelt = ido_alapu_kilepes_sim(p.belepes_ido, ts, ido_kilepes_perc)
            if esedekes:
                broker.close_position(symbol, ok=f"időalapú ({eltelt:.0f}p)", ido=ts)
                esemenyek.append({"ido": ts, "symbol": symbol, "tipus": "IDŐ",
                                  "uzenet": f"{symbol} időalapú kilépés ({eltelt:.0f} perc)"})

    # 3b. Napvégi zárás — a piaczárás (NY 16:00) előtt a beállított perccel
    ny = pd.Timestamp(ts).tz_convert(NY_TZ)
    _eod = (pd.Timestamp("16:00") - pd.Timedelta(minutes=zaras_elott_perc)).time()
    if napvegi_zaras and ny.time() >= _eod:
        for symbol in list(broker.poziciok.keys()):
            broker.close_position(symbol, ok="napvégi zárás", ido=ts)
            esemenyek.append({"ido": ts, "symbol": symbol, "tipus": "NAPVÉGI",
                              "uzenet": f"{symbol} napvégi zárás"})
        broker.equity_rogzites(ts)
        return esemenyek

    # 4. Belépési jelöltek gyűjtése
    session_ok_e = (not session_szuro) or session_ok(ts)
    jeloltek = []
    if session_ok_e and not napi_stop:
        for symbol, df in adat.items():
            if symbol in broker.poziciok:
                continue
            resz = sim.gyertyak_eddig(df, ts, csak_lezart=True, gyertya_perc=_perc)
            if resz is None or len(resz) < 2:
                continue
            latest, prev = resz.iloc[-1], resz.iloc[-2]
            if pd.isna(latest["atr"]) or pd.isna(latest["sma200"]):
                continue

            dontes, pont, maxp, reszletek = score_entry(
                prev, latest, allow_short=allow_short, min_score=min_score)
            if dontes == "KIVÁRÁS":
                continue

            ar = float(latest["close"])
            atr = float(latest["atr"])

            # LLM (B ág) — point-in-time hírekkel, mint élesben
            llm_d, llm_szoveg = None, ""
            if llm_hasznalat != "Kikapcsolva (csak szabály)":
                hirek, funda, kvant, kock = llm_valaszok(
                    symbol, ts, ar, float(latest["rsi"]), float(latest["macd"]),
                    float(latest["signal"]), float(latest["sma20"]), float(latest["sma50"]),
                    equity, broker.keszpenz)
                t = (kock or "").upper()
                llm_d = "VÉTEL" if "DÖNTÉS: VÉTEL" in t else ("ELADÁS" if "DÖNTÉS: ELADÁS" in t else "KIVÁRÁS")
                llm_szoveg = kock

            # KÖZÖS vétó-logika — pontosan az, ami élesben fut
            vegleges, veto_megj = veto_dontes(
                dontes, pont, maxp, llm_d,
                veto_bypass_kuszob=veto_bypass_kuszob,
                veto_ellentmondas_blokkol=veto_ellentmondas_blokkol)
            if vegleges == "KIVÁRÁS":
                esemenyek.append({"ido": ts, "symbol": symbol, "tipus": "VÉTÓ",
                                  "uzenet": f"{symbol} {veto_megj}"})
                continue

            stop, tp = atr_bracket(ar, atr, vegleges, sl_atr=sl_atr, tp_atr=tp_atr)
            # KÖZÖS méretezés — kockázat és kitettség-limit közül a kisebbik
            qty, _kock, _max, _vagta = pozicio_meret(
                equity, ar, atr, risk_pct, sl_atr, max_position_pct,
                kockazat_szorzo=kockazat_szorzo)
            if qty < 1:
                continue

            jeloltek.append({"symbol": symbol, "dontes": vegleges, "pont": pont, "maxp": maxp,
                             "ar": ar, "atr": atr, "stop": stop, "tp": tp, "qty": qty,
                             "reszletek": reszletek, "llm": llm_d, "llm_szoveg": llm_szoveg,
                             "veto_megj": veto_megj})

    # 5. Rangsoros kiosztás (pontszám szerint, mint élesben)
    jeloltek.sort(key=lambda j: (j["pont"], j["qty"] * j["ar"]), reverse=True)
    szabad = max(0, max_pozicio - len(broker.poziciok))
    for rang, j in enumerate(jeloltek, 1):
        if szabad <= 0:
            esemenyek.append({"ido": ts, "symbol": j["symbol"], "tipus": "KIMARADT",
                              "uzenet": f"{j['symbol']} kimaradt (pozíció-limit), {rang}. rangsor"})
            continue
        if broker.submit_bracket_order(j["symbol"], j["dontes"], j["qty"], j["stop"],
                                       j["tp"], j["ar"], atr=j["atr"], ido=ts):
            szabad -= 1
            esemenyek.append({"ido": ts, "symbol": j["symbol"], "tipus": "BELÉPÉS",
                              "uzenet": f"{j['symbol']} {j['dontes']} {j['qty']} db @ "
                                        f"${j['ar']:.2f} · {j['pont']}/{j['maxp']} pont"})

    broker.equity_rogzites(ts)
    return esemenyek


# ======================================================================
#  FUTTATÁS
# ======================================================================
if (lepes or auto_play) and not st.session_state.get("sim_kesz"):
    i = st.session_state["sim_index"]
    veg_i = min(i + sebesseg, len(idok))
    halado = st.progress(i / max(len(idok), 1))
    for j in range(i, veg_i):
        st.session_state["sim_esemenyek"].extend(egy_lepes(idok[j]))
        halado.progress((j + 1) / max(len(idok), 1))
    st.session_state["sim_index"] = veg_i
    halado.empty()
    if veg_i >= len(idok):
        st.session_state["sim_kesz"] = True
        for symbol in list(broker.poziciok.keys()):
            broker.close_position(symbol, ok="szimuláció vége", ido=idok[-1])


# ======================================================================
#  KIJELZÉS
# ======================================================================
i = st.session_state["sim_index"]
sim_most = idok[min(i, len(idok) - 1)]
ny = pd.Timestamp(sim_most).tz_convert(NY_TZ)

st.markdown("### 🕐 Virtuális idő")
t1, t2, t3, t4 = st.columns(4)
t1.metric("Szimulált idő (NY)", f"{ny:%H:%M}", f"{ny:%Y-%m-%d, %a}", delta_color="off")
t2.metric("Haladás", f"{i}/{len(idok)}", f"{i / max(len(idok), 1) * 100:.0f}%", delta_color="off")
eq = broker.equity()
t3.metric("Equity", f"${eq:,.0f}", f"{(eq / kezdo_toke - 1) * 100:+.2f}%")
t4.metric("Nyitott pozíció", len(broker.poziciok),
          f"napi P/L ${broker.napi_pnl():+,.0f}", delta_color="off")

if st.session_state.get("sim_kesz"):
    st.success("🏁 A szimuláció végigfutott.")

# --- Equity görbe ---
if broker.equity_naplo:
    eqdf = pd.DataFrame(broker.equity_naplo)
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=eqdf["idopont"], y=eqdf["equity"], mode="lines",
                             name="Equity", line=dict(color="#00C0F2")))
    fig.add_hline(y=kezdo_toke, line_dash="dot", line_color="#888")
    fig.update_layout(template="plotly_dark", height=280, margin=dict(t=10, b=10),
                      yaxis_title="Equity ($)")
    st.plotly_chart(fig, use_container_width=True)

# --- Nyitott pozíciók ---
st.markdown(f"### 📌 Nyitott pozíciók ({len(broker.poziciok)})")
if broker.poziciok:
    sorok = [{"Termék": p.symbol, "Irány": p.oldal, "Db": abs(p.qty),
              "Belépés": round(p.avg_entry_price, 2), "Most": round(p.current_price, 2),
              "Stop": p.stop, "Cél": p.tp, "P/L": round(p.unrealized_pl, 2)}
             for p in broker.poziciok.values()]
    st.dataframe(pd.DataFrame(sorok), use_container_width=True, hide_index=True)
else:
    st.caption("Nincs nyitott pozíció.")

# --- Eredmény ---
trades = pd.DataFrame(broker.trade_naplo)
zarasok = trades[trades["esemeny"] == "ZÁRÁS"] if not trades.empty else pd.DataFrame()
st.markdown("### 📊 Eredmény")
r1, r2, r3, r4 = st.columns(4)
r1.metric("Lezárt trade", len(zarasok))
if len(zarasok):
    nyero = zarasok[zarasok["pnl"] > 0]
    veszteseg = -zarasok[zarasok["pnl"] <= 0]["pnl"].sum()
    pf = (nyero["pnl"].sum() / veszteseg) if veszteseg > 0 else float("inf")
    r2.metric("Találati arány", f"{len(nyero) / len(zarasok) * 100:.1f}%")
    r3.metric("Profit factor", "∞" if pf == float("inf") else f"{pf:.2f}")
    r4.metric("Összes P/L", f"${zarasok['pnl'].sum():+,.2f}")
    if broker.equity_naplo:
        e = pd.DataFrame(broker.equity_naplo)["equity"]
        st.caption(f"Max. visszaesés: **{((e / e.cummax() - 1).min() * 100):.2f}%**")

# --- Események és trade-ek ---
f1, f2 = st.tabs(["📋 Események", "💼 Trade-napló"])
with f1:
    ev = st.session_state.get("sim_esemenyek", [])
    if ev:
        evdf = pd.DataFrame(ev[::-1])
        st.dataframe(evdf.head(200), use_container_width=True, hide_index=True, height=320)
    else:
        st.caption("Még nincs esemény.")
with f2:
    if not trades.empty:
        st.dataframe(trades[::-1], use_container_width=True, hide_index=True, height=320)
    else:
        st.caption("Még nincs trade.")

# Automatikus lejátszás
if auto_play and not st.session_state.get("sim_kesz"):
    time.sleep(0.2)
    st.rerun()
