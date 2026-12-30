import { fixtures as base } from "./base.mjs";
import { fixtures as previas } from "./previas.mjs";
export function fixtures(path, q, method) {
  if (path.includes("/documents/d2")) {
    const like = base(path.replace("/documents/d2", "/documents/d1"), q, method);
    if (/documents\/d2$/.test(path)) return { ...like, id: "d2", category_source: "manual" };
    if (path.endsWith("/extraction")) return { ...like, fields: [], review: { status: "pending", pending_fields: [], approved_at: null }, validation_issues: [{ field: null, rule: "schema", message: "'monto_total' is a required property" }, { field: null, rule: "low_ocr_confidence", message: "x" }] };
    return like;
  }
  const r = previas(path, q, method);
  if (path.endsWith("/billing/plans")) {
    const todos = { extraction: "Lectura de datos con respaldo en el documento", review: "Revisión de los datos dudosos", export: "Exportación a Excel, CSV y JSON" };
    const pro = { ...todos, summaries: "Resúmenes de documentos", entities: "Montos, fechas y RUT de cada documento", comparison: "Comparación de documentos", webhooks: "Webhooks", api_keys: "Claves de API" };
    return { features_enforced: true, plans: r.plans.map((p, i) => ({ ...p, feature_labels: i < 2 ? todos : pro })) };
  }
  return r;
}
