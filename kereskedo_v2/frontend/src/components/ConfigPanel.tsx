// ConfigPanel.tsx — a stratégia-paraméterek szerkesztése (a v1 oldalsáv megfelelője).
// Betöltéskor lekéri a jelenlegi configot, mentéskor visszaküldi; a motor
// azonnal az újakkal dolgozik.

import { useEffect, useState } from "react";
import { api } from "../api";
import type { Parameterek } from "../types";

const SZAM_MEZOK: { kulcs: keyof Parameterek; cimke: string; lepes: number }[] = [
  { kulcs: "min_score", cimke: "Min. pontszám (0–6)", lepes: 1 },
  { kulcs: "kockazat_pct", cimke: "Kockázat / trade (%)", lepes: 0.1 },
  { kulcs: "sl_atr", cimke: "Stop (× ATR)", lepes: 0.5 },
  { kulcs: "tp_atr", cimke: "Cél (× ATR)", lepes: 0.5 },
  { kulcs: "trail_atr", cimke: "Trailing (× ATR)", lepes: 0.5 },
  { kulcs: "max_position_pct", cimke: "Max. kitettség / pozíció (%)", lepes: 5 },
  { kulcs: "max_parhuzamos_pozicio", cimke: "Max. párhuzamos pozíció", lepes: 1 },
  { kulcs: "min_forgalom_m", cimke: "Jelöltszűrő: min. forgalom (M$)", lepes: 5 },
  { kulcs: "max_atr_pct", cimke: "Jelöltszűrő: max. ATR (%)", lepes: 0.5 },
  { kulcs: "min_ar", cimke: "Jelöltszűrő: min. ár ($)", lepes: 1 },
  { kulcs: "max_spread_atr_pct", cimke: "Max. spread (az ATR %-a)", lepes: 1 },
  { kulcs: "ido_kilepes_perc", cimke: "Időalapú kilépés (perc, 0=ki)", lepes: 15 },
  { kulcs: "veszteseg_szorzo", cimke: "Napi veszteséglimit (× kockázat)", lepes: 0.5 },
  { kulcs: "cel_szorzo", cimke: "Napi profitcél (× kockázat)", lepes: 0.5 },
  { kulcs: "napi_max_veszteseg_usd", cimke: "Napi max veszteség ($, 0=ki)", lepes: 50 },
  { kulcs: "napi_cel_usd", cimke: "Napi profitcél ($, 0=ki)", lepes: 50 },
  { kulcs: "eod_perc_zaras_elott", cimke: "Napvégi zárás (perc a zárás előtt)", lepes: 5 },
  { kulcs: "profit_aktivalas_usd", cimke: "Profit-védő aktiválás ($)", lepes: 25 },
  { kulcs: "profit_megtart_pct", cimke: "Profit-védő: csúcs megtartása (%)", lepes: 5 },
];

const KAPCSOLOK: { kulcs: keyof Parameterek; cimke: string }[] = [
  { kulcs: "allow_short", cimke: "Short engedélyezett" },
  { kulcs: "breakeven", cimke: "Breakeven stop" },
  { kulcs: "jelolt_szuro", cimke: "Jelöltszűrő aktív" },
  { kulcs: "spread_szuro", cimke: "Spread-szűrő" },
  { kulcs: "session_szuro", cimke: "Session-szűrő (NY 10–15:30)" },
  { kulcs: "napi_limit_szuro", cimke: "Napi limitek" },
  { kulcs: "makro_rezsim_szuro", cimke: "Makró rezsim" },
  { kulcs: "korrelacio_szuro", cimke: "Korreláció-szűrő" },
  { kulcs: "earnings_blackout", cimke: "Earnings-blackout" },
  { kulcs: "eod_zaras", cimke: "Napvégi zárás" },
  { kulcs: "auto_kripto", cimke: "Auto-kriptó (zárt piacnál)" },
  { kulcs: "kripto_trend_szuro", cimke: "Kriptó trend-szűrő (emelkedő SMA200)" },
  { kulcs: "llm_szuro", cimke: "LLM A/B vétó (ha elérhető)" },
];

export function ConfigPanel() {
  const [p, setP] = useState<Parameterek | null>(null);
  const [allapot, setAllapot] = useState<"" | "mentve" | "mentés…">("");

  useEffect(() => { api.getConfig().then(setP).catch(() => {}); }, []);

  if (!p) return <section className="panel"><h2>Stratégia</h2><p className="ures">Betöltés…</p></section>;

  const modosit = (k: keyof Parameterek, v: number | boolean) =>
    setP({ ...p, [k]: v });

  const ment = async () => {
    setAllapot("mentés…");
    try { setP(await api.putConfig(p)); setAllapot("mentve"); }
    finally { setTimeout(() => setAllapot(""), 1500); }
  };

  return (
    <section className="panel">
      <h2>Stratégia {allapot && <span className="halvany">· {allapot}</span>}</h2>
      <label className="config-mezo" style={{ marginBottom: 10 }}>
        <span>Eszközosztály</span>
        <select value={p.eszkozosztaly}
          onChange={(e) => modosit("eszkozosztaly", e.target.value as Parameterek["eszkozosztaly"])}
          style={{ background: "var(--sor)", color: "var(--szoveg)",
                   border: "1px solid var(--vonal)", borderRadius: 5, padding: "5px 8px" }}>
          <option value="mind">Mind</option>
          <option value="reszveny">Részvény</option>
          <option value="kripto">Kriptó</option>
        </select>
      </label>
      <div className="config-racs">
        {SZAM_MEZOK.map(({ kulcs, cimke, lepes }) => (
          <label key={kulcs} className="config-mezo">
            <span>{cimke}</span>
            <input
              type="number" step={lepes} value={p[kulcs] as number}
              onChange={(e) => modosit(kulcs, Number(e.target.value))}
            />
          </label>
        ))}
      </div>
      <div className="config-kapcsolok">
        {KAPCSOLOK.map(({ kulcs, cimke }) => (
          <label key={kulcs} className="config-kapcsolo">
            <input
              type="checkbox" checked={p[kulcs] as boolean}
              onChange={(e) => modosit(kulcs, e.target.checked)}
            />
            <span>{cimke}</span>
          </label>
        ))}
      </div>
      <button onClick={ment} style={{ marginTop: 10 }}>Mentés</button>
    </section>
  );
}
