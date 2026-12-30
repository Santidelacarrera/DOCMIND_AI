/** Alertas automáticas (M12): tipos, textos y armado de parámetros para /alerts y el contador del menú. */
import { count, fieldLabel } from "./fieldLabels.ts";
import { translateCategory, translateFailure } from "./format.ts";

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
  field_threshold: "Un monto pasa de una cifra, o no llega",
  date_due: "Una fecha está por vencer",
  low_confidence: "Un documento se leyó con dudas",
  new_document_category: "Llega un documento de cierto tipo",
  failed_processing: "Un documento no se pudo leer",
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
    if (amount === null || amount < 0) return { error: "Escribe el monto en pesos, por ejemplo 5.000.000." };
    if (!OP_LABELS[form.op]) return { error: "Elige una comparación." };
    return { params: { op: form.op, amount, ...(field ? { field } : {}) } };
  }
  if (kind === "date_due") {
    const days = Number(form.days);
    if (!Number.isInteger(days) || days < 0 || days > 365) return { error: "Los días van de 0 a 365, sin decimales." };
    return { params: { days, ...(field ? { field } : {}) } };
  }
  if (kind === "low_confidence") {
    const params: Record<string, unknown> = {};
    if (form.threshold.trim()) {
      const threshold = Number(form.threshold.replace(",", "."));
      if (!(threshold > 0 && threshold <= 1)) return { error: "La seguridad de lectura va de 0 a 1, por ejemplo 0,7." };
      params.threshold = threshold;
    }
    const minFields = Number(form.minFields || "1");
    if (!Number.isInteger(minFields) || minFields < 1 || minFields > 50) {
      return { error: "La cantidad de datos con dudas va de 1 a 50." };
    }
    params.min_fields = minFields;
    return { params };
  }
  if (kind === "new_document_category") {
    const category = form.category.trim().toLowerCase();
    if (!/^[a-z0-9_\-áéíóúñü]{1,64}$/.test(category)) {
      return { error: "El tipo de documento se escribe sin espacios: letras, números, «_» o «-»." };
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

/** Una línea legible con lo que vigila la regla. `categoryName` traduce el código del tipo de documento. */
export function describeRule(
  rule: Pick<AlertRule, "kind" | "params">,
  categoryName: (code: string) => string = (code) => code,
): string {
  const p = rule.params;
  const field = typeof p.field === "string" && p.field ? `«${fieldLabel(p.field)}»` : null;
  switch (rule.kind) {
    case "field_threshold":
      return `${field ?? "Cualquier monto"} ${OP_LABELS[String(p.op)] ?? String(p.op)} ${fmtCLP(p.amount)}`;
    case "date_due":
      return `${field ?? "Cualquier vencimiento"} dentro de ${count(Number(p.days), "día", "días")}`;
    case "low_confidence": {
      const n = Number(p.min_fields ?? 1);
      const limit =
        typeof p.threshold === "number"
          ? `bajo ${p.threshold.toFixed(2).replace(".", ",")} de seguridad`
          : "bajo el umbral de revisión";
      return `${n === 1 ? "Al menos un dato" : `Al menos ${n} datos`} ${limit}`;
    }
    case "new_document_category":
      return `Documentos de tipo «${categoryName(String(p.category))}»`;
    case "failed_processing":
      return "Cualquier documento con lectura fallida";
    default:
      return "";
  }
}

/** El texto de un aviso, que la API escribe con los nombres internos de los campos, con los de la oficina. */
export function readableBody(body: string): string {
  const doubts = /^(\d+) campo\(s\) de (.+) quedaron bajo la confianza (\d+)\.(\d+): (.*)\.$/.exec(body);
  if (doubts) {
    const [, n, file, whole, decimals, names] = doubts;
    const verb = n === "1" ? "se leyó" : "se leyeron";
    const labels = names.split(", ").map(fieldLabel).join(", ");
    return `${count(Number(n), "dato", "datos")} de ${file} ${verb} con seguridad menor a ${whole},${decimals}: ${labels}.`;
  }
  return body.replace(/^El campo «([^»]+)»/, (_, name: string) => `El campo «${fieldLabel(name)}»`);
}

/** Un aviso en una línea: el documento aparte, y solo lo que pasó con él. `more` es lo que se deja para quien lo abre. */
export function noticeLine(body: string): { filename: string | null; text: string; more?: string } {
  const field = /^El campo «([^»]+)» de «(.+)» (?:vale (.+)|vence el (\S+) \((.+)\))\.$/.exec(body);
  if (field) {
    const [, name, filename, amount, date, when] = field;
    return { filename, text: `${fieldLabel(name)}: ${amount ?? `${date}, ${when}`}` };
  }
  const doubts = /^(\d+) campo\(s\) de «(.+)» quedaron bajo la confianza (\d+)\.(\d+): (.*)\.$/.exec(body);
  if (doubts) {
    const [, n, filename, whole, decimals, names] = doubts;
    return {
      filename,
      text: `${count(Number(n), "dato", "datos")} con dudas: ${names.split(", ").map(fieldLabel).join(", ")}`,
      more: `Seguridad de lectura menor a ${whole},${decimals}`,
    };
  }
  const failed = /^No se pudo procesar «(.+)» \(código (\S+)\)\.$/.exec(body);
  if (failed) return { filename: failed[1], text: translateFailure(failed[2]), more: `Código de la falla: ${failed[2]}` };
  const arrived = /^Llegó «(.+)», clasificado como «([^»]+)» \(regla «.*»\)\.$/.exec(body);
  if (arrived) return { filename: arrived[1], text: `Documento nuevo de tipo ${translateCategory(arrived[2])}` };
  return { filename: null, text: readableBody(body) };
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
    ALERT_PARAMS_INVALID: "Hay un dato de la regla que no es válido. Revisa el monto, los días o el tipo.",
    ALERT_RULE_LIMIT: "Ya hay 50 reglas, que es el máximo. Elimina una para crear otra.",
    ALERT_RULE_NOT_FOUND: "La regla ya no existe.",
    DOCUMENT_NOT_FOUND: "No encontramos ese documento o no tienes acceso a él.",
    PROJECT_NOT_FOUND: "No encontramos ese proyecto o no tienes acceso a él.",
    NOTIFICATION_NOT_FOUND: "Ese aviso ya no está.",
    FORBIDDEN: "Solo un administrador puede hacer esto.",
  };
  return known[code] ?? fallback;
}
