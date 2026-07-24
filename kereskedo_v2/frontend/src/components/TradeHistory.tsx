// TradeHistory.tsx — a lezárt ügyletek. A WebSocket 'ügylet' eseményei élőben
// előre kerülnek; induláskor a REST /api/trades tölti fel a korábbiakat.

import { useEffect, useState } from "react";
import { api } from "../api";
import type { Ugylet } from "../types";
import { penz } from "./StatCard";

function ido(iso: string): string {
  try { return new Date(iso).toLocaleString("hu-HU"); } catch { return ""; }
}

export function TradeHistory({ elo }: { elo: Ugylet[] }) {
  const [kezdeti, setKezdeti] = useState<Ugylet[]>([]);
  useEffect(() => { api.trades().then(setKezdeti).catch(() => {}); }, []);

  // az élő (WS) ügyletek elöl, a kezdeti REST-lista mögé fűzve, duplikátum nélkül
  const kulcs = (u: Ugylet) => `${u.ido}-${u.symbol}`;
  const latott = new Set(elo.map(kulcs));
  const osszes = [...elo, ...kezdeti.filter((u) => !latott.has(kulcs(u)))];

  return (
    <section className="panel">
      <h2>Lezárt ügyletek <span className="halvany">· {osszes.length}</span></h2>
      {osszes.length === 0 ? (
        <p className="ures">Még nincs lezárt ügylet.</p>
      ) : (
        <table className="tabla">
          <thead>
            <tr>
              <th>Idő</th><th>Termék</th><th className="jobb">Be</th>
              <th className="jobb">Ki</th><th className="jobb">P/L</th><th>Ok</th>
            </tr>
          </thead>
          <tbody>
            {osszes.slice(0, 50).map((u, i) => (
              <tr key={`${kulcs(u)}-${i}`}>
                <td className="halvany" style={{ fontSize: 12 }}>{ido(u.ido)}</td>
                <td>{u.symbol}</td>
                <td className="jobb mono">{u.belepes_ar}</td>
                <td className="jobb mono">{u.kilepes_ar}</td>
                <td className={`jobb mono ${u.pl >= 0 ? "zold" : "piros"}`}>{penz(u.pl)}</td>
                <td className="halvany" style={{ fontSize: 12 }}>{u.ok}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
