// StatCard.tsx — egy összegző szám (portfólió, napi P/L, ciklusok…).

interface Props {
  cimke: string;
  ertek: string;
  szin?: "semleges" | "zold" | "piros";
}

export function StatCard({ cimke, ertek, szin = "semleges" }: Props) {
  return (
    <div className="stat">
      <div className="stat-cimke">{cimke}</div>
      <div className={`stat-ertek ${szin}`}>{ertek}</div>
    </div>
  );
}

export function penz(v: number | null | undefined): string {
  if (v == null) return "—";
  return v.toLocaleString("hu-HU", { style: "currency", currency: "USD" });
}

export function szazalek(v: number | null | undefined): string {
  if (v == null) return "—";
  return `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`;
}
