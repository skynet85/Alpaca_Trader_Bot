// WatchlistPanel.tsx — a figyelt termékek szerkesztése.
// Vesszővel elválasztott lista; mentéskor a backend normalizálja és visszaadja.

import { useEffect, useState } from "react";
import { api } from "../api";

export function WatchlistPanel() {
  const [szoveg, setSzoveg] = useState("");
  const [allapot, setAllapot] = useState("");

  useEffect(() => {
    api.getWatchlist().then((w) => setSzoveg(w.symbols.join(", "))).catch(() => {});
  }, []);

  const ment = async () => {
    setAllapot("mentés…");
    const symbols = szoveg.split(",").map((s) => s.trim()).filter(Boolean);
    try {
      const w = await api.putWatchlist(symbols);
      setSzoveg(w.symbols.join(", "));
      setAllapot(`${w.symbols.length} termék mentve`);
    } finally {
      setTimeout(() => setAllapot(""), 1500);
    }
  };

  return (
    <section className="panel">
      <h2>Figyelt termékek {allapot && <span className="halvany">· {allapot}</span>}</h2>
      <textarea
        value={szoveg} onChange={(e) => setSzoveg(e.target.value)} rows={3}
        placeholder="QQQ, NVDA, BTC/USD…"
        style={{ width: "100%", background: "var(--sor)", color: "var(--szoveg)",
                 border: "1px solid var(--vonal)", borderRadius: 6, padding: 8,
                 fontFamily: "ui-monospace, monospace", fontSize: 13, resize: "vertical" }}
      />
      <button onClick={ment} style={{ marginTop: 8 }}>Mentés</button>
    </section>
  );
}
