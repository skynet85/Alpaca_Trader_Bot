# dashboard.py
# Monitorozó felület a bot futásainak követésére a lokális naplókból (logs/).
# A kereskedő apptól FÜGGETLENÜL fut, csak olvassa a CSV-ket — párhuzamosan futtatható:
#   streamlit run dashboard.py --server.port 8502
#
# Amit mutat: valós equity-görbe, A/B döntések és összehasonlítás, pontszám-elemzés,
# indikátor-pillanatképek, LLM-válaszok auditja, hibanapló.

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from streamlit_autorefresh import st_autorefresh

from trade_logger import load_trades, load_llm, load_equity, load_errors

st.set_page_config(page_title="Bot Monitor Dashboard", layout="wide")
st.title("📊 Kereskedő Bot — Futás-monitor")

# --- Oldalsáv ---
st.sidebar.header("Beállítások")
auto = st.sidebar.toggle("Automatikus frissítés", value=True)
freq = st.sidebar.number_input("Frissítés (másodperc)", min_value=5, value=30)
if auto:
    st_autorefresh(interval=freq * 1000, key="dash_refresh")

# --- Naplók betöltése ---
df_a, df_b = load_trades("A"), load_trades("B")
df_eq, df_llm, df_err = load_equity(), load_llm(), load_errors()

if df_a.empty and df_b.empty and df_eq.empty:
    st.info("Még nincsenek naplók. Futtasd az elemző appot (app.py), és a logs/ mappába "
            "kerülő adatok itt automatikusan megjelennek.")
    st.stop()

# Szimbólum-szűrő a meglévő adatokból
symbols = sorted(set(df_a.get("symbol", pd.Series(dtype=str)).dropna().unique())
                 | set(df_b.get("symbol", pd.Series(dtype=str)).dropna().unique()))
valasztott = st.sidebar.multiselect("Termék szűrő", options=symbols, default=symbols)

def szur(df):
    if df.empty or "symbol" not in df.columns or not valasztott:
        return df
    return df[df["symbol"].isin(valasztott)]

fa, fb = szur(df_a), szur(df_b)

# ----------------------------------------------------------------------
# KPI-SOR
# ----------------------------------------------------------------------
c1, c2, c3, c4, c5 = st.columns(5)
if not df_eq.empty:
    utolso = df_eq["portfolio_ertek"].iloc[-1]
    elso = df_eq["portfolio_ertek"].iloc[0]
    c1.metric("Portfólió", f"${utolso:,.0f}", f"{(utolso / elso - 1) * 100:+.2f}%")
else:
    c1.metric("Portfólió", "n/a")
c2.metric("A ciklusok", len(fa))
c3.metric("A végrehajtott", int((fa.get("vegrehajtva") == True).sum()) if not fa.empty else 0)
c4.metric("B végrehajtott", int((fb.get("vegrehajtva") == True).sum()) if not fb.empty else 0)
c5.metric("Hibák", len(df_err))

# ----------------------------------------------------------------------
# EQUITY-GÖRBE
# ----------------------------------------------------------------------
if not df_eq.empty:
    st.markdown("### 💰 Valós equity-görbe (papírszámla)")
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=df_eq["idopont"], y=df_eq["portfolio_ertek"],
                             mode="lines", name="Portfólió", line=dict(color="#00C0F2")))
    fig.add_trace(go.Scatter(x=df_eq["idopont"], y=df_eq["vasarloero"],
                             mode="lines", name="Vásárlóerő", line=dict(color="#888", dash="dot")))
    fig.update_layout(template="plotly_dark", height=300, margin=dict(t=10, b=10))
    st.plotly_chart(fig, use_container_width=True)

# ----------------------------------------------------------------------
# FÜLEK
# ----------------------------------------------------------------------
tab_ab, tab_pont, tab_llm, tab_hiba = st.tabs(
    ["🅰️🅱️ Döntések", "🎯 Pontszám-elemzés", "🤖 LLM-napló", "⚠️ Hibák"])

# --- A/B döntések ---
with tab_ab:
    if not fa.empty or not fb.empty:
        cA, cB = st.columns(2)
        for nev, df_ag, col in [("A — Pontozó szabály + vétó", fa, cA), ("B — Tiszta LLM", fb, cB)]:
            with col:
                st.markdown(f"**{nev}**")
                if df_ag.empty:
                    st.write("Nincs adat.")
                    continue
                stat = df_ag["dontes"].value_counts()
                st.write(" | ".join(f"{k}: {v}" for k, v in stat.items()))
                st.dataframe(
                    df_ag.sort_values("idopont", ascending=False)
                    [["idopont", "symbol", "ar", "dontes", "mennyiseg", "stop", "take_profit",
                      "vegrehajtva", "pont", "megjegyzes"]].head(50),
                    use_container_width=True, height=300)

        # Egyetértés-elemzés: ugyanabban a ciklusban mit mondott a két ág?
        if not fa.empty and not fb.empty:
            osszevont = pd.merge_asof(
                fa.sort_values("idopont"), fb.sort_values("idopont"),
                on="idopont", by="symbol", direction="nearest",
                tolerance=pd.Timedelta("30s"), suffixes=("_A", "_B"))
            osszevont = osszevont.dropna(subset=["dontes_B"])
            if len(osszevont):
                egyezes = (osszevont["dontes_A"] == osszevont["dontes_B"]).mean() * 100
                st.markdown(f"**Egyetértési arány (A vs B):** {egyezes:.1f}% "
                            f"({len(osszevont)} közös ciklus)")
                kereszt = pd.crosstab(osszevont["dontes_A"], osszevont["dontes_B"])
                st.dataframe(kereszt, use_container_width=True)
    else:
        st.write("Még nincs döntésnapló.")

# --- Pontszám-elemzés (A ág) ---
with tab_pont:
    if not fa.empty and "pont" in fa.columns and fa["pont"].notna().any():
        pontos = fa[pd.to_numeric(fa["pont"], errors="coerce").notna()].copy()
        pontos["pont"] = pontos["pont"].astype(float)

        st.markdown("**Pontszám-eloszlás** (hány szabály értett egyet az egyes ciklusokban)")
        eloszlas = pontos.groupby(["pont", "dontes"]).size().unstack(fill_value=0)
        st.bar_chart(eloszlas)

        st.markdown("**Indikátor-pillanatképek a belépéseknél** (VÉTEL/ELADÁS döntések)")
        belepok = pontos[pontos["dontes"].isin(["VÉTEL", "ELADÁS"])]
        if not belepok.empty:
            st.dataframe(
                belepok.sort_values("idopont", ascending=False)
                [["idopont", "symbol", "dontes", "pont", "rsi", "adx", "atr_pct",
                  "macd", "macd_signal", "sma50", "sma200"]].head(50),
                use_container_width=True, height=300)
        else:
            st.write("Még nem volt belépési döntés.")
    else:
        st.write("Még nincs pontszám-adat (az A ág naplójából jön).")

# --- LLM-napló ---
with tab_llm:
    if not df_llm.empty:
        fllm = szur(df_llm)
        agensek = sorted(fllm["agens"].dropna().unique())
        valasztott_agens = st.multiselect("Ügynök", options=agensek, default=agensek)
        fllm = fllm[fllm["agens"].isin(valasztott_agens)]
        for _, sor in fllm.sort_values("idopont", ascending=False).head(30).iterrows():
            with st.expander(f"{sor['idopont']} — {sor['symbol']} — {sor['agens']}"):
                st.markdown("**Prompt:**")
                st.text(str(sor["prompt"])[:2000])
                st.markdown("**Válasz:**")
                st.write(sor["valasz"])
    else:
        st.write("Még nincs LLM-napló.")

# --- Hibák ---
with tab_hiba:
    if not df_err.empty:
        st.dataframe(df_err.sort_values("idopont", ascending=False),
                     use_container_width=True, height=400)
    else:
        st.success("Nincs naplózott hiba. 🎉")
