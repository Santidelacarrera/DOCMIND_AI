/** Alertas automáticas (M12): tipos, textos y armado de parámetros para /alerts y el contador del menú. */

export type AlertKind =
  | "field_threshold"
  | "date_due"
  | "low_confidence"
  | "new_document_category"
  | "failed_processing";

export type AlertRule = {
  id: string;
  name: string;
  kind: AlertKind;
  params: Record<string, unknown>;
  project_id: string | null;
  active: boolean;
  created_at: string | null;
  updated_at: string | null;
};

export type AlertEvidence = {
  document_id?: string;
  filename?: string;
  field?: string;
  page?: number | null;
  value?: string;
  confidence?: number;
  category?: string;
  failure_code?: string;
  snippet?: string | null;
};

export type AlertNotification = {
  id: string;
  rule_id: string;
  document_id: string | null;
  title: string;
  body: string;
  payload: { kind?: AlertKind; rule_name?: string; evidence?: AlertEvidence[] } & Record<string, unknown>;
  created_at: string | null;
  read_at: string | null;
};

export type NotificationPage = {
  items: AlertNotification[];
  total: number;
  unread_count: number;
  limit: number;
  offset: number;
};

export const KIND_LABELS: Record<AlertKind, string> = {
  field_threshold: "Monto sobre o bajo un umbral",
  date_due: "Fecha que vence pronto",
  low_confidence: "Extracción con confianza baja",
  new_document_category: "Nuevo documento de una categoría",
  failed_processing: "Procesamiento fallido",
};

export const KINDS = Object.keys(KIND_LABELS) as AlertKind[];

const OP_LABELS: Record<string, string> = {
  gt: "mayor que",
  gte: "mayor o igual a",
  lt: "menor que",
  lte: "menor o igual a",
};

export type RuleForm = {
  field: string;
  op: string;
  amount: string;
  days: string;
  threshold: string;
  minFields: string;
  category: string;
};

export const EMPTY_FORM: RuleForm = {
  field: "",
  op: "gt",
  amount: "",
  days: "7",
  threshold: "",
  minFields: "1",
  category: "",
};

/** Lee un monto escrito a la chilena ("1.500.000", "$ 1.500.000", "2500,5"). null si no es un monto. */
export function parseAmountCL(raw: string): number | null {
  const cleaned = raw.replace(/\$|\s|clp/gi, "");
  if (!/^\d[\d.]*(,\d+)?$/.test(cleaned)) return null;
  const value = Number(cleaned.replace(/\./g, "").replace(",", "."));
  return Number.isFinite(value) ? value : null;
}

/**
 * Los parámetros de una regla a partir del formulario, o un mensaje de error en español.
 * El backend vuelve a validar todo; esto solo evita enviar algo que sabemos que será rechazado.
 */
export function buildParams(
  kind: AlertKind,
  form: RuleForm,
): { params: Record<string, unknown> } | { error: string } {
  const field = form.field.trim().toLowerCase();
  if (kind === "field_threshold") {
    const amount = parseAmountCL(form.amount);
    if (amount === null || amount < 0) return { error: "Ingresa un monto en pesos válido." };
    if (!OP_LABELS[form.op]) return { error: "Elige una comparación." };
    return { params: { op: form.op, amount, ...(field ? { field } : {}) } };
  }
  if (kind === "date_due") {
    const days = Number(form.days);
    if (!Number.isInteger(days) || days < 0 || days > 365) return { error: "Los días deben ser un entero entre 0 y 365." };
    return { params: { days, ...(field ? { field } : {}) } };
  }
  if (kind === "low_confidence") {
    const params: Record<string, unknown> = {};
    if (form.threshold.trim()) {
      const threshold = Number(form.threshold.replace(",", "."));
      if (!(threshold > 0 && threshold <= 1)) return { error: "El umbral debe estar entre 0 y 1 (por ejemplo 0,7)." };
      params.threshold = threshold;
    }
    const minFields = Number(form.minFields || "1");
    if (!Number.isInteger(minFields) || minFields < 1 || minFields > 50) {
      return { error: "La cantidad mínima de campos debe estar entre 1 y 50." };
    }
    params.min_fields = minFields;
    return { params };
  }
  if (kind === "new_document_category") {
    const category = form.category.trim().toLowerCase();
    if (!/^[a-z0-9_\-áéíóúñü]{1,64}$/.test(category)) {
      return { error: "La categoría usa letras, números, '_' o '-' (sin espacios)." };
    }
    return { params: { category } };
  }
  return { params: {} };
}

function fmtCLP(value: unknown): string {
  const n = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(n)) return String(value);
  return `$${Math.round(n).toLocaleString("es-CL")}`;
}

/** Una línea legible con lo que vigila la regla. */
export function describeRule(rule: Pick<AlertRule, "kind" | "params">): string {
  const p = rule.params;
  const field = typeof p.field === "string" && p.field ? `«${p.field}»` : null;
  switch (rule.kind) {
    case "field_threshold":
      return `${field ?? "Cualquier campo de monto"} ${OP_LABELS[String(p.op)] ?? String(p.op)} ${fmtCLP(p.amount)}`;
    case "date_due":
      return `${field ?? "Fechas de vencimiento"} dentro de ${String(p.days)} día(s)`;
    case "low_confidence":
      return `Al menos ${String(p.min_fields ?? 1)} campo(s) bajo ${
        typeof p.threshold === "number" ? p.threshold.toFixed(2).replace(".", ",") : "el umbral de revisión"
      }`;
    case "new_document_category":
      return `Documentos de categoría «${String(p.category)}»`;
    case "failed_processing":
      return "Cualquier procesamiento que termine fallido";
    default:
      return "";
  }
}

/** Texto del contador del menú: vacío sin pendientes, "99+" sobre 99. */
export function unreadLabel(count: number): string {
  if (!Number.isFinite(count) || count <= 0) return "";
  return count > 99 ? "99+" : String(Math.floor(count));
}

export function notificationsPath(orgId: string, opts: { unread?: boolean; limit?: number; offset?: number } = {}): string {
  const query = new URLSearchParams({ organization_id: orgId });
  if (opts.unread) query.set("unread", "true");
  query.set("limit", String(opts.limit ?? 20));
  if (opts.offset) query.set("offset", String(opts.offset));
  return `/api/v1/alerts/notifications?${query.toString()}`;
}

/** Evento que la página de alertas emite al marcar leídas, para que el menú refresque su contador. */
export const ALERTS_CHANGED_EVENT = "docmind:alerts-changed";

/** Mensaje de error de la API en español (detail puede ser texto u objeto con code). */
export function apiErrorMessage(detail: unknown, fallback: string): string {
  const code =
    typeof detail === "string"
      ? detail
      : detail && typeof detail === "object" && "code" in detail
        ? String((detail as { code: unknown }).code)
        : "";
  const known: Record<string, string> = {
    ALERT_PARAMS_INVALID: "Los parámetros de la regla no son válidos.",
    ALERT_RULE_LIMIT: "La organización ya tiene el máximo de 50 reglas.",
    ALERT_RULE_NOT_FOUND: "La regla ya no existe.",
    DOCUMENT_NOT_FOUND: "No encontramos ese documento o no tienes acceso a él.",
    PROJECT_NOT_FOUND: "No encontramos ese proyecto o no tienes acceso a él.",
    NOTIFICATION_NOT_FOUND: "La notificación ya no está disponible.",
    FORBIDDEN: "Solo un administrador puede hacer esto.",
  };
  return known[code] ?? fallback;
}
