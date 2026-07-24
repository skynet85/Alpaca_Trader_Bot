// PositionsPanel.tsx — a nyitott pozíciók élő táblája.
// Kiemeli, ha egy pozíción NINCS bróker-oldali stop (a v1 tanulsága).

import type { Pozicio } from "../types";
import { penz, szazalek } from "./StatCard";

export function PositionsPanel({ poziciok }: { poziciok: Pozicio[] }) {
  if (poziciok.length === 0) {
    return (
      <section className="panel">
        <h2>Nyitott pozíciók</h2>
        <p className="ures">Nincs nyitott pozíció.</p>
      </section>
    );
  }

  return (
    <section className="panel">
      <h2>Nyitott pozíciók ({poziciok.length})</h2>
      <table className="tabla">
        <thead>
          <tr>
            <th>Termék</th><th>Irány</th><th className="jobb">Db</th>
            <th className="jobb">Belépés</th><th className="jobb">Ár</th>
            <th className="jobb">Lebegő P/L</th><th className="jobb">Stop</th>
          </tr>
        </thead>
        <tbody>
          {poziciok.map((p) => (
            <tr key={p.symbol}>
              <td>
                {p.symbol}{" "}
                {p.is_crypto && <span className="cimke kripto">kriptó</span>}
              </td>
              <td>
                <span className={`cimke ${p.oldal === "long" ? "long" : "short"}`}>
                  {p.oldal === "long" ? "VÉTEL" : "SHORT"}
                </span>
              </td>
              <td className="jobb mono">{p.qty}</td>
              <td className="jobb mono">{p.belepes_ar}</td>
              <td className="jobb mono">{p.jelenlegi_ar}</td>
              <td className={`jobb mono ${p.lebego_pl >= 0 ? "zold" : "piros"}`}>
                {penz(p.lebego_pl)} <span className="halvany">{szazalek(p.lebego_pl_pct)}</span>
              </td>
              <td className="jobb mono">
                {p.stop_a_brokernel
                  ? (p.stop ?? "—")
                  : <span className="figyelem" title="Nincs bróker-oldali stop!">⚠ nincs</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
