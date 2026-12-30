/** Formateadores y validadores regionales para Español de Chile (es-CL). */

const CLP_FORMATTER = new Intl.NumberFormat("es-CL", {
  style: "currency",
  currency: "CLP",
  maximumFractionDigits: 0,
});

const USD_FORMATTER = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: 0,
  maximumFractionDigits: 2,
});

const NUM_FORMATTER = new Intl.NumberFormat("es-CL");

const DATE_FORMATTER = new Intl.DateTimeFormat("es-CL", {
  day: "2-digit",
  month: "2-digit",
  year: "numeric",
});

const DATETIME_FORMATTER = new Intl.DateTimeFormat("es-CL", {
  day: "2-digit",
  month: "2-digit",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});

export const USD_TO_CLP_REF = 950;

export function formatCLP(amount: number | null | undefined): string {
  if (amount === null || amount === undefined || Number.isNaN(amount)) return "—";
  const pesos = Math.round(amount);
  return pesos < 0 ? `-${CLP_FORMATTER.format(-pesos)}` : CLP_FORMATTER.format(pesos);
}

export function formatUSD(amount: number | null | undefined): string {
  if (amount === null || amount === undefined || Number.isNaN(amount)) return "A medida";
  return `${USD_FORMATTER.format(amount)} USD`;
}

export function formatNumberCL(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "0";
  return NUM_FORMATTER.format(value);
}

const DATE_ONLY = /^(\d{4})-(\d{2})-(\d{2})$/;

/**
 * A date-only string ("2026-12-22", as the API returns invoice and contract dates) is a calendar
 * day, not an instant: `new Date("2026-12-22")` reads it as UTC midnight, which is the evening
 * before in Chile. Build it as local midnight instead. Strings with a time keep their own zone.
 */
function toDate(value: string | Date): Date {
  if (typeof value !== "string") return value;
  const day = DATE_ONLY.exec(value.trim());
  if (!day) return new Date(value);
  const [year, month, date] = [Number(day[1]), Number(day[2]) - 1, Number(day[3])];
  const local = new Date(year, month, date);
  // "2026-13-45" would roll over into another day: treat it as invalid, as new Date() does.
  const same = local.getFullYear() === year && local.getMonth() === month && local.getDate() === date;
  return same ? local : new Date(Number.NaN);
}

export function formatDateCL(value: string | Date | null | undefined): string {
  if (!value) return "—";
  const d = toDate(value);
  if (Number.isNaN(d.getTime())) return "—";
  return DATE_FORMATTER.format(d);
}

export function formatDateTimeCL(value: string | Date | null | undefined): string {
  if (!value) return "—";
  // A calendar day has no time: showing "00:00" would invent one.
  if (typeof value === "string" && DATE_ONLY.test(value.trim())) return formatDateCL(value);
  const d = toDate(value);
  if (Number.isNaN(d.getTime())) return "—";
  return DATETIME_FORMATTER.format(d);
}

export function formatBytesCL(bytes: number | null | undefined): string {
  if (!bytes || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const idx = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
  const val = bytes / 1024 ** idx;
  return `${val >= 10 ? val.toFixed(0) : val.toFixed(1).replace(".", ",")} ${units[idx]}`;
}

/** Digits and check letter only, without separators, spaces or leading zeros ("0 12.345.678-k" -> "12345678K"). */
function cleanRut(raw: string): string {
  return raw.replace(/[^0-9kK]/g, "").toUpperCase().replace(/^0+(?=.)/, "");
}

export function formatRutCL(raw: string): string {
  const clean = cleanRut(raw);
  if (clean.length < 2) return clean;
  const body = clean.slice(0, -1);
  const dv = clean.slice(-1);
  const formattedBody = body.replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  return `${formattedBody}-${dv}`;
}

export function validateRutCL(raw: string): boolean {
  const clean = cleanRut(raw);
  if (!/^\d{7,8}[0-9K]$/.test(clean)) return false;
  const body = clean.slice(0, -1);
  const dv = clean.slice(-1);
  let sum = 0;
  let factor = 2;
  for (let i = body.length - 1; i >= 0; i--) {
    sum += Number(body[i]) * factor;
    factor = factor === 7 ? 2 : factor + 1;
  }
  const rem = 11 - (sum % 11);
  const expected = rem === 11 ? "0" : rem === 10 ? "K" : String(rem);
  return dv === expected;
}

const STATUS_LABELS: Record<string, string> = {
  UPLOADED: "Subido",
  QUEUED: "En cola",
  PROCESSING: "Leyendo",
  OCR_PROCESSING: "Leyendo la imagen",
  EXTRACTING: "Sacando los datos",
  VALIDATING: "Comprobando",
  COMPLETED: "Listo",
  FAILED: "Con error",
  CANCELLED: "Cancelado",
};

export function translateStatus(status: string | null | undefined): string {
  if (!status) return "Pendiente";
  return STATUS_LABELS[status.toUpperCase()] ?? status;
}

// Why a document could not be read, for the codes someone can do something about.
const FAILURE_LABELS: Record<string, string> = {
  PDF_ENCRYPTED: "Tiene contraseña. Quítasela y súbelo de nuevo.",
  DOCUMENT_ENCRYPTED: "Tiene contraseña. Quítasela y súbelo de nuevo.",
  DOCX_ENCRYPTED: "Tiene contraseña. Quítasela y súbelo de nuevo.",
  PDF_PAGE_LIMIT_EXCEEDED: "Tiene demasiadas páginas. Divídelo y súbelo por partes.",
  DOCUMENT_HAS_NO_TEXT: "No se encontró texto. Prueba con una foto más nítida.",
  OCR_FAILED: "No se pudo leer la imagen. Prueba con una foto más nítida.",
  DOCUMENT_INVALID: "El archivo está dañado o no es del tipo que dice.",
  UNSUPPORTED_FILE_TYPE: "Este tipo de archivo no se puede leer.",
  PROCESSING_TIMEOUT: "La lectura tardó demasiado. Prueba a leerlo de nuevo.",
};

/** The code stays in view for anything else, so it can be passed on to whoever gives support. */
export function translateFailure(code: string): string {
  return Object.hasOwn(FAILURE_LABELS, code) ? FAILURE_LABELS[code] : `No se pudo leer (${code}).`;
}

const CATEGORY_LABELS: Record<string, string> = {
  invoice: "Factura",
  contract: "Contrato",
  policy: "Póliza",
  spreadsheet: "Planilla",
  presentation: "Presentación",
  financial_report: "Informe financiero",
  receipt: "Comprobante",
  technical: "Técnico",
  general: "General",
};

export function translateCategory(cat: string | null | undefined): string {
  if (!cat) return "Sin categoría";
  return CATEGORY_LABELS[cat.toLowerCase()] ?? cat;
}

const ROLE_LABELS: Record<string, string> = {
  OWNER: "Propietario",
  ADMIN: "Administrador",
  MEMBER: "Miembro",
  VIEWER: "Lector",
};

export function translateRole(role: string | null | undefined): string {
  if (!role) return "Miembro";
  return ROLE_LABELS[role.toUpperCase()] ?? role;
}
