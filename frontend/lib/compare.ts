// Types and pure helpers for the clause comparison shown on /intelligence (DocuMind 2.0, M1).
// The shapes mirror the `clause_comparison` and `severity_summary` fields of
// POST /api/v1/documents/compare. Every text here is literal document text: React escapes it.

export type Severity = "alta" | "media" | "baja";
export type ClauseStatus = "igual" | "modificada" | "agregada" | "eliminada";
export type DiffOp = { op: "equal" | "delete" | "insert"; text: string };

export type ClauseSide = {
  index: number;
  heading: string | null;
  page: number;
  page_end: number;
  text: string;
  text_truncated: boolean;
};

export type ValueChange = { kind: string; label: string; old: string[]; new: string[] };

export type ClauseItem = {
  status: ClauseStatus;
  severity: Severity | null;
  reasons: string[];
  label: string;
  key: string | null;
  similarity: number;
  base: ClauseSide | null;
  compared: ClauseSide | null;
  word_diff: DiffOp[];
  value_changes: ValueChange[];
};

export type Counts = {
  by_status: Record<ClauseStatus, number>;
  by_severity: Record<Severity, number>;
};

export type ClauseComparison = {
  base_document_id: string;
  base_filename: string;
  document_id: string;
  filename: string;
  summary: Counts & { differences: number };
  clauses: ClauseItem[];
  // Present since the alignment budget: true when the documents were too long to align every clause.
  alignment?: { truncated: boolean; similarity_checks: number; note: string | null };
};

export type ClauseReport = {
  base_document_id: string | null;
  comparisons: ClauseComparison[];
  summary: Counts;
  severity_rules?: Record<Severity, string>;
  alignment_truncated?: boolean;
};

export type SeveritySummary = Record<Severity, number>;

export const SEVERITY_ORDER: Severity[] = ["alta", "media", "baja"];

export const SEVERITY_LABEL: Record<Severity, string> = { alta: "Alta", media: "Media", baja: "Baja" };

export const STATUS_LABEL: Record<ClauseStatus, string> = {
  igual: "Igual",
  modificada: "Modificada",
  agregada: "Agregada",
  eliminada: "Eliminada",
};

export type ExportFormat = "docx" | "pdf";

export const EXPORT_FORMATS: { format: ExportFormat; label: string }[] = [
  { format: "docx", label: "Descargar DOCX" },
  { format: "pdf", label: "Descargar PDF" },
];

export function severityTone(severity: Severity | null): "danger" | "warn" | "neutral" {
  if (severity === "alta") return "danger";
  if (severity === "media") return "warn";
  return "neutral";
}

export function pageLabel(side: ClauseSide | null): string {
  if (!side) return "—";
  return side.page === side.page_end ? `pág. ${side.page}` : `págs. ${side.page}-${side.page_end}`;
}

export type SeverityFilter = Severity | "todas";

/** Differences only (equal clauses are counted, not listed), highest severity first, stable otherwise. */
export function visibleClauses(items: ClauseItem[], filter: SeverityFilter): ClauseItem[] {
  const rank = (s: Severity | null) => (s ? SEVERITY_ORDER.indexOf(s) : SEVERITY_ORDER.length);
  return items
    .map((item, position) => ({ item, position }))
    .filter(({ item }) => item.status !== "igual" && (filter === "todas" || item.severity === filter))
    .sort((a, b) => rank(a.item.severity) - rank(b.item.severity) || a.position - b.position)
    .map(({ item }) => item);
}

/** The base side's words (equal + deleted) and the compared side's words (equal + inserted). */
export function splitDiff(ops: DiffOp[]): { before: DiffOp[]; after: DiffOp[] } {
  return {
    before: ops.filter((op) => op.op !== "insert"),
    after: ops.filter((op) => op.op !== "delete"),
  };
}

export function exportPath(orgId: string, format: ExportFormat): string {
  return `/api/v1/documents/compare?organization_id=${encodeURIComponent(orgId)}&format=${format}`;
}

export function exportFilename(format: ExportFormat): string {
  return `comparacion-documind.${format}`;
}
