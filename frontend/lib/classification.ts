// Types and pure helpers for /classification (DocuMind 2.0, M3: clasificación configurable por empresa).
// The shapes mirror /api/v1/classification/*. Keywords and file names are document or user text:
// React escapes them; nothing here builds HTML.

export type CategorySource = "builtin" | "org_rule" | "manual";

export type ClassificationRule = {
  id: string;
  category: string;
  label: string;
  keywords: string[];
  min_hits: number;
  priority: number;
  active: boolean;
  created_at: string;
  updated_at: string;
};

export type RuleLimits = {
  max_rules: number;
  max_keywords: number;
  max_keyword_chars: number;
  min_hits: [number, number];
  priority: [number, number];
};

export type RulesResponse = {
  rules: ClassificationRule[];
  builtin_categories: string[];
  limits: RuleLimits;
};

export type RuleDraft = {
  category: string;
  label: string;
  keywordsText: string;
  min_hits: number;
  priority: number;
  active: boolean;
};

export type Candidate = {
  category: string;
  label: string;
  hits: number;
  min_hits: number;
  priority: number;
  matched_keywords: string[];
};

export type ClassificationResult = {
  category: string;
  source: CategorySource;
  needs_review: boolean;
  tags: string[];
  matched_keywords: string[];
  candidates: Candidate[];
  reason: "org_rule" | "tie" | "builtin" | "no_match" | string;
};

export type TestResponse = {
  document_id: string;
  filename: string;
  current: { category: string | null; source: CategorySource | null; needs_review: boolean };
  result: ClassificationResult;
  proposed_rule: {
    category: string;
    hits: number;
    min_hits: number;
    matched_keywords: string[];
    reaches_min_hits: boolean;
    wins: boolean;
  } | null;
  pages_looked_at: number;
  manual_kept: boolean;
};

export type ReviewItem = {
  document_id: string;
  filename: string;
  project_id: string;
  category: string | null;
  category_source: CategorySource | null;
  tags: string[];
  created_at: string;
};

export type ReviewPage = {
  items: ReviewItem[];
  total: number;
  limit: number;
  offset: number;
  next_offset: number | null;
};

export type ReclassifyResponse = {
  processed: number;
  changed: number;
  needs_review: number;
  skipped_unprocessed: number;
  skipped_unknown_source: number;
  skipped_approval_flow: number;
  has_more: boolean;
  next_offset: number | null;
  limit: number;
};

export const EMPTY_DRAFT: RuleDraft = {
  category: "",
  label: "",
  keywordsText: "",
  min_hits: 1,
  priority: 0,
  active: true,
};

export const CATEGORY_PATTERN = /^[a-z0-9_-]{1,64}$/;

const SOURCE_LABELS: Record<CategorySource, string> = {
  builtin: "Reglas base",
  org_rule: "Regla de la empresa",
  manual: "Asignada manualmente",
};

export function sourceLabel(source: string | null | undefined): string {
  if (!source) return "Sin origen registrado";
  return SOURCE_LABELS[source as CategorySource] ?? source;
}

const REASON_LABELS: Record<string, string> = {
  org_rule: "Lo decidió una de tus reglas.",
  tie: "Empataron tus dos mejores reglas: queda para revisión.",
  builtin: "Ninguna de tus reglas encontró suficientes palabras, así que decidieron las reglas que trae DocuMind.",
  no_match: "Ninguna regla encontró sus palabras: queda para revisión.",
};

export function reasonLabel(reason: string): string {
  return REASON_LABELS[reason] ?? reason;
}

/** Keywords as the API will store them: one per line or comma, trimmed, lowercase, without repeats. */
export function parseKeywords(text: string): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const raw of text.split(/[\n,]/)) {
    const keyword = raw.split(/\s+/).filter(Boolean).join(" ").toLowerCase();
    if (keyword && !seen.has(keyword)) {
      seen.add(keyword);
      out.push(keyword);
    }
  }
  return out;
}

export function draftFromRule(rule: ClassificationRule): RuleDraft {
  return {
    category: rule.category,
    label: rule.label,
    keywordsText: rule.keywords.join("\n"),
    min_hits: rule.min_hits,
    priority: rule.priority,
    active: rule.active,
  };
}

export function draftToBody(draft: RuleDraft) {
  return {
    category: draft.category.trim().toLowerCase(),
    label: draft.label.trim(),
    keywords: parseKeywords(draft.keywordsText),
    min_hits: draft.min_hits,
    priority: draft.priority,
    active: draft.active,
  };
}

/** Client-side check before saving (the API validates again and has the last word). */
export function draftProblems(draft: RuleDraft, limits?: RuleLimits): string[] {
  const problems: string[] = [];
  const body = draftToBody(draft);
  const maxKeywords = limits?.max_keywords ?? 50;
  const maxChars = limits?.max_keyword_chars ?? 80;
  const [minLo, minHi] = limits?.min_hits ?? [1, 20];
  const [prioLo, prioHi] = limits?.priority ?? [-100, 100];
  if (!CATEGORY_PATTERN.test(body.category)) {
    problems.push("El código del tipo va en minúsculas, sin espacios ni tildes, con hasta 64 letras, números, «_» o «-».");
  }
  if (!body.label || body.label.length > 120) problems.push("Ponle un nombre del tipo, de hasta 120 letras.");
  if (body.keywords.length < 1 || body.keywords.length > maxKeywords) {
    problems.push(`Escribe entre 1 y ${maxKeywords} palabras o frases.`);
  }
  if (body.keywords.some((k) => k.length > maxChars)) {
    problems.push(`Cada palabra o frase puede tener hasta ${maxChars} letras.`);
  }
  if (!Number.isInteger(body.min_hits) || body.min_hits < minLo || body.min_hits > minHi) {
    problems.push(`El mínimo de palabras que deben aparecer va de ${minLo} a ${minHi}.`);
  } else if (body.min_hits > body.keywords.length) {
    problems.push("Pides que aparezcan más palabras de las que escribiste.");
  }
  if (!Number.isInteger(body.priority) || body.priority < prioLo || body.priority > prioHi) {
    problems.push(`La prioridad va de ${prioLo} a ${prioHi}.`);
  }
  return problems;
}

const ERROR_LABELS: Record<string, string> = {
  CLASSIFICATION_CATEGORY_INVALID: "El código del tipo no sirve: usa minúsculas, números, «_» o «-», sin espacios.",
  CLASSIFICATION_LABEL_INVALID: "El nombre del tipo no sirve: escribe otro.",
  CLASSIFICATION_KEYWORDS_INVALID: "Hay demasiadas palabras, o ninguna.",
  CLASSIFICATION_KEYWORD_INVALID: "Una de las palabras está vacía, es demasiado larga o tiene símbolos que no se aceptan.",
  CLASSIFICATION_KEYWORD_DUPLICATE: "Hay palabras repetidas.",
  CLASSIFICATION_MIN_HITS_INVALID: "El mínimo de palabras que deben aparecer no sirve: prueba con un número más bajo.",
  CLASSIFICATION_MIN_HITS_ABOVE_KEYWORDS: "Pides que aparezcan más palabras de las que escribiste.",
  CLASSIFICATION_PRIORITY_INVALID: "La prioridad no sirve: usa un número de -100 a 100.",
  CLASSIFICATION_RULE_EXISTS: "Ya existe una regla para ese tipo.",
  CLASSIFICATION_RULE_LIMIT: "Ya tienes el máximo de reglas: borra alguna antes de crear otra.",
  CLASSIFICATION_RULE_NOT_FOUND: "La regla ya no existe.",
  DOCUMENT_NOT_FOUND: "El documento no existe o no tienes acceso.",
  PROJECT_NOT_FOUND: "El proyecto no existe o no tienes acceso.",
  PROJECT_WRITE_DENIED: "En ese proyecto solo puedes leer. Pide acceso para cambiar documentos.",
  FORBIDDEN: "Solo un administrador puede hacer esto.",
  APPROVAL_WORKFLOW_REQUIRED:
    "Este documento está en un flujo de aprobación (o todavía no tiene tipo y en su proyecto hay flujos según el tipo): solo un administrador puede poner, cambiar o confirmar su tipo.",
};

/** A readable message for an API error body ({detail: "CODE"} or a validation list). */
export function errorMessage(status: number, body: unknown, fallback: string): string {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return ERROR_LABELS[detail] ?? `${fallback} (${detail})`;
  if (status === 403) return ERROR_LABELS.FORBIDDEN;
  if (status === 422) return "Hay un dato que no sirve: revísalo y prueba de nuevo.";
  if (status === 429) return "Son muchos intentos seguidos. Espera un momento y prueba de nuevo.";
  return fallback;
}
