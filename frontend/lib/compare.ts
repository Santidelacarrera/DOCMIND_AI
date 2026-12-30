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

export type ExportFormat = "docx" | "pdf";

export const EXPORT_FORMATS: { format: ExportFormat; label: string }[] = [
  { format: "docx", label: "Descargar Word" },
  { format: "pdf", label: "Descargar PDF" },
];

/** Only what changes money, dates or obligations gets the highlighter; the rest is plain text. */
export function severityTone(severity: Severity | null): "warn" | "neutral" {
  return severity === "alta" ? "warn" : "neutral";
}

const MASCULINE = new Set(["monto", "porcentaje", "plazo", "rut"]);

/** What changed in a clause, in words: "Cambia el monto: $ 450.000 en la base, $ 500.000 en el otro." */
export function changeSentence(change: ValueChange): string {
  const [the, a] = MASCULINE.has(change.kind) ? ["el", "un"] : ["la", "una"];
  const before = change.old.join(", ");
  const after = change.new.join(", ");
  if (before && after) return `Cambia ${the} ${change.label}: ${before} en la base, ${after} en el otro.`;
  if (after) return `Aparece ${a} ${change.label} que la base no tiene: ${after}.`;
  return `Falta ${a} ${change.label} que la base sí tiene: ${before}.`;
}

/** The reasons of a difference: from the values that changed when there are any, else as the API words them. */
export function clauseReasons(item: Pick<ClauseItem, "value_changes" | "reasons">): string[] {
  if (item.value_changes.length > 0) return item.value_changes.map(changeSentence);
  return item.reasons.map((reason) => (/[.!?…]$/.test(reason) ? reason : `${reason}.`));
}

/**
 * What the two sheets cannot show by themselves: a clause that changed without a highlighted word, or
 * one cut short, where the change may be in the part left out. Otherwise the highlighter already says it.
 */
export function unseenReasons(
  item: Pick<ClauseItem, "status" | "word_diff" | "base" | "compared" | "value_changes" | "reasons">,
): string[] {
  if (item.status !== "modificada") return [];
  const highlighted = item.word_diff.some((op) => op.op !== "equal");
  const cut = Boolean(item.base?.text_truncated || item.compared?.text_truncated);
  return highlighted && !cut ? [] : clauseReasons(item);
}

export function pageLabel(side: ClauseSide | null): string {
  if (!side) return "";
  return side.page === side.page_end ? `Página ${side.page}` : `Páginas ${side.page} a ${side.page_end}`;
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

const ERROR_MESSAGES: Record<string, string> = {
  COMPARE_NEEDS_TWO_DOCUMENTS: "Elige al menos dos documentos distintos.",
  DOCUMENT_NOT_FOUND: "Uno de los documentos ya no existe o no tienes acceso a él. Recarga la lista.",
  RATE_LIMITED: "Hiciste muchas comparaciones seguidas. Espera un minuto y prueba de nuevo.",
  PLAN_FEATURE_NOT_INCLUDED: "Tu plan no incluye la comparación de documentos. Revisa los planes en Facturación.",
};

/** The API error in words; a code nobody translated goes at the end, in parentheses. */
export function compareErrorMessage(detail: unknown, fallback: string): string {
  if (typeof detail !== "string" || !detail) return fallback;
  if (Object.hasOwn(ERROR_MESSAGES, detail)) return ERROR_MESSAGES[detail];
  return `${fallback} (${detail})`;
}

const bare = (word: string) => word.toLowerCase().replace(/^[^\p{L}\p{N}$%]+|[^\p{L}\p{N}$%]+$/gu, "");

/** A sentence cut in runs, `other: true` for the words that the other sentence does not have. */
export function wordsApart(text: string, against: string): Array<{ text: string; other: boolean }> {
  const known = new Set(against.split(/\s+/).map(bare));
  const runs: Array<{ text: string; other: boolean }> = [];
  for (const word of text.split(/\s+/).filter(Boolean)) {
    const key = bare(word);
    const other = key !== "" && !known.has(key);
    const last = runs.at(-1);
    if (last && last.other === other) last.text += ` ${word}`;
    else runs.push({ text: word, other });
  }
  return runs;
}

export function exportPath(orgId: string, format: ExportFormat): string {
  return `/api/v1/documents/compare?organization_id=${encodeURIComponent(orgId)}&format=${format}`;
}

export function exportFilename(format: ExportFormat): string {
  return `comparacion-documind.${format}`;
}
