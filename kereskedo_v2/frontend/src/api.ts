// api.ts — vékony REST-kliens a backendhez.
//
// A Vite proxy miatt relatív URL-eket használunk (/api/...), így fejlesztésben
// és éles buildben is ugyanaz a kód működik.

import type {
  MotorStatusz, Pozicio, Jelolt, Parameterek, Ugylet, EquityPont,
  Statisztika, Watchlist, ScreenerJelolt, Ertesites, BacktestEredmeny,
  WalkforwardAblak, OsszehasonlitasEredmeny, AttributionSor,
} from "./types";

async function kap<T>(url: string): Promise<T> {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url} -> ${r.status}`);
  return r.json() as Promise<T>;
}

async function kuld<T>(url: string, test: unknown): Promise<T> {
  const r = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(test),
  });
  if (!r.ok) throw new Error(`${url} -> ${r.status}`);
  return r.json() as Promise<T>;
}

async function kuldPut<T>(url: string, test: unknown): Promise<T> {
  const r = await fetch(url, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(test),
  });
  if (!r.ok) throw new Error(`${url} -> ${r.status}`);
  return r.json() as Promise<T>;
}

export const api = {
  health: () => kap<{ ok: boolean; mod: string; kliensek: number }>("/api/health"),
  status: () => kap<MotorStatusz>("/api/status"),
  positions: () => kap<Pozicio[]>("/api/positions"),
  candidates: () => kap<Jelolt[]>("/api/candidates"),

  indit: () => kuld<MotorStatusz>("/api/control", { parancs: "indit" }),
  leallit: () => kuld<MotorStatusz>("/api/control", { parancs: "leallit" }),
  egyCiklus: () => kuld<MotorStatusz>("/api/control", { parancs: "egy_ciklus" }),

  ellenoriz: (test: {
    symbol: string; ar: number; volumen?: number | null;
    atr?: number | null; shortable?: boolean; is_crypto?: boolean;
  }) => kuld<Jelolt>("/api/candidates/check", test),

  getConfig: () => kap<Parameterek>("/api/config"),
  putConfig: (p: Parameterek) => kuldPut<Parameterek>("/api/config", p),
  getWatchlist: () => kap<Watchlist>("/api/watchlist"),
  putWatchlist: (symbols: string[]) => kuldPut<Watchlist>("/api/watchlist", { symbols }),

  trades: () => kap<Ugylet[]>("/api/trades"),
  equity: () => kap<EquityPont[]>("/api/equity"),
  stats: () => kap<Statisztika>("/api/stats"),

  screener: () => kap<ScreenerJelolt[]>("/api/screener"),
  screenerApply: () => kuld<Watchlist>("/api/screener/apply", {}),
  notifications: () => kap<Ertesites[]>("/api/notifications"),

  backtest: (symbol: string) => kap<BacktestEredmeny>(`/api/backtest?symbol=${encodeURIComponent(symbol)}`),
  walkforward: (symbol: string) => kap<WalkforwardAblak[]>(`/api/walkforward?symbol=${encodeURIComponent(symbol)}`),
  attribution: (symbol: string) => kap<AttributionSor[]>(`/api/attribution?symbol=${encodeURIComponent(symbol)}`),
  compare: () => kap<OsszehasonlitasEredmeny>("/api/compare"),
};
