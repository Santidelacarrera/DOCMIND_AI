// Helpers for the advanced exports (M16): the document list and an extraction as CSV, XLSX, DOCX or PDF.
// Pure functions (no React) so `npm run test:unit` can exercise them with Node's test runner; the
// download itself (downloadExport) takes the fetch function and the DOM hooks it needs.

export type ListExportFormat = "csv" | "xlsx" | "docx" | "pdf";
export type ExtractionExportFormat = "json" | ListExportFormat;

export const LIST_EXPORT_FORMATS: Array<{ format: ListExportFormat; label: string }> = [
  { format: "csv", label: "CSV" },
  { format: "xlsx", label: "XLSX (Excel)" },
  { format: "docx", label: "DOCX (Word)" },
  { format: "pdf", label: "PDF" },
];

export const EXTRACTION_EXPORT_FORMATS: Array<{ format: ExtractionExportFormat; label: string }> = [
  { format: "json", label: "JSON" },
  ...LIST_EXPORT_FORMATS,
];

/** The filters of the document list that the export also takes (the trash is never exported). */
export type DocumentFilters = {
  q?: string;
  status?: string;
  category?: string;
  projectId?: string;
  tag?: string;
  rut?: string;
  folio?: string;
  field?: string;
  value?: string;
  amountMin?: string;
  amountMax?: string;
  dateFrom?: string;
  dateTo?: string;
};

const FILTER_PARAMS: Array<[keyof DocumentFilters, string]> = [
  ["q", "q"],
  ["status", "status"],
  ["category", "category"],
  ["projectId", "project_id"],
  ["tag", "tag"],
  ["rut", "rut"],
  ["folio", "folio"],
  ["field", "field"],
  ["value", "value"],
  ["amountMin", "amount_min"],
  ["amountMax", "amount_max"],
  ["dateFrom", "date_from"],
  ["dateTo", "date_to"],
];

/** Query parameters of GET /api/v1/documents for these filters (blank ones left out). */
export function documentFilterParams(orgId: string, filters: DocumentFilters): URLSearchParams {
  const params = new URLSearchParams({ organization_id: orgId });
  for (const [key, name] of FILTER_PARAMS) {
    const value = (filters[key] ?? "").trim();
    if (value) params.set(name, value);
  }
  return params;
}

export function documentsExportPath(orgId: string, filters: DocumentFilters, format: ListExportFormat): string {
  const params = documentFilterParams(orgId, filters);
  params.set("format", format);
  return `/api/v1/documents/export?${params.toString()}`;
}

export function extractionExportPath(documentId: string, orgId: string, format: ExtractionExportFormat): string {
  const params = new URLSearchParams({ organization_id: orgId, format });
  return `/api/v1/documents/${encodeURIComponent(documentId)}/export?${params.toString()}`;
}

/**
 * The file name a Content-Disposition header gives (RFC 6266: filename* first, then filename), reduced
 * to a plain name: no path, no control characters. Falls back when the header is missing or unusable.
 */
export function filenameFromDisposition(header: string | null | undefined, fallback: string): string {
  if (!header) return fallback;
  let name = "";
  const extended = /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(header);
  if (extended) {
    try {
      name = decodeURIComponent(extended[1].trim());
    } catch {
      name = "";
    }
  }
  if (!name) {
    const plain = /filename\s*=\s*"([^"]*)"|filename\s*=\s*([^;]+)/i.exec(header);
    name = (plain?.[1] ?? plain?.[2] ?? "").trim();
  }
  name = name.replace(/[\u0000-\u001f\u007f]/g, "").split(/[\\/]/).pop()?.trim() ?? "";
  return name && name !== "." && name !== ".." ? name.slice(0, 200) : fallback;
}

const EXPORT_ERRORS: Record<string, string> = {
  RUT_INVALID: "El RUT del filtro no es válido (revisa el dígito verificador).",
  AMOUNT_RANGE_INVALID: "El monto desde no puede ser mayor que el monto hasta.",
  DATE_RANGE_INVALID: "La fecha desde no puede ser posterior a la fecha hasta.",
  EXTRACTION_NOT_FOUND: "Este documento aún no tiene una extracción completada para exportar.",
  DOCUMENT_NOT_FOUND: "No se encontró el documento (puede haber sido eliminado).",
  RATE_LIMITED: "Demasiadas exportaciones seguidas. Espera un minuto y vuelve a intentarlo.",
  RATE_LIMIT_UNAVAILABLE: "El servicio no está disponible en este momento. Intenta de nuevo en unos minutos.",
};

/** What to tell the user when an export request fails. */
export function exportErrorMessage(status: number, detail: unknown): string {
  if (typeof detail === "string" && EXPORT_ERRORS[detail]) return EXPORT_ERRORS[detail];
  if (status === 401) return "Tu sesión expiró. Inicia sesión de nuevo para exportar.";
  if (status === 403) return "No tienes permiso para exportar en esta organización.";
  if (status === 404) return "No se encontró lo que intentas exportar.";
  if (status === 422) return "Revisa los filtros o el formato elegido.";
  if (status === 429) return EXPORT_ERRORS.RATE_LIMITED;
  if (status >= 500) return "No se pudo generar el archivo. Intenta de nuevo en unos minutos.";
  return "No se pudo exportar.";
}

export type ExportResult = { filename: string; truncated: boolean; rows: number | null };

type Fetcher = (path: string) => Promise<Response>;
type Saver = (blob: Blob, filename: string) => void;

/** Fetch an export and hand the file to ``save``; throws an Error with a user-facing message on failure. */
export async function downloadExport(
  fetcher: Fetcher,
  path: string,
  fallbackName: string,
  save: Saver,
): Promise<ExportResult> {
  let response: Response;
  try {
    response = await fetcher(path);
  } catch {
    throw new Error("No se pudo conectar con el servidor para exportar.");
  }
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: unknown };
    throw new Error(exportErrorMessage(response.status, body.detail));
  }
  const filename = filenameFromDisposition(response.headers.get("Content-Disposition"), fallbackName);
  save(await response.blob(), filename);
  const rows = Number.parseInt(response.headers.get("X-Export-Rows") ?? "", 10);
  return {
    filename,
    truncated: response.headers.get("X-Export-Truncated") === "true",
    rows: Number.isFinite(rows) ? rows : null,
  };
}

/** Browser save: a temporary object URL clicked through an <a download>. */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
