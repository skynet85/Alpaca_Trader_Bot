// CandidatesPanel.tsx — a jelöltszűrő élő eredménye: mi megy át és mi esik ki.
// Ez teszi láthatóvá a v1-ben bevezetett likviditási szűrőt.

import type { Jelolt } from "../types";

export function CandidatesPanel({ jeloltek }: { jeloltek: Jelolt[] }) {
  const at = jeloltek.filter((j) => j.atengedve);
  const ki = jeloltek.filter((j) => !j.atengedve);

  return (
    <section className="panel">
      <h2>
        Jelöltszűrő
        <span className="halvany"> · {at.length} átengedve · {ki.length} kiszűrve</span>
      </h2>
      <table className="tabla">
        <thead>
          <tr>
            <th>Termék</th><th className="jobb">Ár</th>
            <th className="jobb">Forgalom</th><th className="jobb">ATR%</th>
            <th>Döntés</th>
          </tr>
        </thead>
        <tbody>
          {jeloltek.map((j) => (
            <tr key={j.symbol} className={j.atengedve ? "" : "halvany-sor"}>
              <td>{j.symbol}</td>
              <td className="jobb mono">{j.ar}</td>
              <td className="jobb mono">
                {j.bar_forgalom_m != null ? `${j.bar_forgalom_m}M` : "—"}
              </td>
              <td className="jobb mono">
                {j.atr_pct != null ? `${j.atr_pct}%` : "—"}
              </td>
              <td>
                {j.atengedve
                  ? <span className="cimke long">átmegy</span>
                  : <span className="cimke kiszurt" title={j.indok}>✕ {j.indok}</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
