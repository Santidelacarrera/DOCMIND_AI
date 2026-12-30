/** Línea de tiempo documental (DocuMind 2.0, M5): tipos y utilidades puras de la página. */

export type TimelineDocument = {
  id: string;
  filename: string;
  project_id: string;
  project_name: string | null;
  category: string | null;
};

export type TimelineEvent = {
  id: string;
  date: string;
  type: string;
  type_label: string;
  document: TimelineDocument;
  page: number | null;
  fragment: string | null;
  origin: "campo_extraido" | "texto";
  origin_label: string;
  field_name: string | null;
  verified: boolean;
  confidence: number | null;
  evidence_status: string | null;
  also_in_text: boolean;
  text_pages: number[];
};

export type TimelineResponse = {
  events: TimelineEvent[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
  documents_scanned: number;
  documents_truncated: boolean;
  max_documents: number;
  event_types: { code: string; label: string }[];
};

export type TimelineFilters = {
  projectId: string;
  category: string;
  eventType: string;
  dateFrom: string;
  dateTo: string;
};

export const EMPTY_FILTERS: TimelineFilters = {
  projectId: "",
  category: "",
  eventType: "",
  dateFrom: "",
  dateTo: "",
};

/** Los mismos códigos y nombres que entrega la API, para el filtro antes de la primera respuesta. */
export const EVENT_TYPE_OPTIONS: { code: string; label: string }[] = [
  { code: "emision", label: "Emisión" },
  { code: "vencimiento", label: "Vencimiento" },
  { code: "pago", label: "Pago" },
  { code: "firma", label: "Firma" },
  { code: "inicio", label: "Inicio" },
  { code: "termino", label: "Término" },
  { code: "renovacion", label: "Renovación" },
  { code: "plazo_procesal", label: "Plazo procesal / audiencia" },
  { code: "otro", label: "Otro" },
];

export const PAGE_SIZE = 200;

/** Ruta de la API con los filtros; solo agrega los que tienen valor. */
export function timelinePath(orgId: string, filters: TimelineFilters, offset = 0, limit = PAGE_SIZE): string {
  const params = new URLSearchParams({ organization_id: orgId });
  if (filters.projectId) params.set("project_id", filters.projectId);
  if (filters.category) params.set("category", filters.category);
  if (filters.eventType) params.set("event_type", filters.eventType);
  if (filters.dateFrom) params.set("date_from", filters.dateFrom);
  if (filters.dateTo) params.set("date_to", filters.dateTo);
  params.set("limit", String(limit));
  if (offset > 0) params.set("offset", String(offset));
  return `/api/v1/timeline?${params.toString()}`;
}

/** Validación local de los filtros, con el mismo criterio que la API. */
export function filtersError(filters: TimelineFilters): string | null {
  if (filters.dateFrom && filters.dateTo && filters.dateFrom > filters.dateTo) {
    return "La fecha «desde» no puede ser posterior a la fecha «hasta».";
  }
  return null;
}

const ERROR_MESSAGES: Record<string, string> = {
  INVALID_DATE: "Una de las fechas del filtro no es válida (usa el selector de fecha).",
  INVALID_DATE_RANGE: "La fecha «desde» no puede ser posterior a la fecha «hasta».",
  UNKNOWN_EVENT_TYPE: "El tipo de evento elegido no existe.",
  INVALID_DOCUMENT_ID: "Uno de los documentos pedidos no es válido.",
  TOO_MANY_DOCUMENT_IDS: "Se pidieron demasiados documentos a la vez.",
  PROJECT_NOT_FOUND: "El proyecto no existe o no tienes acceso a él.",
};

export function timelineErrorMessage(status: number, detail: unknown): string {
  if (typeof detail === "string" && ERROR_MESSAGES[detail]) return ERROR_MESSAGES[detail];
  if (status === 429) return "Demasiadas consultas seguidas. Espera un momento y vuelve a intentar.";
  if (status === 401) return "Tu sesión expiró. Vuelve a iniciar sesión.";
  if (status === 403) return "No tienes permiso para ver la línea de tiempo de esta organización.";
  return "No se pudo cargar la línea de tiempo.";
}

export type MonthGroup = { key: string; label: string; events: TimelineEvent[] };

const MONTH_FORMATTER = new Intl.DateTimeFormat("es-CL", { month: "long", year: "numeric" });

/** "2026-03" → "Marzo de 2026" (día local, sin desplazamiento por zona horaria). */
export function monthLabel(key: string): string {
  const match = /^(\d{4})-(\d{2})$/.exec(key);
  if (!match) return key;
  const text = MONTH_FORMATTER.format(new Date(Number(match[1]), Number(match[2]) - 1, 1));
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Agrupa por mes conservando el orden cronológico que entrega la API. */
export function groupByMonth(events: TimelineEvent[]): MonthGroup[] {
  const groups: MonthGroup[] = [];
  for (const event of events) {
    const key = event.date.slice(0, 7);
    const last = groups[groups.length - 1];
    if (last && last.key === key) last.events.push(event);
    else groups.push({ key, label: monthLabel(key), events: [event] });
  }
  return groups;
}

/** Enlace al documento, abierto en la página que respalda el evento. */
export function documentHref(event: TimelineEvent): string {
  const base = `/documents/${encodeURIComponent(event.document.id)}`;
  return event.page ? `${base}?page=${event.page}` : base;
}

/** De dónde salió la fecha; `byPerson` lleva el visto a mano. */
export function provenanceMark(event: TimelineEvent): { label: string; byPerson: boolean } {
  if (event.origin === "campo_extraido" && event.verified) return { label: "Revisado por una persona", byPerson: true };
  if (event.origin === "campo_extraido") return { label: "Está entre los datos del documento", byPerson: false };
  return { label: "Encontrado en el texto", byPerson: false };
}

/** El día de hoy en hora local, como lo escribe la API ("2026-12-30"). */
export function todayISO(now: Date = new Date()): string {
  const two = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${two(now.getMonth() + 1)}-${two(now.getDate())}`;
}

/**
 * El primer evento de hoy en adelante: ahí va la línea de «hoy». Null si todo lo cargado ya pasó
 * (la línea va al final) o si no hay eventos.
 */
export function firstFromToday(events: TimelineEvent[], today: string): string | null {
  return events.find((event) => event.date.slice(0, 10) >= today)?.id ?? null;
}
