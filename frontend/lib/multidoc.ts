/** Chat multidocumento (M6): tipos, textos y armado de la consulta a POST /api/v1/ask/multidoc. */

export type MultiDocMode = "answer" | "compare" | "contradictions" | "obligations";
export type ScopeKind = "organization" | "project" | "documents" | "tag" | "category";

export const MAX_SCOPE_DOCUMENTS = 25;

export const MODE_OPTIONS: ReadonlyArray<{ value: MultiDocMode; label: string; hint: string }> = [
  { value: "answer", label: "Respuesta", hint: "Una respuesta con citas sobre todo el alcance." },
  { value: "compare", label: "Comparar", hint: "La respuesta de cada documento, lado a lado." },
  {
    value: "contradictions",
    label: "Contradicciones",
    hint: "Afirmaciones que difieren entre documentos, con la cita de cada lado.",
  },
  { value: "obligations", label: "Obligaciones", hint: "Obligaciones, plazos y responsables por documento." },
];

export const SCOPE_OPTIONS: ReadonlyArray<{ value: ScopeKind; label: string }> = [
  { value: "organization", label: "Todos mis proyectos" },
  { value: "project", label: "Un proyecto" },
  { value: "documents", label: "Documentos elegidos" },
  { value: "tag", label: "Etiqueta" },
  { value: "category", label: "Categoría" },
];

export type Citation = {
  document_id: string;
  document: string;
  page: number;
  page_basis?: string;
  label?: string;
  chunk_index?: number | null;
  excerpt: string;
};

export type ScopeState = {
  kind: ScopeKind;
  projectId: string;
  documentIds: string[];
  tag: string;
  category: string;
};

export type MultiDocRequest = {
  question: string;
  mode: MultiDocMode;
  top_k: number;
  project_id?: string;
  document_ids?: string[];
  tag?: string;
  category?: string;
};

export type CompareColumn = {
  document_id: string;
  document: string;
  abstained: boolean;
  answer: string;
  citations: Citation[];
};

export type ObligationItem = {
  text: string;
  deadline: string | null;
  responsible: string | null;
  method: string;
  citation: Citation;
};

export type DocumentObligations = {
  document_id: string;
  document: string;
  abstained: boolean;
  items: ObligationItem[];
};

export type ContradictionPair = {
  kind: string;
  method: string;
  needs_human_review: boolean;
  sides: Array<{ claim: string; citation: Citation }>;
};

export type MultiDocResponse = {
  mode: MultiDocMode;
  answer_mode: string;
  abstained: boolean;
  message?: string | null;
  findings?: number;
  dropped_claims?: number;
  suspicious_passages?: number;
  scope: {
    type: ScopeKind;
    project_id: string | null;
    documents: Array<{ id: string; filename: string; project_id: string; indexed: boolean }>;
  };
  result?: { answer: string; abstained: boolean; citations: Citation[] };
  columns?: CompareColumn[];
  obligations?: DocumentObligations[];
  contradictions?: ContradictionPair[];
};

const ERROR_MESSAGES: Record<string, string> = {
  SCOPE_REQUIRED: "Elige un alcance: este modo necesita un proyecto, documentos, una etiqueta o una categoría.",
  SCOPE_EMPTY: "No hay documentos en el alcance elegido.",
  SCOPE_TOO_LARGE: `El alcance tiene más de ${MAX_SCOPE_DOCUMENTS} documentos. Acótalo con una etiqueta o elige documentos.`,
  MULTIDOC_NEEDS_TWO_DOCUMENTS: "Este modo compara documentos: elige al menos dos.",
  DOCUMENT_NOT_FOUND: "Uno de los documentos no existe o no tienes acceso a él.",
  PROJECT_NOT_FOUND: "El proyecto no existe o no tienes acceso a él.",
  VECTOR_INDEX_DISABLED: "La búsqueda en documentos no está habilitada en este entorno.",
  VECTOR_INDEX_UNAVAILABLE: "La búsqueda en documentos no está disponible en este momento. Reintenta en unos minutos.",
  LLM_UNAVAILABLE: "El modelo de lenguaje no está disponible en este momento. Reintenta en unos minutos.",
  QUOTA_EXCEEDED: "Se alcanzó el límite de consultas del plan.",
  PLAN_FEATURE_NOT_INCLUDED: "Tu plan no incluye la comparación de documentos. Revisa los planes en Facturación.",
};

/** Mensaje en español para un código de error del backend (o un texto genérico). */
export function errorMessage(detail: unknown): string {
  if (typeof detail === "string" && ERROR_MESSAGES[detail]) return ERROR_MESSAGES[detail];
  return "No se pudo ejecutar la consulta.";
}

/** Por qué no se puede enviar todavía la consulta (null si se puede). Refleja las reglas del backend. */
export function validateRequest(question: string, mode: MultiDocMode, scope: ScopeState): string | null {
  if (question.trim().length < 3) return "Escribe una pregunta de al menos 3 caracteres.";
  if (question.trim().length > 500) return "La pregunta no puede superar los 500 caracteres.";
  if (scope.kind === "organization" && mode !== "answer") return ERROR_MESSAGES.SCOPE_REQUIRED;
  if (scope.kind === "project" && !scope.projectId) return "Elige un proyecto.";
  if (scope.kind === "tag" && !scope.tag.trim()) return "Escribe una etiqueta.";
  if (scope.kind === "category" && !scope.category.trim()) return "Elige una categoría.";
  if (scope.kind === "documents") {
    const unique = new Set(scope.documentIds);
    if (unique.size === 0) return "Elige al menos un documento.";
    if (unique.size > MAX_SCOPE_DOCUMENTS) return `Puedes elegir hasta ${MAX_SCOPE_DOCUMENTS} documentos.`;
    if ((mode === "compare" || mode === "contradictions") && unique.size < 2) {
      return ERROR_MESSAGES.MULTIDOC_NEEDS_TWO_DOCUMENTS;
    }
  }
  return null;
}

/** Cuerpo de POST /api/v1/ask/multidoc para la pregunta, el modo y el alcance elegidos. */
export function buildRequest(question: string, mode: MultiDocMode, scope: ScopeState): MultiDocRequest {
  const body: MultiDocRequest = { question: question.trim(), mode, top_k: 4 };
  if (scope.kind === "project") body.project_id = scope.projectId;
  if (scope.kind === "documents") body.document_ids = Array.from(new Set(scope.documentIds));
  if (scope.kind === "tag") body.tag = scope.tag.trim().toLowerCase();
  if (scope.kind === "category") body.category = scope.category.trim().toLowerCase();
  return body;
}

/** Citas de POST /api/v1/ask, tal como las mostraba /ask antes del modo multidocumento. */
export type AskCitation = {
  document_id: string;
  document?: string;
  filename?: string;
  page?: number;
  page_number?: number;
  excerpt?: string;
  snippet?: string;
};

export type AskResponse = {
  answer: string;
  abstained: boolean;
  citations: AskCitation[];
  conflicts?: Array<{ topic: string; description: string }>;
};

/**
 * Modo respuesta sin alcance elegido: es la consulta de siempre a POST /api/v1/ask (mismo cuerpo,
 * misma vista). Solo los otros modos o un alcance elegido usan POST /api/v1/ask/multidoc.
 */
export function usesClassicAsk(mode: MultiDocMode, scope: Pick<ScopeState, "kind">): boolean {
  return mode === "answer" && scope.kind === "organization";
}

export type QueryTarget =
  | { endpoint: "ask"; path: "/api/v1/ask"; body: { question: string; top_k: number } }
  | { endpoint: "multidoc"; path: "/api/v1/ask/multidoc"; body: MultiDocRequest };

/** Endpoint y cuerpo de la consulta para la pregunta, el modo y el alcance elegidos. */
export function queryTarget(question: string, mode: MultiDocMode, scope: ScopeState): QueryTarget {
  if (usesClassicAsk(mode, scope)) {
    return { endpoint: "ask", path: "/api/v1/ask", body: { question: question.trim(), top_k: 6 } };
  }
  return { endpoint: "multidoc", path: "/api/v1/ask/multidoc", body: buildRequest(question, mode, scope) };
}

/** Mensaje de error de /api/v1/ask: el código traducido si se conoce, si no el detalle como venía. */
export function askErrorMessage(detail: unknown): string {
  if (typeof detail === "string" && detail) return ERROR_MESSAGES[detail] ?? detail;
  return "No se pudo ejecutar la consulta.";
}

/** Título del resultado: el modo respuesta conserva el de /ask. */
export function resultHeading(mode: MultiDocMode): string {
  if (mode === "answer") return "Respuesta fundamentada";
  return MODE_OPTIONS.find((m) => m.value === mode)?.label ?? "Resultado";
}

/** Enlace al documento citado, abierto en la página de la cita. */
export function citationHref(citation: Pick<Citation, "document_id" | "page">): string {
  const page = Number.isInteger(citation.page) && citation.page > 0 ? citation.page : 1;
  return `/documents/${encodeURIComponent(citation.document_id)}?page=${page}`;
}

export function citationLabel(citation: Pick<Citation, "document" | "page" | "page_basis">): string {
  const approx = citation.page_basis === "estimated" ? "~" : "";
  return `${citation.document || "Documento"}, p.${approx}${citation.page}`;
}

export function contradictionKindLabel(kind: string): string {
  if (kind === "value_mismatch") return "Fechas o cifras distintas";
  if (kind === "negation") return "Uno lo afirma, otro lo niega";
  return "Señalada por el modelo y verificada";
}

/** Alterna un documento en la selección, sin pasar del máximo. */
export function toggleDocument(selected: string[], id: string): string[] {
  if (selected.includes(id)) return selected.filter((x) => x !== id);
  if (selected.length >= MAX_SCOPE_DOCUMENTS) return selected;
  return [...selected, id];
}
