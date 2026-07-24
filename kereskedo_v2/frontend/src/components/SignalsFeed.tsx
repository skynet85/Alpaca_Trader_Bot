// SignalsFeed.tsx — a beérkező kereskedési jelzések folyama (legfrissebb elöl).

import type { Jelzes } from "../types";

function ido(iso: string): string {
  try { return new Date(iso).toLocaleTimeString("hu-HU"); } catch { return ""; }
}

export function SignalsFeed({ jelzesek }: { jelzesek: Jelzes[] }) {
  return (
    <section className="panel">
      <h2>Jelzések</h2>
      {jelzesek.length === 0 ? (
        <p className="ures">Még nincs jelzés ebben a munkamenetben.</p>
      ) : (
        <ul className="feed">
          {jelzesek.map((j, i) => (
            <li key={`${j.symbol}-${j.idopont}-${i}`} className="feed-sor">
              <span className="feed-ido">{ido(j.idopont)}</span>
              <span className={`cimke ${jelSzin(j.irany)}`}>{j.irany}</span>
              <span className="feed-symbol">{j.symbol}</span>
              <span className="feed-pont">{j.pont}/{j.max_pont} pont</span>
              {j.b_dontes && (
                <span className="ab" title={j.b_ok}>
                  A:{j.a_dontes} · B:{j.b_dontes}
                  {j.a_dontes !== j.b_dontes && <span className="figyelem"> ⚠</span>}
                </span>
              )}
              <span className="halvany mono">
                @ {j.ar}{j.stop != null && ` · SL ${j.stop}`}{j.cel != null && ` · TP ${j.cel}`}
              </span>
              {!j.vegrehajtva && <span className="cimke kiszurt">nem hajtva végre</span>}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function jelSzin(irany: string): string {
  if (irany === "VÉTEL") return "long";
  if (irany === "ELADÁS") return "short";
  return "semleges-cimke";
}
