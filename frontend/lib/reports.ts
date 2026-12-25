// Helpers for the Informes page (module M7): file names from the API response and error texts.

/** Error codes of POST /api/v1/reports mapped to messages for people. */
const REPORT_ERRORS: Record<string, string> = {
  REPORT_SCOPE_REQUIRED: "Elige un proyecto o al menos un documento.",
  REPORT_TOO_MANY_DOCUMENTS: "Un informe admite hasta 50 documentos.",
  REPORT_UNKNOWN_SECTION: "Una de las secciones no pertenece a la plantilla elegida.",
  REPORT_CUTOFF_OUT_OF_RANGE: "La fecha de corte no es válida.",
  PROJECT_NOT_FOUND: "El proyecto no existe o no tienes acceso a él.",
  DOCUMENT_NOT_FOUND: "Uno de los documentos no existe, fue eliminado o no tienes acceso a él.",
};

export function reportErrorMessage(status: number, detail: unknown): string {
  if (status === 429) return "Demasiadas solicitudes. Espera un momento y vuelve a intentarlo.";
  if (typeof detail === "string" && REPORT_ERRORS[detail]) return REPORT_ERRORS[detail];
  if (status === 401) return "Tu sesión expiró. Vuelve a iniciar sesión.";
  if (status === 403) return "No tienes permiso para generar informes en esta organización.";
  if (status === 422) return "Revisa los datos del informe: hay un valor fuera de los límites.";
  return "No se pudo generar el informe.";
}

/**
 * The file name to save a downloaded report as. Only the plain ASCII `filename="..."` the API
 * writes is used, reduced to letters, digits, dots and dashes; anything else falls back.
 */
export function reportFilename(contentDisposition: string | null, fallback: string): string {
  const match = /filename="([^"]+)"/.exec(contentDisposition ?? "");
  const cleaned = (match?.[1] ?? "").replace(/[^A-Za-z0-9._-]/g, "_").replace(/^\.+/, "");
  return cleaned && /\.(pdf|docx|json)$/.test(cleaned) ? cleaned : fallback;
}
