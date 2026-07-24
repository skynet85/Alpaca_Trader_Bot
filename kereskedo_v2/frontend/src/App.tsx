// App.tsx — a fő képernyő. Élő állapot a WebSocketből, vezérlés és beállítás REST-en.
// Két nézet: „Élő" (pozíciók, jelzések, jelöltek, napló) és „Beállítás + történet".

import { useState } from "react";
import { useLiveFeed } from "./useLiveFeed";
import { ControlBar } from "./components/ControlBar";
import { StatCard, penz } from "./components/StatCard";
import { PositionsPanel } from "./components/PositionsPanel";
import { SignalsFeed } from "./components/SignalsFeed";
import { CandidatesPanel } from "./components/CandidatesPanel";
import { ConfigPanel } from "./components/ConfigPanel";
import { WatchlistPanel } from "./components/WatchlistPanel";
import { TradeHistory } from "./components/TradeHistory";
import { ScreenerPanel } from "./components/ScreenerPanel";
import { AnalyticsPanel } from "./components/AnalyticsPanel";
import type { NaploSor } from "./types";

type Nezet = "elo" | "beallitas" | "elemzes";

export default function App() {
  const live = useLiveFeed();
  const [nezet, setNezet] = useState<Nezet>("elo");
  const s = live.statusz;
  const napiPl = s?.napi_pl ?? null;

  return (
    <div className="app">
      <header className="fejlec">
        <h1>Kereskedő <span className="verzio">v2</span></h1>
        {live.kapcsolat === "megszakadt" && (
          <span className="kapcsolat-figyelem">⚠ kapcsolat megszakadt — újracsatlakozás…</span>
        )}
        <nav className="fulek">
          <button className={nezet === "elo" ? "aktiv" : ""} onClick={() => setNezet("elo")}>Élő</button>
          <button className={nezet === "beallitas" ? "aktiv" : ""} onClick={() => setNezet("beallitas")}>
            Beállítás
          </button>
          <button className={nezet === "elemzes" ? "aktiv" : ""} onClick={() => setNezet("elemzes")}>
            Elemzés
          </button>
        </nav>
      </header>

      <ControlBar statusz={s} kapcsolat={live.kapcsolat} />

      <div className="statsor">
        <StatCard cimke="Portfólió" ertek={penz(s?.portfolio_ertek)} />
        <StatCard cimke="Napi P/L" ertek={penz(napiPl)}
          szin={napiPl == null ? "semleges" : napiPl >= 0 ? "zold" : "piros"} />
        <StatCard cimke="Nyitott pozíció" ertek={String(s?.nyitott_poziciok ?? "—")} />
        <StatCard cimke="Ciklusok" ertek={String(s?.ciklusok ?? "—")} />
      </div>

      {nezet === "elo" ? (
        <div className="racs">
          <div className="oszlop-bal">
            <PositionsPanel poziciok={live.poziciok} />
            <SignalsFeed jelzesek={live.jelzesek} />
          </div>
          <div className="oszlop-jobb">
            <CandidatesPanel jeloltek={live.jeloltek} />
            <NaploDoboz naplo={live.naplo} />
          </div>
        </div>
      ) : nezet === "beallitas" ? (
        <div className="racs">
          <div className="oszlop-bal">
            <ConfigPanel />
            <WatchlistPanel />
          </div>
          <div className="oszlop-jobb">
            <ScreenerPanel />
            <TradeHistory elo={live.ugyletek} />
          </div>
        </div>
      ) : (
        <AnalyticsPanel />
      )}
    </div>
  );
}

function NaploDoboz({ naplo }: { naplo: NaploSor[] }) {
  return (
    <section className="panel">
      <h2>Napló</h2>
      {naplo.length === 0 ? (
        <p className="ures">Nincs bejegyzés.</p>
      ) : (
        <ul className="naplo">
          {naplo.map((n, i) => (
            <li key={i} className={`naplo-sor ${n.szint}`}>{n.szoveg}</li>
          ))}
        </ul>
      )}
    </section>
  );
}
