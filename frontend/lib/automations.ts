/** Automatizaciones por eventos (M18): tipos, textos y armado de reglas para /automations. */

export type AutomationEvent =
  | "document.processed"
  | "document.failed"
  | "extraction.corrected"
  | "classification.changed"
  | "approval.completed";

export type ConditionType = "category" | "project" | "field" | "low_confidence" | "approval_outcome";
export type ActionType = "add_tag" | "set_category" | "request_approval" | "send_webhook";

export type AutomationRule = {
  id: string;
  name: string;
  event: AutomationEvent;
  conditions: Record<string, unknown>[];
  actions: Record<string, unknown>[];
  project_id: string | null;
  active: boolean;
  created_at: string | null;
  updated_at: string | null;
};

export type RulesResponse = {
  items: AutomationRule[];
  limits: { active_rules: number; rules: number; actions_per_rule: number; conditions_per_rule: number };
};

export type AutomationRun = {
  id: string;
  rule_id: string;
  rule_name: string;
  document_id: string | null;
  filename: string;
  event: AutomationEvent;
  status: "ok" | "skipped" | "failed";
  detail: string | null;
  created_at: string | null;
};

export type RunsPage = { items: AutomationRun[]; total: number; limit: number; offset: number; next_offset: number | null };

export type DryRun = {
  in_scope: boolean;
  would_run: boolean;
  conditions: { index: number; type: ConditionType; matched: boolean; reason: string }[];
  actions: Record<string, unknown>[];
};

export const EVENT_LABELS: Record<AutomationEvent, string> = {
  "document.processed": "Documento procesado",
  "document.failed": "Procesamiento fallido",
  "extraction.corrected": "Campo corregido por una persona",
  "classification.changed": "Categoría cambiada por una persona",
  "approval.completed": "Aprobación cerrada (aprobada o rechazada)",
};
export const EVENTS = Object.keys(EVENT_LABELS) as AutomationEvent[];

export const CONDITION_LABELS: Record<ConditionType, string> = {
  category: "Categoría del documento",
  project: "Proyecto",
  field: "Campo extraído",
  low_confidence: "Confianza baja en la extracción",
  approval_outcome: "Resultado de la aprobación",
};

export const ACTION_LABELS: Record<ActionType, string> = {
  add_tag: "Agregar etiqueta",
  set_category: "Asignar categoría",
  request_approval: "Abrir solicitud de aprobación",
  send_webhook: "Enviar a un webhook registrado",
};
export const ACTION_TYPES = Object.keys(ACTION_LABELS) as ActionType[];

export const STATUS_LABELS: Record<AutomationRun["status"], string> = {
  ok: "Ejecutada",
  skipped: "Omitida",
  failed: "Con error",
};

export const OP_LABELS: Record<string, string> = {
  eq: "igual a",
  ne: "distinto de",
  gt: "mayor que",
  gte: "mayor o igual a",
  lt: "menor que",
  lte: "menor o igual a",
};

/** Condiciones que tienen sentido para un evento (el resultado de aprobación solo en approval.completed). */
export function conditionTypesFor(event: AutomationEvent): ConditionType[] {
  const all = Object.keys(CONDITION_LABELS) as ConditionType[];
  return event === "approval.completed" ? all : all.filter((t) => t !== "approval_outcome");
}

export type ConditionRow = {
  type: ConditionType;
  equals: string;
  projectId: string;
  field: string;
  op: string;
  valueKind: "number" | "date" | "text";
  value: string;
  threshold: string;
  minFields: string;
};

export type ActionRow = { type: ActionType; tag: string; category: string; workflowId: string; webhookId: string };

export function emptyCondition(type: ConditionType = "category"): ConditionRow {
  return {
    type,
    equals: type === "approval_outcome" ? "approved" : "",
    projectId: "",
    field: "",
    op: "eq",
    valueKind: "number",
    value: "",
    threshold: "",
    minFields: "1",
  };
}

export function emptyAction(type: ActionType = "add_tag"): ActionRow {
  return { type, tag: "", category: "", workflowId: "", webhookId: "" };
}

const CATEGORY = /^[a-z0-9_-]{1,64}$/;
const TAG = /^[a-z0-9_ \-áéíóúñü]{1,40}$/;
const FIELD = /^[a-z0-9_. \-áéíóúñü]{1,64}$/;

function clean(value: string): string {
  return value.trim().toLowerCase().split(/\s+/).filter(Boolean).join(" ");
}

/** Un número escrito a la chilena ("1.500.000", "2500,5") o con punto decimal simple ("0.5"). */
export function parseNumberCL(raw: string): number | null {
  const text = raw.replace(/\$|\s/g, "");
  if (!text) return null;
  const chilean = /^-?\d{1,3}(\.\d{3})+(,\d+)?$/.test(text) || /^-?\d+,\d+$/.test(text);
  const normalized = chilean ? text.replace(/\./g, "").replace(",", ".") : text;
  if (!/^-?\d+(\.\d+)?$/.test(normalized)) return null;
  const value = Number(normalized);
  return Number.isFinite(value) ? value : null;
}

function buildCondition(row: ConditionRow, n: number): Record<string, unknown> | string {
  const where = `Condición ${n}`;
  if (row.type === "category") {
    const equals = clean(row.equals);
    return CATEGORY.test(equals) ? { type: "category", equals } : `${where}: categoría con letras, números, «_» o «-».`;
  }
  if (row.type === "project") {
    return row.projectId ? { type: "project", project_id: row.projectId } : `${where}: elige un proyecto.`;
  }
  if (row.type === "approval_outcome") {
    return row.equals === "approved" || row.equals === "rejected"
      ? { type: "approval_outcome", equals: row.equals }
      : `${where}: elige aprobada o rechazada.`;
  }
  if (row.type === "low_confidence") {
    const out: Record<string, unknown> = { type: "low_confidence" };
    if (row.threshold.trim()) {
      const threshold = Number(row.threshold.replace(",", "."));
      if (!Number.isFinite(threshold) || threshold <= 0 || threshold > 1) return `${where}: umbral entre 0 y 1.`;
      out.threshold = threshold;
    }
    const minFields = Number(row.minFields || "1");
    if (!Number.isInteger(minFields) || minFields < 1 || minFields > 50) return `${where}: campos entre 1 y 50.`;
    out.min_fields = minFields;
    return out;
  }
  const field = clean(row.field);
  if (!FIELD.test(field)) return `${where}: nombre de campo no válido.`;
  if (!OP_LABELS[row.op]) return `${where}: elige una comparación.`;
  if (row.valueKind === "number") {
    const number = parseNumberCL(row.value);
    return number === null ? `${where}: ingresa un número.` : { type: "field", field, op: row.op, number };
  }
  if (row.valueKind === "date") {
    return /^\d{4}-\d{2}-\d{2}$/.test(row.value)
      ? { type: "field", field, op: row.op, date: row.value }
      : `${where}: ingresa una fecha.`;
  }
  if (row.op !== "eq" && row.op !== "ne") return `${where}: un texto solo se compara con «igual a» o «distinto de».`;
  const text = row.value.trim();
  return text ? { type: "field", field, op: row.op, text: text.slice(0, 256) } : `${where}: ingresa el texto exacto.`;
}

function buildAction(row: ActionRow, n: number): Record<string, unknown> | string {
  const where = `Acción ${n}`;
  if (row.type === "add_tag") {
    const tag = clean(row.tag);
    return TAG.test(tag) ? { type: "add_tag", tag } : `${where}: etiqueta de 1 a 40 letras, números, «_» o «-».`;
  }
  if (row.type === "set_category") {
    const category = clean(row.category);
    return CATEGORY.test(category)
      ? { type: "set_category", category }
      : `${where}: categoría con letras, números, «_» o «-».`;
  }
  if (row.type === "request_approval") {
    return row.workflowId ? { type: "request_approval", workflow_id: row.workflowId } : { type: "request_approval" };
  }
  return row.webhookId ? { type: "send_webhook", webhook_id: row.webhookId } : `${where}: elige un webhook registrado.`;
}

/**
 * Las condiciones y acciones de una regla a partir del editor, o un mensaje de error en español.
 * El backend vuelve a validar todo; esto solo evita enviar algo que sabemos que será rechazado.
 */
export function buildRule(
  event: AutomationEvent,
  conditionRows: ConditionRow[],
  actionRows: ActionRow[],
): { conditions: Record<string, unknown>[]; actions: Record<string, unknown>[] } | { error: string } {
  if (actionRows.length === 0) return { error: "Agrega al menos una acción." };
  if (actionRows.length > 10) return { error: "Una regla tiene como máximo 10 acciones." };
  if (conditionRows.length > 10) return { error: "Una regla tiene como máximo 10 condiciones." };
  const conditions: Record<string, unknown>[] = [];
  for (const [i, row] of conditionRows.entries()) {
    if (row.type === "approval_outcome" && event !== "approval.completed") {
      return { error: `Condición ${i + 1}: el resultado de aprobación solo aplica a «${EVENT_LABELS["approval.completed"]}».` };
    }
    const built = buildCondition(row, i + 1);
    if (typeof built === "string") return { error: built };
    conditions.push(built);
  }
  const actions: Record<string, unknown>[] = [];
  for (const [i, row] of actionRows.entries()) {
    const built = buildAction(row, i + 1);
    if (typeof built === "string") return { error: built };
    actions.push(built);
  }
  return { conditions, actions };
}

/** Una línea legible para una condición guardada. */
export function describeCondition(cond: Record<string, unknown>, projectName: (id: string) => string): string {
  const type = String(cond.type) as ConditionType;
  if (type === "category") return `categoría = ${String(cond.equals)}`;
  if (type === "project") return `proyecto = ${projectName(String(cond.project_id))}`;
  if (type === "approval_outcome") return cond.equals === "approved" ? "aprobación aprobada" : "aprobación rechazada";
  if (type === "low_confidence") {
    const threshold = cond.threshold !== undefined ? ` bajo ${String(cond.threshold)}` : "";
    return `al menos ${String(cond.min_fields ?? 1)} campo(s) con confianza${threshold}`;
  }
  if (type === "field") {
    const value = cond.number ?? cond.date ?? (cond.text !== undefined ? `«${String(cond.text)}»` : "");
    return `${String(cond.field)} ${OP_LABELS[String(cond.op)] ?? String(cond.op)} ${String(value)}`;
  }
  return type;
}

/** Una línea legible para una acción guardada (los ids se traducen a nombres cuando se conocen). */
export function describeAction(action: Record<string, unknown>, names: { workflow: (id: string) => string; webhook: (id: string) => string }): string {
  const type = String(action.type) as ActionType;
  if (type === "add_tag") return `etiqueta «${String(action.tag)}»`;
  if (type === "set_category") return `categoría «${String(action.category)}»`;
  if (type === "request_approval") {
    return action.workflow_id ? `aprobación con «${names.workflow(String(action.workflow_id))}»` : "aprobación con el flujo que aplique";
  }
  if (type === "send_webhook") return `webhook ${names.webhook(String(action.webhook_id))}`;
  return type;
}

export function runsPath(
  orgId: string,
  opts: { ruleId?: string; status?: string; limit?: number; offset?: number } = {},
): string {
  const params = new URLSearchParams({ organization_id: orgId });
  if (opts.ruleId) params.set("rule_id", opts.ruleId);
  if (opts.status) params.set("status", opts.status);
  params.set("limit", String(opts.limit ?? 20));
  params.set("offset", String(opts.offset ?? 0));
  return `/api/v1/automations/runs?${params.toString()}`;
}

export function apiErrorMessage(detail: unknown, fallback: string): string {
  const code =
    typeof detail === "string"
      ? detail
      : detail && typeof detail === "object" && "code" in detail
        ? String((detail as { code: unknown }).code)
        : "";
  const known: Record<string, string> = {
    AUTOMATION_RULE_INVALID: "La regla no es válida: revisa las condiciones y acciones.",
    AUTOMATION_REFERENCE_INVALID: "La regla nombra un flujo o webhook que no existe en la organización.",
    AUTOMATION_RULE_LIMIT: "La organización ya tiene el máximo de reglas de automatización.",
    AUTOMATION_ACTIVE_LIMIT: "La organización ya tiene 20 reglas activas: pausa una antes de activar otra.",
    AUTOMATION_RULE_NOT_FOUND: "La regla ya no existe.",
    DOCUMENT_NOT_FOUND: "No encontramos ese documento o no tienes acceso a él.",
    PROJECT_NOT_FOUND: "No encontramos ese proyecto o no tienes acceso a él.",
    FORBIDDEN: "Solo un administrador puede hacer esto.",
    PLAN_FEATURE_NOT_INCLUDED: "Tu plan no incluye los webhooks: quita esa acción o revisa los planes en Facturación.",
  };
  return known[code] ?? fallback;
}
