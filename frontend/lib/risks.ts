// Helpers for the contractual-risk page (M21). Pure functions, no React, so `npm run test:unit` can
// exercise them with Node's test runner.

export type RiskSeverity = "alta" | "media" | "baja";

export const SEVERITY_ORDER: RiskSeverity[] = ["alta", "media", "baja"];

export const SEVERITY_LABELS: Record<RiskSeverity, string> = {
  alta: "Alta",
  media: "Media",
  baja: "Baja",
};

export type RiskEvidence = { page: number; start: number; end: number; text: string };

export type RiskFinding = {
  id: string;
  category: string;
  category_label: string;
  severity: RiskSeverity;
  severity_reason: string;
  page: number;
  position: { start: number; end: number };
  clause: string;
  match: { start: number; end: number; text: string };
  explanation: string;
  recommendation: string;
  details: Record<string, unknown>;
  evidence: RiskEvidence[];
};

export type RiskReport = {
  document_id: string;
  filename: string;
  disclaimer: string;
  method: string;
  criteria: { categories: string[]; min_severity: RiskSeverity };
  summary: {
    total: number;
    by_severity: Record<RiskSeverity, number>;
    by_category: Record<string, number>;
    pages_analyzed: number;
    truncated: boolean;
  };
  findings: RiskFinding[];
};

export type RiskCatalog = {
  categories: { id: string; label: string }[];
  severities: RiskSeverity[];
  disclaimer: string;
};

export type RiskCriteria = { categories: string[]; minSeverity: RiskSeverity };

export function isSeverity(value: unknown): value is RiskSeverity {
  return value === "alta" || value === "media" || value === "baja";
}

/**
 * The quoted clause cut around the words that raised the finding, to highlight them on the page. The
 * API counts positions in characters, not UTF-16 units; if they do not match the text, nothing is marked.
 */
export function splitAtMatch(
  evidence: Pick<RiskEvidence, "start" | "text">,
  match: RiskFinding["match"],
): { before: string; hit: string; after: string } {
  const chars = Array.from(evidence.text);
  const from = match.start - evidence.start;
  const to = match.end - evidence.start;
  const hit = from >= 0 && to > from ? chars.slice(from, to).join("") : "";
  if (!hit || hit !== match.text) return { before: evidence.text, hit: "", after: "" };
  return { before: chars.slice(0, from).join(""), hit, after: chars.slice(to).join("") };
}

/** Findings grouped by severity, highest first; each group keeps the server's order. */
export function groupBySeverity(findings: RiskFinding[]): Record<RiskSeverity, RiskFinding[]> {
  const groups: Record<RiskSeverity, RiskFinding[]> = { alta: [], media: [], baja: [] };
  for (const finding of findings) {
    if (isSeverity(finding.severity)) groups[finding.severity].push(finding);
  }
  return groups;
}

/**
 * API path of the analysis. `categories` is left out when every category is selected (the server
 * default), and the values are URL-encoded.
 */
export function riskPath(
  documentId: string,
  orgId: string,
  criteria: RiskCriteria,
  allCategories: string[],
  format: "json" | "csv" | "xlsx" = "json",
): string {
  const params = new URLSearchParams({ organization_id: orgId });
  const everything =
    criteria.categories.length === allCategories.length &&
    allCategories.every((c) => criteria.categories.includes(c));
  if (!everything) params.set("categories", criteria.categories.join(","));
  if (criteria.minSeverity !== "baja") params.set("min_severity", criteria.minSeverity);
  if (format !== "json") params.set("format", format);
  return `/api/v1/documents/${encodeURIComponent(documentId)}/contract-risks?${params.toString()}`;
}

const ERROR_MESSAGES: Record<string, string> = {
  DOCUMENT_NOT_PROCESSED: "Todavía estamos leyendo ese documento. Espera a que termine y prueba de nuevo.",
  DOCUMENT_HAS_NO_TEXT: "Ese documento no tiene texto que se pueda leer.",
  DOCUMENT_NOT_FOUND: "El documento no existe o no tienes acceso a él.",
  RISK_CATEGORY_UNKNOWN: "Una de las cláusulas elegidas ya no está en la lista. Recarga la página.",
  RISK_SEVERITY_UNKNOWN: "La severidad mínima elegida no existe.",
  RATE_LIMITED: "Hiciste muchas búsquedas seguidas. Espera un minuto y prueba de nuevo.",
  FORBIDDEN: "No tienes permiso para revisar documentos de esta organización.",
};

export function riskErrorMessage(code: unknown): string {
  if (typeof code === "string" && ERROR_MESSAGES[code]) return ERROR_MESSAGES[code];
  return "No se pudo revisar el contrato. Prueba de nuevo en un momento.";
}

const STORAGE_PREFIX = "docmind_risk_criteria:";

type StorageLike = Pick<Storage, "getItem" | "setItem">;

function browserStorage(): StorageLike | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null;
  }
}

/**
 * The criteria last used in this organization, kept per organization in the browser. Unknown
 * categories (the catalog changed) are dropped; nothing valid saved returns `null`.
 */
export function loadCriteria(
  orgId: string,
  allCategories: string[],
  storage: StorageLike | null = browserStorage(),
): RiskCriteria | null {
  if (!storage || !orgId) return null;
  try {
    const raw = storage.getItem(STORAGE_PREFIX + orgId);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as { categories?: unknown; minSeverity?: unknown };
    const categories = Array.isArray(parsed.categories)
      ? parsed.categories.filter((c): c is string => typeof c === "string" && allCategories.includes(c))
      : [];
    if (!categories.length || !isSeverity(parsed.minSeverity)) return null;
    return { categories, minSeverity: parsed.minSeverity };
  } catch {
    return null;
  }
}

export function saveCriteria(
  orgId: string,
  criteria: RiskCriteria,
  storage: StorageLike | null = browserStorage(),
): void {
  if (!storage || !orgId) return;
  try {
    storage.setItem(STORAGE_PREFIX + orgId, JSON.stringify(criteria));
  } catch {
    // storage full or disabled: the criteria simply are not remembered
  }
}
