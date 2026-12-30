// What the review bar of a document says. Without React, so it can be tested with node --test.
import { count, fieldLabel } from "./fieldLabels.ts";

export type ValidationIssue = { field?: string | null; rule?: string; message?: string; fields?: string[] };

/** The title of the bar. It never says that everything is confirmed: a value can be unchecked without being doubtful. */
export function reviewHeading(status: string, doubtful: number): string {
  if (status === "approved") return "Revisado y aprobado";
  return doubtful > 0 ? `${count(doubtful, "dato", "datos")} por confirmar` : "Falta aprobar";
}

const REQUIRED = /^'(.+)' is a required property$/;

/** The remarks that belong to no value on screen (a total that was required and never appeared), once each. */
export function looseRemarks(issues: ValidationIssue[], fieldNames: string[]): string[] {
  const remarks = issues.flatMap((issue) => {
    const field = issue.field || null;
    if (field && fieldNames.some((name) => field === name || field.startsWith(`${name}.`))) return [];
    if (issue.rule === "low_ocr_confidence") {
      // An empty list means that no value came from the bad scan: the API keeps it only as a record.
      return issue.fields?.length === 0 ? [] : ["El escaneo se lee mal"];
    }
    const missing = REQUIRED.exec(issue.message ?? "")?.[1];
    if (missing) return [`Falta: ${fieldLabel(missing)}`];
    return [field ? `Revisa: ${fieldLabel(field)}` : "La lectura no calza con la lista de datos"];
  });
  return [...new Set(remarks)];
}
