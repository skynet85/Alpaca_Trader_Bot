// useLiveFeed.ts — a valós idejű állapot egyetlen forrása.
//
// Csatlakozik a /ws WebSockethez, feldolgozza a szerver push-eseményeit, és
// összegyűjti az aktuális állapotot (státusz, pozíciók, jelöltek, jelzés-folyam,
// napló). Ha a kapcsolat megszakad, automatikusan újracsatlakozik — egy élő
// kereskedő felület nem maradhat némán, ha egy pillanatra elmegy a hálózat.

import { useEffect, useRef, useState } from "react";
import type {
  MotorStatusz, Pozicio, Jelolt, Jelzes, NaploSor, Ugylet, WsEsemeny,
} from "./types";

export interface LiveAllapot {
  kapcsolat: "csatlakozik" | "él" | "megszakadt";
  statusz: MotorStatusz | null;
  poziciok: Pozicio[];
  jeloltek: Jelolt[];
  jelzesek: Jelzes[];   // legfrissebb elöl, max 20
  naplo: NaploSor[];    // legfrissebb elöl, max 50
  ugyletek: Ugylet[];   // legfrissebb elöl, max 50
}

const KEZDO: LiveAllapot = {
  kapcsolat: "csatlakozik",
  statusz: null,
  poziciok: [],
  jeloltek: [],
  jelzesek: [],
  naplo: [],
  ugyletek: [],
};

export function useLiveFeed(): LiveAllapot {
  const [allapot, setAllapot] = useState<LiveAllapot>(KEZDO);
  const wsRef = useRef<WebSocket | null>(null);
  const ujraRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    let elve = true;

    const csatlakozik = () => {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      const ws = new WebSocket(`${proto}://${location.host}/ws`);
      wsRef.current = ws;

      ws.onopen = () => {
        if (elve) setAllapot((a) => ({ ...a, kapcsolat: "él" }));
      };

      ws.onmessage = (ev) => {
        if (!elve) return;
        let e: WsEsemeny;
        try { e = JSON.parse(ev.data); } catch { return; }
        setAllapot((a) => alkalmaz(a, e));
      };

      ws.onclose = () => {
        if (!elve) return;
        setAllapot((a) => ({ ...a, kapcsolat: "megszakadt" }));
        // újracsatlakozás 1,5 mp múlva
        ujraRef.current = setTimeout(csatlakozik, 1500);
      };

      ws.onerror = () => ws.close();
    };

    csatlakozik();

    return () => {
      elve = false;
      if (ujraRef.current) clearTimeout(ujraRef.current);
      wsRef.current?.close();
    };
  }, []);

  return allapot;
}

function alkalmaz(a: LiveAllapot, e: WsEsemeny): LiveAllapot {
  switch (e.tipus) {
    case "statusz":
      return { ...a, statusz: e.data };
    case "pozíciók":
      return { ...a, poziciok: e.data };
    case "jelöltek":
      return { ...a, jeloltek: e.data };
    case "jelzés":
      return { ...a, jelzesek: [e.data, ...a.jelzesek].slice(0, 20) };
    case "napló":
      return { ...a, naplo: [e.data, ...a.naplo].slice(0, 50) };
    case "ügylet":
      return { ...a, ugyletek: [e.data, ...a.ugyletek].slice(0, 50) };
    default:
      return a;
  }
}
