// ControlBar.tsx — a motor vezérlése (indít/leállít/egy ciklus) és állapota.

import { useState } from "react";
import { api } from "../api";
import type { MotorStatusz } from "../types";

interface Props {
  statusz: MotorStatusz | null;
  kapcsolat: "csatlakozik" | "él" | "megszakadt";
}

export function ControlBar({ statusz, kapcsolat }: Props) {
  const [dolgozik, setDolgozik] = useState(false);
  const fut = statusz?.allapot === "fut";

  const hivas = async (fn: () => Promise<unknown>) => {
    setDolgozik(true);
    try { await fn(); } finally { setDolgozik(false); }
  };

  return (
    <div className="controlbar">
      <div className="controlbar-bal">
        <span className={`pont ${kapcsolat === "él" ? "zold" : "piros"}`} />
        <span className="mod-cimke">
          {statusz?.mod?.toUpperCase() ?? "…"} mód
        </span>
        <span className={`allapot ${fut ? "fut" : ""}`}>
          {fut ? "● fut" : "○ áll"}
        </span>
        {statusz && (
          <span className="halvany">
            {statusz.ciklusok} ciklus · {statusz.nyitott_poziciok} pozíció
          </span>
        )}
      </div>
      <div className="controlbar-jobb">
        <button disabled={dolgozik || fut} onClick={() => hivas(api.indit)}>
          Indít
        </button>
        <button disabled={dolgozik || !fut} onClick={() => hivas(api.leallit)}>
          Leállít
        </button>
        <button disabled={dolgozik} onClick={() => hivas(api.egyCiklus)}>
          Egy ciklus
        </button>
      </div>
    </div>
  );
}
