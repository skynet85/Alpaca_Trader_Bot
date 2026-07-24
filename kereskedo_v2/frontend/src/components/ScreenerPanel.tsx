// ScreenerPanel.tsx — a nap legaktívabb papírjai, a jelöltszűrőn átengedve.
// Az „Alkalmaz" gomb az átengedett neveket a watchlisthez adja.

import { useState } from "react";
import { api } from "../api";
import type { ScreenerJelolt } from "../types";

export function ScreenerPanel() {
  const [sorok, setSorok] = useState<ScreenerJelolt[]>([]);
  const [allapot, setAllapot] = useState("");

  const futtat = async () => {
    setAllapot("keresés…");
    try { setSorok(await api.screener()); setAllapot(""); }
    catch { setAllapot("nem elérhető"); }
  };

  const alkalmaz = async () => {
    setAllapot("hozzáadás…");
    try {
      const w = await api.screenerApply();
      setAllapot(`watchlist: ${w.symbols.length} termék`);
    } finally { setTimeout(() => setAllapot(""), 1500); }
  };

  return (
    <section className="panel">
      <h2>Screener {allapot && <span className="halvany">· {allapot}</span>}</h2>
      <div style={{ display: "flex", gap: 8, marginBottom: 10 }}>
        <button onClick={futtat}>Legaktívabbak lekérése</button>
        {sorok.some((s) => s.atengedve) && <button onClick={alkalmaz}>Átengedettek a watchlisthez</button>}
      </div>
      {sorok.length > 0 && (
        <table className="tabla">
          <thead><tr><th>Termék</th><th className="jobb">Forgalom</th><th>Döntés</th></tr></thead>
          <tbody>
            {sorok.map((s) => (
              <tr key={s.symbol} className={s.atengedve ? "" : "halvany-sor"}>
                <td>{s.symbol}</td>
                <td className="jobb mono">{s.forgalom_m != null ? `${s.forgalom_m}M` : "—"}</td>
                <td>{s.atengedve
                  ? <span className="cimke long">átmegy</span>
                  : <span className="cimke kiszurt" title={s.indok}>✕ {s.indok}</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
