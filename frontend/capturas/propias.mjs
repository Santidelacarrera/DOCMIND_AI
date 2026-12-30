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
    const todos = { pdf: "Documentos PDF", docx: "Documentos Word (.docx)", txt: "Archivos de texto (.txt y .md)", csv: "Planillas CSV", xlsx: "Planillas Excel (.xlsx)", pptx: "Presentaciones PowerPoint (.pptx)", image_ocr: "Lectura de escaneados e imágenes", extractive_ask: "Preguntas sobre tus documentos, con la cita de la fuente", exports: "Exportación de tus datos", auto_classification: "Clasificación automática de documentos" };
    const pro = { ...todos, api_keys: "API keys para conectar otros sistemas", entity_extraction: "Entidades de cada documento: RUT, montos, fechas y contactos", document_comparison: "Comparación de documentos", summarization: "Resúmenes de documentos", webhooks: "Webhooks: avisos automáticos a tus sistemas" };
    return { features_enforced: true, plans: r.plans.map((p, i) => ({ ...p, feature_labels: i < 2 ? todos : pro })) };
  }
  return r;
}
