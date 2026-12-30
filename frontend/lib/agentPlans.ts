// Helpers for the agent plan panel of the assistant (module M8): status texts, polling and errors.

export type PlanStatus =
  | "proposed"
  | "queued"
  | "running"
  | "awaiting_confirmation"
  | "completed"
  | "cancelled"
  | "failed"
  | "rejected";

export type StepStatus =
  | "pending"
  | "done"
  | "awaiting_confirmation"
  | "failed"
  | "rejected"
  | "cancelled"
  | "skipped";

export type PlanTable = { title: string; columns: string[]; rows: string[][]; total_rows?: number };

export type PlanStep = {
  index: number;
  tool: string;
  label: string;
  sensitive: boolean;
  arguments: Record<string, unknown>;
  status: StepStatus;
  error: string | null;
  summary: string | null;
  table: PlanTable | null;
  citations: Array<{ document_id: string; document: string; page: number; excerpt: string }>;
  hidden: boolean;
  excel_available: boolean;
  pending_action: { id: string; status: string; summary: string; expires_at: string } | null;
};

export type AgentPlan = {
  id: string;
  status: PlanStatus;
  order: string | null;
  planner: string | null;
  mode: "sync" | "async" | null;
  warnings: string[];
  error: string | null;
  current_step: number;
  progress: { done: number; total: number };
  steps: PlanStep[];
  created_at: string;
};

const PLAN_STATUS_LABELS: Record<PlanStatus, string> = {
  proposed: "Propuesto",
  queued: "En cola",
  running: "En ejecución",
  awaiting_confirmation: "Espera tu confirmación",
  completed: "Terminado",
  cancelled: "Cancelado",
  failed: "Con error",
  rejected: "Rechazado",
};

const STEP_STATUS_LABELS: Record<StepStatus, string> = {
  pending: "Pendiente",
  done: "Listo",
  awaiting_confirmation: "Espera confirmación",
  failed: "Error",
  rejected: "Rechazado",
  cancelled: "Cancelado",
  skipped: "Omitido",
};

export function planStatusLabel(status: string): string {
  return PLAN_STATUS_LABELS[status as PlanStatus] ?? status;
}

export function stepStatusLabel(status: string): string {
  return STEP_STATUS_LABELS[status as StepStatus] ?? status;
}

export function statusTone(status: string): "neutral" | "ok" | "warn" | "danger" | "accent" {
  if (status === "completed" || status === "done") return "ok";
  if (status === "failed" || status === "rejected") return "danger";
  if (status === "awaiting_confirmation" || status === "cancelled" || status === "skipped") return "warn";
  if (status === "running" || status === "queued") return "accent";
  return "neutral";
}

/** The panel keeps asking GET /assistant/plans/{id} only while the plan can still change by itself. */
export function shouldPoll(status: string): boolean {
  return status === "queued" || status === "running";
}

export function canCancel(status: string): boolean {
  return !["completed", "cancelled", "failed", "rejected"].includes(status);
}

export function progressPercent(progress: { done: number; total: number }): number {
  if (!progress.total) return 0;
  return Math.max(0, Math.min(100, Math.round((progress.done / progress.total) * 100)));
}

const PLAN_ERRORS: Record<string, string> = {
  UNKNOWN_TOOL: "El plan usa una herramienta que no existe.",
  INVALID_STEP_ARGUMENTS: "Un paso del plan tiene argumentos no válidos.",
  DELETE_TARGET_OUT_OF_SCOPE: "Solo se puede eliminar un documento elegido en el alcance del plan.",
  PLAN_NOT_RUNNABLE: "Este plan ya se ejecutó o está esperando una confirmación.",
  PLAN_ALREADY_FINISHED: "El plan ya terminó.",
  PLAN_NOT_FOUND: "El plan no existe o no es tuyo.",
  DOCUMENT_NOT_FOUND: "Uno de los documentos no existe, fue eliminado o no tienes acceso a él.",
  PROJECT_NOT_FOUND: "El proyecto no existe o no tienes acceso a él.",
  QUOTA_EXCEEDED: "La organización alcanzó su cuota mensual de consultas.",
  AI_BUDGET_EXCEEDED: "La organización alcanzó el presupuesto mensual de IA.",
  ACTION_EXPIRED: "La confirmación expiró: el plan se detuvo.",
  ACTION_REJECTED: "Rechazaste la acción sensible: el plan se detuvo.",
  PLAN_TIMEOUT: "El plan se detuvo tras varios intentos de reanudarlo.",
  PLAN_STEP_FAILED: "Un paso falló de forma inesperada.",
  EXCEL_NOT_AVAILABLE: "No hay un Excel listo en este plan.",
  AGENT_DISABLED: "El agente está desactivado en este entorno.",
  FORBIDDEN: "No tienes permiso para esta acción.",
  PLAN_ACTIVE_LIMIT:
    "Ya tienes el máximo de planes en curso. Espera a que uno termine o cancélalo antes de ejecutar otro.",
  PLAN_FEATURE_NOT_INCLUDED:
    "Tu suscripción no incluye algo que pide la orden (comparar, resumir o buscar entidades). Revisa los planes en Facturación.",
  USER_INACTIVE: "El plan se detuvo: la cuenta que lo creó fue desactivada o ya no pertenece a la organización.",
};

export function planErrorMessage(status: number, detail: unknown): string {
  if (typeof detail === "string" && PLAN_ERRORS[detail]) return PLAN_ERRORS[detail];
  if (status === 429) return "Demasiadas solicitudes. Espera un momento y vuelve a intentarlo.";
  if (status === 401) return "Tu sesión expiró. Vuelve a iniciar sesión.";
  if (status === 403) return "No tienes permiso para usar planes en esta organización.";
  if (status === 422) return "Revisa la orden: hay un valor fuera de los límites.";
  return "No se pudo completar la operación del plan.";
}

/** Explains a code stored on a failed plan or step (same table as the API errors). */
export function planCodeMessage(code: string | null | undefined): string | null {
  if (!code) return null;
  return PLAN_ERRORS[code] ?? `Código: ${code}`;
}

/** The file name to save a plan's Excel as: only the API's plain ASCII name, else the fallback. */
export function excelFilename(contentDisposition: string | null, fallback: string): string {
  const match = /filename="([^"]+)"/.exec(contentDisposition ?? "");
  const cleaned = (match?.[1] ?? "").replace(/[^A-Za-z0-9._-]/g, "_").replace(/^\.+/, "");
  return cleaned && /\.xlsx$/.test(cleaned) ? cleaned : fallback;
}
