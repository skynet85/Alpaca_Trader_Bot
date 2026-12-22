// types.ts — a backend schemas.py TÜKÖRKÉPE.
//
// Ez az API-szerződés kliensoldali fele. Minden mező pontosan megfelel a
// backend Pydantic-modelljeinek. Ha a backend séma változik, ennek is
// változnia kell — az ellenőrző szkript (scripts/check_contract) ezt fogja.

export type Irany = "VÉTEL" | "ELADÁS" | "KIVÁRÁS";
export type MotorAllapot = "áll" | "fut" | "hiba";
export type Mod = "mock" | "paper" | "live";

export interface Pozicio {
  symbol: string;
  oldal: "long" | "short";
  qty: number;
  belepes_ar: number;
  jelenlegi_ar: number;
  lebego_pl: number;
  lebego_pl_pct: number;
  stop: number | null;
  cel: number | null;
  r_tobbszoros: number | null;
  stop_a_brokernel: boolean;
  is_crypto: boolean;
}

export interface Jelzes {
  idopont: string;
  symbol: string;
  irany: Irany;
  pont: number;
  max_pont: number;
  ar: number;
  stop: number | null;
  cel: number | null;
  is_crypto: boolean;
  vegrehajtva: boolean;
  megjegyzes: string;
  a_dontes: Irany;
  b_dontes: string | null;
  b_ok: string;
}

export interface Jelolt {
  symbol: string;
  ar: number;
  bar_forgalom_m: number | null;
  atr_pct: number | null;
  atengedve: boolean;
  indok: string;
}

export interface MotorStatusz {
  allapot: MotorAllapot;
  mod: Mod;
  fut_ota_mp: number;
  ciklusok: number;
  nyitott_poziciok: number;
  utolso_ciklus: string | null;
  portfolio_ertek: number | null;
  napi_pl: number | null;
  uzenet: string;
}

export interface NaploSor {
  szint: string;
  szoveg: string;
}

export interface Parameterek {
  min_score: number;
  allow_short: boolean;
  kockazat_pct: number;
  sl_atr: number;
  tp_atr: number;
  max_position_pct: number;
  max_parhuzamos_pozicio: number;
  trail_atr: number;
  breakeven: boolean;
  jelolt_szuro: boolean;
  min_forgalom_m: number;
  max_atr_pct: number;
  min_ar: number;
  spread_szuro: boolean;
  max_spread_atr_pct: number;
  session_szuro: boolean;
  ido_kilepes_perc: number;
  napi_limit_szuro: boolean;
  veszteseg_szorzo: number;
  cel_szorzo: number;
  makro_rezsim_szuro: boolean;
  korrelacio_szuro: boolean;
  earnings_blackout: boolean;
  eszkozosztaly: "mind" | "reszveny" | "kripto";
  auto_kripto: boolean;
  eod_zaras: boolean;
  eod_perc_zaras_elott: number;
  napi_max_veszteseg_usd: number;
  napi_cel_usd: number;
  llm_szuro: boolean;
  llm_pont_kuszob: number;
  kripto_trend_szuro: boolean;
  profit_vedelem: boolean;
  profit_aktivalas_usd: number;
  profit_megtart_pct: number;
}

export interface ScreenerJelolt {
  symbol: string;
  ar: number | null;
  forgalom_m: number | null;
  atengedve: boolean;
  indok: string;
}

export interface Ertesites {
  ido: string;
  szint: string;
  cim: string;
  uzenet: string;
}

export interface BacktestEredmeny {
  symbol: string;
  kezdo_toke: number;
  zaro_toke: number;
  teljes_hozam_pct: number;
  sharpe: number;
  max_drawdown_pct: number;
  trade_szam: number;
  talalati_arany_pct: number;
  profit_factor: number;
  equity: number[];
}

export interface WalkforwardAblak {
  ablak: number;
  hozam_pct: number;
  trade_szam: number;
  talalati_arany_pct: number;
}

export interface OsszehasonlitasEredmeny {
  a_dontesek: number;
  b_dontesek: number;
  egyezes: number;
  egyezes_pct: number | null;
  b_vetozott: number;
}

export interface AttributionSor {
  min_score: number;
  hozam_pct: number;
  trade_szam: number;
  talalati_arany_pct: number;
}

export interface Ugylet {
  ido: string;
  symbol: string;
  qty: number;
  belepes_ar: number;
  kilepes_ar: number;
  pl: number;
  ok: string;
}

export interface EquityPont {
  ido: string;
  portfolio_ertek: number;
  napi_pl: number;
}

export interface Statisztika {
  ugyletek: number;
  ossz_pl: number;
  nyero: number;
  talalati_arany: number | null;
}

export interface Watchlist {
  symbols: string[];
}

// A WebSocket-esemény burka (backend: WsEsemeny)
export type WsEsemeny =
  | { tipus: "statusz"; ts: string; data: MotorStatusz }
  | { tipus: "pozíciók"; ts: string; data: Pozicio[] }
  | { tipus: "jelzés"; ts: string; data: Jelzes }
  | { tipus: "jelöltek"; ts: string; data: Jelolt[] }
  | { tipus: "napló"; ts: string; data: NaploSor }
  | { tipus: "ügylet"; ts: string; data: Ugylet };
