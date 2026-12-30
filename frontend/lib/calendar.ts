/** Calendario documental (DocuMind 2.0, M11): tipos y utilidades puras de la página. */

export type CalendarDocument = {
  id: string;
  filename: string;
  project_id: string;
  project_name: string | null;
  category: string | null;
};

export type CalendarEvent = {
  id: string;
  date: string;
  type: string;
  type_label: string;
  timeline_type: string;
  timeline_type_label: string;
  document: CalendarDocument;
  page: number | null;
  fragment: string | null;
  origin: "campo_extraido" | "texto";
  origin_label: string;
  field_name: string | null;
  verified: boolean;
};

export type CalendarDay = { date: string; count: number; events: CalendarEvent[] };

export type CalendarResponse = {
  organization_id: string;
  from: string;
  to: string;
  days: CalendarDay[];
  total: number;
  events_truncated: boolean;
  max_events: number;
  max_range_days: number;
  documents_scanned: number;
  documents_truncated: boolean;
  max_documents: number;
  text_truncated: boolean;
  max_text_chars: number;
  event_types: { code: string; label: string }[];
};

export type CalendarFilters = { projectId: string; eventType: string };

export const EMPTY_CALENDAR_FILTERS: CalendarFilters = { projectId: "", eventType: "" };

/** Los mismos códigos y nombres que entrega la API, para el filtro antes de la primera respuesta. */
export const CALENDAR_TYPE_OPTIONS: { code: string; label: string }[] = [
  { code: "vencimiento", label: "Vencimiento" },
  { code: "pago", label: "Pago" },
  { code: "renovacion", label: "Renovación" },
  { code: "audiencia_plazo", label: "Audiencia / plazo" },
  { code: "otro", label: "Otro" },
];

/** Mes de calendario: año y mes 1–12. */
export type YearMonth = { year: number; month: number };

function pad(n: number, width = 2): string {
  return String(n).padStart(width, "0");
}

/** "2026-04-05" a partir de año, mes (1–12) y día. */
export function isoDay(year: number, month: number, day: number): string {
  return `${pad(year, 4)}-${pad(month)}-${pad(day)}`;
}

/** Días del mes, sin depender de la zona horaria. */
export function daysInMonth(year: number, month: number): number {
  return new Date(Date.UTC(year, month, 0)).getUTCDate();
}

/** Primer y último día del mes, en ISO. */
export function monthRange({ year, month }: YearMonth): { from: string; to: string } {
  return { from: isoDay(year, month, 1), to: isoDay(year, month, daysInMonth(year, month)) };
}

export function shiftMonth({ year, month }: YearMonth, delta: number): YearMonth {
  const index = year * 12 + (month - 1) + delta;
  return { year: Math.floor(index / 12), month: (index % 12) + 1 };
}

function parseIso(iso: string): { year: number; month: number; day: number } | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
  if (!match) return null;
  return { year: Number(match[1]), month: Number(match[2]), day: Number(match[3]) };
}

export function monthOf(iso: string): YearMonth | null {
  const parsed = parseIso(iso);
  return parsed ? { year: parsed.year, month: parsed.month } : null;
}

/** Suma días a una fecha ISO (aritmética en UTC: sin saltos por horario de verano). */
export function addDays(iso: string, days: number): string {
  const parsed = parseIso(iso);
  if (!parsed) return iso;
  const d = new Date(Date.UTC(parsed.year, parsed.month - 1, parsed.day + days));
  return isoDay(d.getUTCFullYear(), d.getUTCMonth() + 1, d.getUTCDate());
}

/** 0 = lunes ... 6 = domingo (la semana parte el lunes en Chile). */
export function weekdayIndex(iso: string): number {
  const parsed = parseIso(iso);
  if (!parsed) return 0;
  return (new Date(Date.UTC(parsed.year, parsed.month - 1, parsed.day)).getUTCDay() + 6) % 7;
}

export type GridCell = { iso: string; day: number; inMonth: boolean };

/** Semanas (lunes a domingo) que cubren el mes; los días de meses vecinos van con inMonth=false. */
export function buildMonthGrid(ym: YearMonth): GridCell[][] {
  const { from, to } = monthRange(ym);
  let cursor = addDays(from, -weekdayIndex(from));
  const last = addDays(to, 6 - weekdayIndex(to));
  const weeks: GridCell[][] = [];
  while (cursor <= last) {
    const week: GridCell[] = [];
    for (let i = 0; i < 7; i += 1) {
      const parsed = parseIso(cursor);
      week.push({
        iso: cursor,
        day: parsed ? parsed.day : 0,
        inMonth: parsed !== null && parsed.year === ym.year && parsed.month === ym.month,
      });
      cursor = addDays(cursor, 1);
    }
    weeks.push(week);
  }
  return weeks;
}

/** Día al que mueve el foco una tecla de la grilla, o null si la tecla no es de navegación. */
export function moveFocus(iso: string, key: string): string | null {
  switch (key) {
    case "ArrowLeft":
      return addDays(iso, -1);
    case "ArrowRight":
      return addDays(iso, 1);
    case "ArrowUp":
      return addDays(iso, -7);
    case "ArrowDown":
      return addDays(iso, 7);
    case "Home":
      return addDays(iso, -weekdayIndex(iso));
    case "End":
      return addDays(iso, 6 - weekdayIndex(iso));
    case "PageUp":
    case "PageDown": {
      const parsed = parseIso(iso);
      if (!parsed) return null;
      const target = shiftMonth({ year: parsed.year, month: parsed.month }, key === "PageUp" ? -1 : 1);
      const day = Math.min(parsed.day, daysInMonth(target.year, target.month));
      return isoDay(target.year, target.month, day);
    }
    default:
      return null;
  }
}

const MONTH_NAMES = [
  "enero",
  "febrero",
  "marzo",
  "abril",
  "mayo",
  "junio",
  "julio",
  "agosto",
  "septiembre",
  "octubre",
  "noviembre",
  "diciembre",
];
/** La semana parte el lunes. */
export const WEEKDAY_NAMES = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"];

/** "Abril de 2026". */
export function monthTitle({ year, month }: YearMonth): string {
  const name = MONTH_NAMES[month - 1] ?? "";
  return `${name.charAt(0).toUpperCase()}${name.slice(1)} de ${year}`;
}

/** "martes 15 de abril de 2026". */
export function longDay(iso: string): string {
  const parsed = parseIso(iso);
  if (!parsed) return iso;
  return `${WEEKDAY_NAMES[weekdayIndex(iso)]} ${parsed.day} de ${MONTH_NAMES[parsed.month - 1]} de ${parsed.year}`;
}

/** "martes 15", para cuando el mes ya está a la vista. */
export function shortDay(iso: string): string {
  return longDay(iso).split(" de ")[0];
}

/** Etiqueta accesible de una celda: día y cantidad de eventos. */
export function dayAriaLabel(iso: string, count: number): string {
  const events = count === 0 ? "sin eventos" : count === 1 ? "1 evento" : `${count} eventos`;
  return `${longDay(iso)}, ${events}`;
}

/** Cuántos eventos de cada tipo hay en el día, en el orden de los tipos. */
export function countByType(day: CalendarDay | undefined): { code: string; label: string; count: number }[] {
  if (!day) return [];
  const counts = new Map<string, { label: string; count: number }>();
  for (const event of day.events) {
    const entry = counts.get(event.type);
    if (entry) entry.count += 1;
    else counts.set(event.type, { label: event.type_label, count: 1 });
  }
  const order = CALENDAR_TYPE_OPTIONS.map((t) => t.code);
  return [...counts.entries()]
    .sort((a, b) => order.indexOf(a[0]) - order.indexOf(b[0]))
    .map(([code, v]) => ({ code, label: v.label, count: v.count }));
}

export function indexByDay(days: CalendarDay[]): Map<string, CalendarDay> {
  return new Map(days.map((d) => [d.date, d]));
}

/** Ruta de la API (JSON o .ics) con el rango del mes y los filtros que tienen valor. */
export function calendarPath(
  orgId: string,
  range: { from: string; to: string },
  filters: CalendarFilters,
  format: "json" | "ics" = "json",
): string {
  const params = new URLSearchParams({ organization_id: orgId, from: range.from, to: range.to });
  if (filters.projectId) params.set("project_id", filters.projectId);
  if (filters.eventType) params.set("event_type", filters.eventType);
  return `/api/v1/${format === "ics" ? "calendar.ics" : "calendar"}?${params.toString()}`;
}

/** Enlace al documento, abierto en la página que respalda el evento. */
export function eventDocumentHref(event: CalendarEvent): string {
  const base = `/documents/${encodeURIComponent(event.document.id)}`;
  return event.page ? `${base}?page=${event.page}` : base;
}

const ERROR_MESSAGES: Record<string, string> = {
  INVALID_DATE: "Una de las fechas del rango no es válida.",
  INVALID_DATE_RANGE: "La fecha de inicio no puede ser posterior a la de término.",
  DATE_RANGE_TOO_LARGE: "Son demasiados días de una vez (el máximo es 400 días).",
  UNKNOWN_EVENT_TYPE: "El tipo de evento elegido no existe.",
  PROJECT_NOT_FOUND: "El proyecto no existe o no tienes acceso a él.",
  INSUFFICIENT_SCOPE: "Tu cuenta no tiene permiso para esto. Pídeselo a un administrador.",
};

export function calendarErrorMessage(status: number, detail: unknown, action: "load" | "ics" = "load"): string {
  if (typeof detail === "string" && ERROR_MESSAGES[detail]) return ERROR_MESSAGES[detail];
  if (status === 429) return "Demasiadas consultas seguidas. Espera un momento y vuelve a intentar.";
  if (status === 401) return "Tu sesión expiró. Vuelve a iniciar sesión.";
  if (status === 403)
    return action === "ics"
      ? "No tienes permiso para exportar el calendario de esta organización."
      : "No tienes permiso para ver el calendario de esta organización.";
  return action === "ics"
    ? "No se pudo descargar el archivo .ics. Prueba de nuevo en un momento."
    : "No se pudo cargar el calendario. Prueba de nuevo en un momento.";
}
