// AnalyticsPanel.tsx — elemző eszközök: backtest (equity-görbével), attribution
// (min_score-küszöb hatása), walkforward (gördülő ablakok), compare (A/B).
// A számítást a backend core.backtest végzi a kiválasztott termékre.

import { useState } from "react";
import { api } from "../api";
import type {
  BacktestEredmeny, WalkforwardAblak, OsszehasonlitasEredmeny, AttributionSor,
} from "../types";

const TERMEKEK = ["QQQ", "NVDA", "AMD", "SMCI", "TSLA", "AAPL", "MSFT", "SPY", "BTC/USD", "ETH/USD"];

export function AnalyticsPanel() {
  const [symbol, setSymbol] = useState("QQQ");
  const [bt, setBt] = useState<BacktestEredmeny | null>(null);
  const [wf, setWf] = useState<WalkforwardAblak[]>([]);
  const [attr, setAttr] = useState<AttributionSor[]>([]);
  const [cmp, setCmp] = useState<OsszehasonlitasEredmeny | null>(null);
  const [dolgozik, setDolgozik] = useState(false);

  const futtat = async () => {
    setDolgozik(true);
    try {
      const [b, w, a, c] = await Promise.all([
        api.backtest(symbol), api.walkforward(symbol),
        api.attribution(symbol), api.compare(),
      ]);
      setBt(b); setWf(w); setAttr(a); setCmp(c);
    } finally { setDolgozik(false); }
  };

  return (
    <section className="panel">
      <h2>Elemzés</h2>
      <div style={{ display: "flex", gap: 8, marginBottom: 12, alignItems: "center" }}>
        <select value={symbol} onChange={(e) => setSymbol(e.target.value)}
          style={{ background: "var(--sor)", color: "var(--szoveg)",
                   border: "1px solid var(--vonal)", borderRadius: 5, padding: "5px 8px" }}>
          {TERMEKEK.map((t) => <option key={t} value={t}>{t}</option>)}
        </select>
        <button onClick={futtat} disabled={dolgozik}>
          {dolgozik ? "Számítás…" : "Backtest futtatása"}
        </button>
      </div>

      {bt && (
        <>
          <div className="statsor" style={{ marginBottom: 12 }}>
            <Metrika cimke="Hozam" ertek={`${bt.teljes_hozam_pct >= 0 ? "+" : ""}${bt.teljes_hozam_pct}%`}
              szin={bt.teljes_hozam_pct >= 0 ? "zold" : "piros"} />
            <Metrika cimke="Trade" ertek={String(bt.trade_szam)} />
            <Metrika cimke="Találati" ertek={`${bt.talalati_arany_pct}%`} />
            <Metrika cimke="Sharpe / MaxDD" ertek={`${bt.sharpe} / ${bt.max_drawdown_pct}%`} />
          </div>
          <Sparkline ertekek={bt.equity} />
        </>
      )}

      {attr.length > 0 && (
        <div style={{ marginTop: 14 }}>
          <h3 style={{ fontSize: 13, margin: "0 0 6px" }}>Pontszám-küszöb hatása (attribution)</h3>
          <table className="tabla">
            <thead><tr><th>min_score</th><th className="jobb">Hozam</th>
              <th className="jobb">Trade</th><th className="jobb">Találati</th></tr></thead>
            <tbody>
              {attr.map((a) => (
                <tr key={a.min_score}>
                  <td>{a.min_score}</td>
                  <td className={`jobb mono ${a.hozam_pct >= 0 ? "zold" : "piros"}`}>
                    {a.hozam_pct >= 0 ? "+" : ""}{a.hozam_pct}%</td>
                  <td className="jobb mono">{a.trade_szam}</td>
                  <td className="jobb mono">{a.talalati_arany_pct}%</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {wf.length > 0 && (
        <div style={{ marginTop: 14 }}>
          <h3 style={{ fontSize: 13, margin: "0 0 6px" }}>Walk-forward ablakok</h3>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            {wf.map((w) => (
              <span key={w.ablak} className="cimke"
                style={{ background: "var(--sor)", padding: "4px 10px" }}>
                #{w.ablak}: <span className={w.hozam_pct >= 0 ? "zold" : "piros"}>
                  {w.hozam_pct >= 0 ? "+" : ""}{w.hozam_pct}%</span> ({w.trade_szam} trade)
              </span>
            ))}
          </div>
        </div>
      )}

      {cmp && cmp.a_dontesek > 0 && (
        <p className="halvany" style={{ marginTop: 14, fontSize: 13 }}>
          A/B összevetés a naplóból: {cmp.a_dontesek} szabály-döntés, {cmp.b_dontesek} LLM-döntés,
          egyezés {cmp.egyezes_pct ?? "—"}%, az LLM {cmp.b_vetozott}× vétózott.
        </p>
      )}
    </section>
  );
}

function Metrika({ cimke, ertek, szin }: { cimke: string; ertek: string; szin?: string }) {
  return (
    <div className="stat">
      <div className="stat-cimke">{cimke}</div>
      <div className={`stat-ertek ${szin ?? ""}`} style={{ fontSize: 18 }}>{ertek}</div>
    </div>
  );
}

// egyszerű inline SVG equity-görbe (nincs külső könyvtár-függőség)
function Sparkline({ ertekek }: { ertekek: number[] }) {
  if (ertekek.length < 2) return null;
  const w = 620, h = 90;
  const min = Math.min(...ertekek), max = Math.max(...ertekek);
  const tart = max - min || 1;
  const pont = ertekek.map((v, i) => {
    const x = (i / (ertekek.length - 1)) * w;
    const y = h - ((v - min) / tart) * h;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(" ");
  const utolso = ertekek[ertekek.length - 1];
  const nyer = utolso >= ertekek[0];
  return (
    <svg viewBox={`0 0 ${w} ${h}`} style={{ width: "100%", height: 90 }}>
      <polyline points={pont} fill="none"
        stroke={nyer ? "var(--zold)" : "var(--piros)"} strokeWidth="1.5" />
    </svg>
  );
}
