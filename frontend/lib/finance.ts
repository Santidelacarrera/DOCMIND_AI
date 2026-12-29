/**
 * Panel financiero (M9 + M22): tipos de /api/v1/finance/*, armado de la consulta y la geometría del
 * gráfico mensual (SVG propio, sin librerías). Sin imports, para que `node --test` lo cargue tal cual.
 */

export type Stats = {
  count: number;
  total: number;
  mean: number | null;
  median: number | null;
  min: number | null;
  max: number | null;
  low_confidence: number;
  corrected: number;
  /** Notas de crédito (DTE 61 y 112): restan, así que `total` es neto. */
  credit_notes: number;
  credit_notes_total: number;
};

export type MonthRow = Stats & { month: string };
export type SupplierRow = Stats & { rut: string; name: string | null; share: number | null };

export type Distribution = {
  count: number;
  /** Notas de crédito que quedan fuera de los cuantiles y de los atípicos. */
  credit_notes: number;
  p10: number | null;
  p25: number | null;
  p50: number | null;
  p75: number | null;
  p90: number | null;
  iqr: number | null;
  lower_fence: number | null;
  upper_fence: number | null;
};

export type FinanceSummary = {
  currency: "CLP";
  filters: { date_from: string | null; date_to: string | null; project_id: string | null; field: string | null };
  kpis: Stats;
  monthly: MonthRow[];
  undated: Stats & { included: boolean };
  top_suppliers: SupplierRow[];
  unidentified_supplier: Stats;
  distribution: Distribution;
  excluded: {
    not_clp: number;
    ambiguous: number;
    foreign_currency: number;
    outside_date_range: number;
    /** Documentos enteros que quedaron fuera por el tope de filas (`truncated`). */
    row_limit: number;
  };
  low_confidence_threshold: number;
  truncated: boolean;
};

export type Outlier = {
  document_id: string;
  filename: string;
  project_id: string;
  field: string;
  amount: number;
  date: string | null;
  supplier_rut: string | null;
  supplier_name: string | null;
  low_confidence: boolean;
  corrected: boolean;
  direction: "high" | "low";
};

export type FinanceFilters = { dateFrom: string; dateTo: string; projectId: string; field: string };

const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/;

/** Query string for the finance endpoints; empty filters are left out, bad dates too. */
export function financeQuery(orgId: string, filters: FinanceFilters, extra: Record<string, string> = {}): string {
  const params = new URLSearchParams({ organization_id: orgId });
  if (ISO_DAY.test(filters.dateFrom)) params.set("date_from", filters.dateFrom);
  if (ISO_DAY.test(filters.dateTo)) params.set("date_to", filters.dateTo);
  if (filters.projectId) params.set("project_id", filters.projectId);
  if (filters.field.trim()) params.set("field", filters.field.trim());
  for (const [key, value] of Object.entries(extra)) params.set(key, value);
  return params.toString();
}

/** Client-side check before asking the server (which checks again). */
export function filtersError(filters: FinanceFilters): string | null {
  if (filters.dateFrom && filters.dateTo && filters.dateFrom > filters.dateTo) {
    return "La fecha «desde» es posterior a la fecha «hasta».";
  }
  return null;
}

const MONTHS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];

/** "2026-03" -> "mar 2026". */
export function monthLabel(key: string): string {
  const match = /^(\d{4})-(\d{2})$/.exec(key);
  if (!match) return key;
  const index = Number(match[2]) - 1;
  return index >= 0 && index < 12 ? `${MONTHS[index]} ${match[1]}` : key;
}

/** What the server reports for the API error codes this page can get. */
export function financeErrorMessage(status: number, detail: unknown): string {
  if (detail === "DATE_RANGE_INVALID") return "El rango de fechas no es válido.";
  if (detail === "FIELD_NOT_AMOUNT") return "Ese campo no es un campo de monto (por ejemplo total_amount o monto_total).";
  if (status === 404) return "El proyecto no existe o no tienes acceso a él.";
  if (status === 403) return "No tienes permiso para ver los montos de esta organización.";
  if (status === 429) return "Demasiadas consultas seguidas. Espera un momento y vuelve a intentar.";
  return "No se pudo cargar el panel financiero. Intenta nuevamente.";
}

export type Bar = { key: string; label: string; x: number; y: number; width: number; height: number; value: number };
export type Chart = { width: number; height: number; baseline: number; max: number; min: number; bars: Bar[]; ticks: { y: number; value: number }[] };

/**
 * Bars for the monthly totals, in a viewBox of `width` x `height` with `pad` around the plot. Negative
 * totals (credit notes) go below a zero baseline. Months with no documents keep their slot at height 0.
 */
export function buildChart(rows: { month: string; total: number }[], width = 640, height = 220, pad = 28): Chart {
  const values = rows.map((r) => r.total);
  const max = Math.max(0, ...values);
  const min = Math.min(0, ...values);
  const span = max - min || 1;
  const plotH = height - pad * 2;
  const plotW = width - pad * 2;
  const baseline = pad + (max / span) * plotH;
  const slot = rows.length ? plotW / rows.length : plotW;
  const barW = Math.max(2, slot * 0.7);
  const bars = rows.map((r, i) => {
    const h = (Math.abs(r.total) / span) * plotH;
    return {
      key: r.month,
      label: monthLabel(r.month),
      x: pad + i * slot + (slot - barW) / 2,
      y: r.total >= 0 ? baseline - h : baseline,
      width: barW,
      height: h,
      value: r.total,
    };
  });
  const ticks = [max, (max + min) / 2, min]
    .filter((v, i, all) => all.indexOf(v) === i)
    .map((value) => ({ value, y: pad + ((max - value) / span) * plotH }));
  return { width, height, baseline, max, min, bars, ticks };
}

/** "12,5 %" for a share between 0 and 1. */
export function formatShare(share: number | null): string {
  if (share === null || Number.isNaN(share)) return "—";
  return `${(share * 100).toLocaleString("es-CL", { maximumFractionDigits: 1 })} %`;
}
