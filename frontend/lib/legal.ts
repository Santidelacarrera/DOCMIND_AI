// Types and pure helpers for /legal (DocuMind 2.0, M20 Jurídico Chile). The shapes mirror
// GET /api/v1/legal/cl/projects/{id}/case and GET /api/v1/legal/cl/deadlines. Every snippet is
// literal document text: React escapes it, and nothing here interprets it.

export type Source = {
  document_id: string;
  filename: string;
  page: number;
  snippet: string;
  context: string;
  origin: "page_text" | "extraction_field";
};

export type CaseNumber = { kind: "rol" | "rit" | "ruc"; value: string; normalized: string; document_count: number; sources: Source[] };
export type Court = { kind: string; name: string; number: number | null; city: string | null; document_count: number; sources: Source[] };
export type Party = { role: string; side: "activa" | "pasiva"; name: string; source: string; document_count: number; sources: Source[] };
export type Subject = { kind: "materia" | "procedimiento"; value: string; document_count: number; sources: Source[] };
export type Conflict = { kind: string; message: string; values: { normalized: string; sources: Source[] }[] };

export type CaseData = {
  project_id: string;
  project_name: string | null;
  documents_analyzed: number;
  documents_truncated: boolean;
  text_truncated: boolean;
  identifiers: { rol: CaseNumber | null; rit: CaseNumber | null; ruc: CaseNumber | null };
  case_numbers: CaseNumber[];
  conflicts: Conflict[];
  courts: Court[];
  parties: Party[];
  subjects: Subject[];
  needs_human_review: boolean;
  disclaimer: string;
};

export type DeadlineStatus = "calculado" | "sin_fecha_base" | "no_calculable";

export type Deadline = {
  phrase: string;
  days: number;
  day_type: "habiles" | "corridos";
  rule: string;
  base_date: string | null;
  base_kind: "notificacion" | "resolucion" | null;
  due_date: string | null;
  days_remaining: number | null;
  status: DeadlineStatus;
  reason: string | null;
  warnings: string[];
  page: number;
  snippet: string;
  context: string;
  document_id: string;
  filename: string;
  project_id: string;
  project_name: string | null;
};

export type DeadlineList = {
  as_of: string;
  items: Deadline[];
  documents_truncated: boolean;
  text_truncated: boolean;
  items_truncated: boolean;
  disclaimer: string;
};

export const ROLE_LABEL: Record<string, string> = {
  demandante: "Demandante",
  demandada: "Demandada",
  demandado: "Demandado",
  recurrente: "Recurrente",
  recurrido: "Recurrido",
  recurrida: "Recurrida",
  querellante: "Querellante",
  querellado: "Querellado",
  querellada: "Querellada",
  denunciante: "Denunciante",
  denunciado: "Denunciado",
  denunciada: "Denunciada",
  ejecutante: "Ejecutante",
  ejecutado: "Ejecutado",
  ejecutada: "Ejecutada",
  solicitante: "Solicitante",
  requirente: "Requirente",
  requerido: "Requerido",
  requerida: "Requerida",
  imputado: "Imputado",
  imputada: "Imputada",
  parte_activa_caratula: "Parte activa, según la carátula",
  parte_pasiva_caratula: "Parte pasiva, según la carátula",
};

export const RULE_LABEL: Record<string, string> = {
  cpc_art_66: "Días hábiles (art. 66 CPC)",
  dias_corridos_segun_texto: "Días corridos (según el texto)",
  cpp_art_14: "Días corridos (art. 14 CPP)",
};

export function roleLabel(role: string): string {
  return ROLE_LABEL[role] ?? role;
}

export function ruleLabel(rule: string): string {
  return RULE_LABEL[rule] ?? rule;
}

/** Link to the cited page of the document viewer. */
export function sourceHref(source: { document_id: string; page: number }): string {
  return `/documents/${encodeURIComponent(source.document_id)}?page=${Math.max(1, Math.trunc(source.page))}`;
}

export function deadlinesPath(
  orgId: string,
  options: { projectId?: string; dateFrom?: string; dateTo?: string; format?: "json" | "csv" | "xlsx" } = {},
): string {
  const params = new URLSearchParams({ organization_id: orgId });
  if (options.projectId) params.set("project_id", options.projectId);
  if (options.dateFrom) params.set("date_from", options.dateFrom);
  if (options.dateTo) params.set("date_to", options.dateTo);
  if (options.format && options.format !== "json") params.set("format", options.format);
  return `/api/v1/legal/cl/deadlines?${params.toString()}`;
}

export function casePath(orgId: string, projectId: string): string {
  return `/api/v1/legal/cl/projects/${encodeURIComponent(projectId)}/case?organization_id=${encodeURIComponent(orgId)}`;
}

/** "Vence hoy", "Vence en 3 días", "Venció hace 2 días", or that there is no date to count from. */
export function remainingLabel(item: Pick<Deadline, "status" | "days_remaining">): string {
  if (item.status === "sin_fecha_base") return "Falta la fecha de partida";
  if (item.status === "no_calculable" || item.days_remaining === null) return "No se pudo calcular";
  const days = item.days_remaining;
  if (days === 0) return "Vence hoy";
  if (days > 0) return days === 1 ? "Vence mañana" : `Vence en ${days} días`;
  return days === -1 ? "Venció ayer" : `Venció hace ${-days} días`;
}

/** Red once it is past, the highlighter for the last three days; a deadline further away is plain text. */
export function remainingTone(item: Pick<Deadline, "status" | "days_remaining">): "warn" | "danger" | "neutral" {
  if (item.status !== "calculado" || item.days_remaining === null) return "neutral";
  if (item.days_remaining < 0) return "danger";
  if (item.days_remaining <= 3) return "warn";
  return "neutral";
}

export type DeadlineGroups = { coming: Deadline[]; past: Deadline[]; undated: Deadline[] };

/** What is still to come, what is already past and what has no due date; each keeps the API's order. */
export function groupDeadlines(items: Deadline[]): DeadlineGroups {
  const groups: DeadlineGroups = { coming: [], past: [], undated: [] };
  for (const item of items) {
    if (item.status !== "calculado" || item.days_remaining === null) groups.undated.push(item);
    else if (item.days_remaining < 0) groups.past.push(item);
    else groups.coming.push(item);
  }
  return groups;
}
