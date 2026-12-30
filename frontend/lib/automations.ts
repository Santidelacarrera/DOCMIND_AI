/** Automatizaciones por eventos (M18): tipos, textos y armado de reglas para /automations. */

import { count, fieldLabel, toShown } from "./fieldLabels.ts";
import { formatNumberCL, translateCategory } from "./format.ts";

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

/** El evento como nombre: en el historial y como nombre de una regla que nadie bautizó. */
export const EVENT_LABELS: Record<AutomationEvent, string> = {
  "document.processed": "Documento leído",
  "document.failed": "Documento que no se pudo leer",
  "extraction.corrected": "Dato corregido por una persona",
  "classification.changed": "Tipo cambiado por una persona",
  "approval.completed": "Aprobación cerrada",
};

/** El evento dentro de la frase de una regla, después de «Cuando». */
export const EVENT_PHRASES: Record<AutomationEvent, string> = {
  "document.processed": "se termine de leer un documento",
  "document.failed": "no se pueda leer un documento",
  "extraction.corrected": "una persona corrija un dato",
  "classification.changed": "una persona cambie el tipo de un documento",
  "approval.completed": "se cierre una aprobación",
};
export const EVENTS = Object.keys(EVENT_LABELS) as AutomationEvent[];

export const CONDITION_LABELS: Record<ConditionType, string> = {
  category: "el tipo de documento es",
  project: "el documento está en",
  field: "un dato del documento",
  low_confidence: "la lectura quedó dudosa",
  approval_outcome: "la aprobación terminó",
};

export const ACTION_LABELS: Record<ActionType, string> = {
  add_tag: "etiquetar el documento como",
  set_category: "clasificar el documento como",
  request_approval: "pedir aprobación",
  send_webhook: "avisar a otro sistema",
};
export const ACTION_TYPES = Object.keys(ACTION_LABELS) as ActionType[];

export const STATUS_LABELS: Record<AutomationRun["status"], string> = {
  ok: "Se aplicó",
  skipped: "No se aplicó",
  failed: "Con error",
};

export const OP_LABELS: Record<string, string> = {
  eq: "es igual a",
  ne: "es distinto de",
  gt: "es mayor que",
  gte: "es mayor o igual a",
  lt: "es menor que",
  lte: "es menor o igual a",
};

/** Lo mismo, dicho de una fecha. */
export const DATE_OP_LABELS: Record<string, string> = {
  eq: "es el",
  ne: "no es el",
  gt: "es posterior al",
  gte: "es igual o posterior al",
  lt: "es anterior al",
  lte: "es igual o anterior al",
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
    return CATEGORY.test(equals) ? { type: "category", equals } : `${where}: el tipo se escribe con letras, números, «_» o «-», sin espacios.`;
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
      if (!Number.isFinite(threshold) || threshold <= 0 || threshold > 1) return `${where}: la confianza va de 0 a 1, por ejemplo 0,7.`;
      out.threshold = threshold;
    }
    const minFields = Number(row.minFields || "1");
    if (!Number.isInteger(minFields) || minFields < 1 || minFields > 50) return `${where}: la cantidad de datos va de 1 a 50.`;
    out.min_fields = minFields;
    return out;
  }
  const field = clean(row.field);
  if (!FIELD.test(field)) return `${where}: escribe el nombre del dato, por ejemplo monto_total.`;
  if (!OP_LABELS[row.op]) return `${where}: elige una comparación.`;
  if (row.valueKind === "number") {
    const number = parseNumberCL(row.value);
    return number === null ? `${where}: escribe un número.` : { type: "field", field, op: row.op, number };
  }
  if (row.valueKind === "date") {
    return /^\d{4}-\d{2}-\d{2}$/.test(row.value)
      ? { type: "field", field, op: row.op, date: row.value }
      : `${where}: elige una fecha.`;
  }
  if (row.op !== "eq" && row.op !== "ne") return `${where}: un texto solo se compara con «${OP_LABELS.eq}» o «${OP_LABELS.ne}».`;
  const text = row.value.trim();
  return text ? { type: "field", field, op: row.op, text: text.slice(0, 256) } : `${where}: escribe el texto exacto.`;
}

function buildAction(row: ActionRow, n: number): Record<string, unknown> | string {
  const where = `Acción ${n}`;
  if (row.type === "add_tag") {
    const tag = clean(row.tag);
    return TAG.test(tag) ? { type: "add_tag", tag } : `${where}: la etiqueta lleva de 1 a 40 letras, números, «_» o «-».`;
  }
  if (row.type === "set_category") {
    const category = clean(row.category);
    return CATEGORY.test(category)
      ? { type: "set_category", category }
      : `${where}: el tipo se escribe con letras, números, «_» o «-», sin espacios.`;
  }
  if (row.type === "request_approval") {
    return row.workflowId ? { type: "request_approval", workflow_id: row.workflowId } : { type: "request_approval" };
  }
  return row.webhookId ? { type: "send_webhook", webhook_id: row.webhookId } : `${where}: elige a qué webhook registrado avisar.`;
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
      return { error: `Condición ${i + 1}: el resultado de una aprobación solo se puede mirar cuando ${EVENT_PHRASES["approval.completed"]}.` };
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

/** «el total», «la fecha de emisión», «el RUT del emisor»; un dato que alguien bautizó va entre comillas. */
function theField(name: string): string {
  const label = fieldLabel(name);
  if (label === name) return `«${name}»`;
  const word = /^[A-ZÁÉÍÓÚÑ]{2}/.test(label) ? label : label.charAt(0).toLowerCase() + label.slice(1);
  return `${/^(fecha|razón)/.test(word) ? "la" : "el"} ${word}`;
}

/** Una condición guardada, dentro de la frase «si …». */
export function describeCondition(cond: Record<string, unknown>, projectName: (id: string) => string): string {
  const type = String(cond.type) as ConditionType;
  if (type === "category") return `el tipo es «${translateCategory(String(cond.equals))}»`;
  if (type === "project") {
    const project = projectName(String(cond.project_id));
    return project ? `está en el proyecto «${project}»` : "está en un proyecto que no puedes ver";
  }
  if (type === "approval_outcome") return cond.equals === "approved" ? "se aprobó" : "se rechazó";
  if (type === "low_confidence") {
    const fields = Number(cond.min_fields ?? 1);
    if (cond.threshold === undefined) return `al menos ${count(fields, "dato quedó dudoso", "datos quedaron dudosos")}`;
    return `al menos ${count(fields, "dato quedó", "datos quedaron")} con menos de ${formatNumberCL(Number(cond.threshold) * 100)}% de confianza`;
  }
  if (type === "field") {
    const op = String(cond.op);
    const field = theField(String(cond.field));
    if (cond.date !== undefined) return `${field} ${DATE_OP_LABELS[op] ?? op} ${toShown(String(cond.date))}`;
    const value = cond.number !== undefined ? formatNumberCL(Number(cond.number)) : `«${String(cond.text ?? "")}»`;
    return `${field} ${OP_LABELS[op] ?? op} ${value}`;
  }
  return type;
}

/** Cada función devuelve "" cuando quien mira no puede ver ese nombre. */
type TargetNames = { workflow: (id: string) => string; webhook: (id: string) => string };

/** Una acción guardada, en infinitivo (los ids se traducen a nombres cuando se conocen). */
export function describeAction(action: Record<string, unknown>, names: TargetNames): string {
  const type = String(action.type) as ActionType;
  if (type === "add_tag") return `etiquetar el documento como «${String(action.tag)}»`;
  if (type === "set_category") return `clasificar el documento como «${translateCategory(String(action.category))}»`;
  if (type === "request_approval") {
    if (!action.workflow_id) return "pedir aprobación con el flujo que corresponda";
    const workflow = names.workflow(String(action.workflow_id));
    return workflow ? `pedir aprobación con el flujo «${workflow}»` : "pedir aprobación con un flujo ya elegido";
  }
  if (type === "send_webhook") return `avisar a ${names.webhook(String(action.webhook_id)) || "un webhook registrado"}`;
  return type;
}

function listing(parts: string[]): string {
  return parts.length < 2 ? parts.join("") : `${parts.slice(0, -1).join(", ")} y ${parts[parts.length - 1]}`;
}

/** La regla completa como se la contarías a alguien: «Cuando …, si …, …». */
export function ruleSentence(
  rule: Pick<AutomationRule, "event" | "conditions" | "actions" | "project_id">,
  names: TargetNames & { project: (id: string) => string },
): string {
  const project = rule.project_id ? names.project(rule.project_id) : "";
  const where = rule.project_id ? (project ? ` en el proyecto «${project}»` : " en un proyecto que no puedes ver") : "";
  const when = `Cuando ${EVENT_PHRASES[rule.event] ?? rule.event}${where}`;
  const conditions = rule.conditions.map((c) => describeCondition(c, names.project));
  const actions = rule.actions.map((a) => describeAction(a, names));
  return `${when}, ${conditions.length ? `si ${listing(conditions)}, ` : ""}${listing(actions)}.`;
}

// Por qué una condición no se cumplió y qué pasó con cada acción (códigos de app/automations.py).
const REASONS: Record<string, string> = {
  CATEGORY_DIFFERENT: "el documento es de otro tipo",
  PROJECT_DIFFERENT: "el documento está en otro proyecto",
  FIELD_MISSING: "el documento no trae ese dato",
  FIELD_NO_MATCH: "el dato no cumple lo que pide la regla",
  NO_EXTRACTION: "al documento todavía no se le sacan los datos",
  CONFIDENCE_OK: "la lectura no quedó dudosa",
  OUTCOME_DIFFERENT: "la aprobación terminó de otra forma",
  OUTCOME_UNKNOWN: "falta decir si la aprobación se aprobó o se rechazó",
  TAGGED: "etiqueta puesta",
  ALREADY_TAGGED: "ya tenía la etiqueta",
  TAG_LIMIT: "no se etiquetó: el documento ya tiene el máximo de etiquetas",
  CATEGORY_SET: "tipo cambiado",
  UNCHANGED: "ya era de ese tipo",
  MANUAL_CATEGORY_KEPT: "se respetó el tipo que eligió una persona",
  APPROVAL_FLOW_KEPT: "no se cambió el tipo: el documento está en un flujo de aprobación",
  APPROVAL_REQUESTED: "aprobación pedida",
  ALREADY_PENDING: "ya había una aprobación pendiente",
  APPROVAL_CATEGORY_REQUIRED: "no se pidió aprobación: el documento todavía no tiene tipo",
  APPROVAL_WORKFLOW_NOT_FOUND: "el flujo de aprobación ya no existe",
  APPROVAL_WORKFLOW_NOT_APPLICABLE: "ese flujo de aprobación no sirve para este documento",
  NO_APPROVAL_WORKFLOW: "ningún flujo de aprobación sirve para este documento",
  EXTRACTION_OUTDATED: "no se pidió aprobación: la última versión del documento no se pudo leer",
  WEBHOOK_QUEUED: "aviso puesto en cola",
  WEBHOOK_NOT_FOUND: "el webhook ya no existe",
  WEBHOOK_INACTIVE: "no se avisó: el webhook está apagado",
  ACTION_ERROR: "la acción falló",
};

export function reasonText(code: string): string {
  return REASONS[code] ?? code;
}

/** El detalle de una ejecución («add_tag:TAGGED; …» o «conditions: field:FIELD_MISSING, …») en palabras. */
export function describeRunDetail(detail: string): string {
  const parts = detail.replace(/^conditions: /, "").split(/[;,] /);
  const text = parts.map((part) => reasonText(part.slice(part.indexOf(":") + 1))).join("; ");
  return text.charAt(0).toUpperCase() + text.slice(1);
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
    AUTOMATION_RULE_INVALID: "La regla no es válida: revisa las condiciones y lo que debe hacer.",
    AUTOMATION_REFERENCE_INVALID: "La regla nombra un flujo de aprobación o un webhook que ya no existe.",
    AUTOMATION_RULE_LIMIT: "Ya tienes el máximo de reglas: elimina alguna antes de crear otra.",
    AUTOMATION_ACTIVE_LIMIT: "Ya hay 20 reglas activas: pausa una antes de activar otra.",
    AUTOMATION_RULE_NOT_FOUND: "La regla ya no existe.",
    DOCUMENT_NOT_FOUND: "No encontramos ese documento o no tienes acceso a él.",
    PROJECT_NOT_FOUND: "No encontramos ese proyecto o no tienes acceso a él.",
    FORBIDDEN: "Solo un administrador puede hacer esto.",
    PLAN_FEATURE_NOT_INCLUDED: "Tu plan no incluye los webhooks: quita esa acción o revisa los planes en Facturación.",
  };
  return known[code] ?? fallback;
}
