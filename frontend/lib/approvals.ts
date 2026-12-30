/** Flujos de aprobación multietapa (M13): tipos, textos y armado de etapas para /approvals. */

export type StepRole = "member" | "admin";

export type ApprovalStep = {
  name: string;
  min_role: StepRole | null;
  user_ids: string[] | null;
  required_approvals: number;
};

export type ApprovalWorkflow = {
  id: string;
  name: string;
  applies_to: string;
  project_id: string | null;
  active: boolean;
  separation_of_duties: boolean;
  steps: ApprovalStep[];
  created_at: string | null;
  updated_at: string | null;
};

export type ApprovalStatus = "pending" | "approved" | "rejected" | "cancelled";

export type ApprovalDecision = {
  id: string;
  step: number;
  user_id: string | null;
  user_email: string | null;
  decision: "approve" | "reject";
  comment: string | null;
  created_at: string | null;
};

export type ApprovalRequest = {
  id: string;
  workflow_id: string | null;
  document_id: string;
  document_filename: string;
  project_id: string;
  extraction_run_id: string | null;
  status: ApprovalStatus;
  current_step: number;
  steps: ApprovalStep[];
  separation_of_duties: boolean;
  created_by: string | null;
  created_at: string | null;
  updated_at: string | null;
  closed_at: string | null;
  can_decide: boolean;
  decisions?: ApprovalDecision[];
  approvals_at_current_step?: number;
};

export type RequestPage = { items: ApprovalRequest[]; total: number; limit: number; offset: number };

export const MAX_STEPS = 6;
export const MAX_REQUIRED = 5;
export const MAX_COMMENT = 500;

export const STATUS_LABELS: Record<ApprovalStatus, string> = {
  pending: "En curso",
  approved: "Aprobada",
  rejected: "Rechazada",
  cancelled: "Cancelada",
};

export const STATUS_TONES: Record<ApprovalStatus, "neutral" | "ok" | "warn" | "danger"> = {
  pending: "neutral",
  approved: "ok",
  rejected: "danger",
  cancelled: "neutral",
};

/** Una etapa en edición: quién decide se elige por rol o por personas. */
export type StepForm = {
  name: string;
  mode: "role" | "people";
  role: StepRole;
  userIds: string[];
  required: string;
};

export const EMPTY_STEP: StepForm = { name: "", mode: "role", role: "member", userIds: [], required: "1" };

/**
 * Las etapas a enviar, o un mensaje de error en español. El backend vuelve a validar todo (y que cada
 * persona sea miembro de la organización); esto solo evita enviar algo que sabemos que será rechazado.
 */
export function buildSteps(forms: StepForm[]): { steps: ApprovalStep[] } | { error: string } {
  if (forms.length < 1 || forms.length > MAX_STEPS) return { error: `Un flujo tiene entre 1 y ${MAX_STEPS} etapas.` };
  const steps: ApprovalStep[] = [];
  for (const [i, form] of forms.entries()) {
    const label = `Etapa ${i + 1}`;
    const name = form.name.trim();
    if (!name || name.length > 80) return { error: `${label}: el nombre debe tener entre 1 y 80 caracteres.` };
    const required = Number(form.required);
    if (!Number.isInteger(required) || required < 1 || required > MAX_REQUIRED) {
      return { error: `${label}: las aprobaciones requeridas van de 1 a ${MAX_REQUIRED}.` };
    }
    if (form.mode === "people") {
      const ids = Array.from(new Set(form.userIds));
      if (ids.length === 0) return { error: `${label}: elige al menos una persona.` };
      if (ids.length < required) return { error: `${label}: pides más aprobaciones que personas elegidas.` };
      steps.push({ name, min_role: null, user_ids: ids, required_approvals: required });
    } else {
      steps.push({ name, min_role: form.role, user_ids: null, required_approvals: required });
    }
  }
  return { steps };
}

/** Quién aprueba la etapa: "un administrador", "ana@… y luis@…", "2 de ana@…, luis@… o paz@…". */
export function describeStep(step: ApprovalStep, emailOf: (id: string) => string = (id) => id): string {
  const n = step.required_approvals;
  const people = step.user_ids?.map(emailOf);
  if (people) {
    // Everyone named has to approve, or any of them.
    const all = n >= people.length;
    const names = [people.slice(0, -1).join(", "), people.at(-1)].filter(Boolean).join(all ? " y " : " o ");
    return all || n === 1 ? names : `${n} de ${names}`;
  }
  if (step.min_role === "admin") return n === 1 ? "un administrador" : `${n} administradores`;
  return n === 1 ? "un miembro o administrador" : `${n} miembros o administradores`;
}

/** "Gerencia, etapa 2 de 3" mientras está en curso; el estado final si ya se cerró. */
export function progressLabel(request: Pick<ApprovalRequest, "status" | "current_step" | "steps">): string {
  if (request.status !== "pending") return STATUS_LABELS[request.status];
  const step = request.steps[request.current_step];
  const place = request.steps.length > 1 ? `etapa ${request.current_step + 1} de ${request.steps.length}` : "";
  return [step?.name, place].filter(Boolean).join(", ");
}

export function requestsPath(
  orgId: string,
  opts: { awaitingMe?: boolean; status?: ApprovalStatus | ""; limit?: number; offset?: number } = {},
): string {
  const query = new URLSearchParams({ organization_id: orgId });
  if (opts.awaitingMe) query.set("awaiting_me", "true");
  else if (opts.status) query.set("status", opts.status);
  query.set("limit", String(opts.limit ?? 20));
  if (opts.offset) query.set("offset", String(opts.offset));
  return `/api/v1/approvals/requests?${query.toString()}`;
}

/** Aviso junto a los campos cuando el documento tiene una solicitud de aprobación en curso. */
export const PENDING_REQUEST_CORRECTION_WARNING =
  "Hay una aprobación en curso. Si cambias un valor, ya no se podrá aprobar: habrá que rechazarla o cancelarla y pedir otra. Confirmar el mismo valor no la afecta.";

/** Mensaje tras guardar un campo; `blockedRequestId` es `approval_request_blocked` de la respuesta. */
export function fieldSavedNotice(fieldName: string, blockedRequestId: string | null | undefined): string {
  const base = `«${fieldName}» guardado. El valor original se conserva.`;
  if (!blockedRequestId) return base;
  return `${base} La aprobación en curso ya no se puede aprobar: recházala o cancélala en Aprobaciones y pide otra.`;
}

/** Mensaje de error de la API en español (detail puede ser texto u objeto con code). */
export function approvalErrorMessage(detail: unknown, fallback: string): string {
  const code =
    typeof detail === "string"
      ? detail
      : detail && typeof detail === "object" && "code" in detail
        ? String((detail as { code: unknown }).code)
        : "";
  const known: Record<string, string> = {
    APPROVAL_WORKFLOW_INVALID: "El flujo no es válido: revisa las etapas y la categoría.",
    APPROVAL_WORKFLOW_LIMIT: "La organización ya tiene el máximo de 50 flujos.",
    APPROVAL_WORKFLOW_NOT_FOUND: "El flujo ya no existe.",
    APPROVAL_WORKFLOW_IN_USE: "El flujo tiene solicitudes en curso: páusalo en vez de eliminarlo.",
    APPROVAL_WORKFLOW_NOT_APPLICABLE: "Ese flujo no aplica a este documento (proyecto o categoría).",
    NO_APPROVAL_WORKFLOW: "Ningún flujo activo aplica a este documento.",
    APPROVAL_WORKFLOW_OVERRIDE_DENIED:
      "Solo un administrador puede elegir otro flujo: este documento usa el flujo que le corresponde.",
    APPROVAL_WORKFLOW_REQUIRED:
      "Este documento se aprueba con su flujo de aprobación (en Aprobaciones), no con la aprobación directa.",
    APPROVAL_CATEGORY_REQUIRED:
      "Este documento aún no tiene categoría y en su proyecto hay flujos de aprobación por categoría: espera a que se termine de leer o pide a un administrador que le asigne la categoría.",
    APPROVAL_RUN_CHANGED:
      "El documento se volvió a leer después de abrir la solicitud: cancélala y abre una nueva.",
    APPROVAL_FIELDS_CHANGED:
      "Se corrigió un dato del documento después de abrir la solicitud: recházala o cancélala y abre una nueva.",
    APPROVAL_CONTENT_CHANGED:
      "Se subió una versión nueva del documento después de abrir la solicitud: nadie decide sobre un contenido que ya no está. Cancélala y abre una nueva cuando se lea esa versión.",
    APPROVAL_SAME_PERSON: "Ya aprobaste una etapa anterior: cada etapa la decide otra persona.",
    EXTRACTION_NOT_FOUND: "Todavía no hay datos leídos de ese documento para aprobar.",
    APPROVAL_ALREADY_PENDING: "Este documento ya tiene una solicitud de aprobación en curso.",
    APPROVAL_REQUEST_NOT_FOUND: "No encontramos esa solicitud o no tienes acceso a ella.",
    APPROVAL_CLOSED: "La solicitud ya está cerrada.",
    APPROVAL_STEP_CHANGED: "La solicitud avanzó mientras decidías. Recarga y revisa la etapa actual.",
    APPROVAL_ALREADY_DECIDED: "Ya decidiste esta etapa.",
    APPROVAL_NOT_ALLOWED: "Esta etapa la deciden otras personas o un rol superior.",
    SEPARATION_OF_DUTIES: "Quien abre la solicitud no puede aprobarla (separación de funciones).",
    APPROVAL_CANCEL_NOT_ALLOWED: "Solo quien abrió la solicitud o un administrador puede cancelarla.",
    REVIEW_INCOMPLETE: "Antes de la última aprobación hay que revisar los datos marcados del documento.",
    PROJECT_WRITE_DENIED: "Tu acceso a este proyecto es solo de lectura.",
    DOCUMENT_NOT_FOUND: "No encontramos ese documento o no tienes acceso a él.",
    PROJECT_NOT_FOUND: "No encontramos ese proyecto o no tienes acceso a él.",
    FORBIDDEN: "No tienes permisos para esta acción.",
  };
  if (code === "REVIEW_INCOMPLETE" && detail && typeof detail === "object" && "pending_fields" in detail) {
    const fields = (detail as { pending_fields: unknown }).pending_fields;
    if (Array.isArray(fields) && fields.length) return `${known.REVIEW_INCOMPLETE} Pendientes: ${fields.join(", ")}.`;
  }
  return known[code] ?? fallback;
}
