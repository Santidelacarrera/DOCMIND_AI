// Datos de ejemplo del grupo «dia». Todo es inventado.
const cite = (document_id, document, page, excerpt, extra = {}) => ({ document_id, document, page, excerpt, document_version: 1, ...extra });
const arriendo = cite("d3", "arriendo-local-irarrazaval.pdf", 4, "Al término del plazo, el contrato se renovará por períodos iguales y sucesivos, salvo que una de las partes comunique a la otra su voluntad de no renovar, por carta certificada enviada con a lo menos sesenta días de anticipación al vencimiento del período en curso.");
const f1846 = cite("d1", "factura-1846-maderas-del-sur.pdf", 1, "Monto neto 497.540  I.V.A. 19% 94.533  Total 592.073");
const f1790 = cite("d9", "factura-1790-maderas-del-sur.pdf", 1, "Monto neto 184.034  I.V.A. 19% 34.966  Total 219.000");
const convs = [
  { id: "c1", project_id: null, messages: 6, created_at: "2026-12-29T14:50:00Z", updated_at: "2026-12-29T15:04:00Z" },
  { id: "c2", project_id: "p3", messages: 2, created_at: "2026-12-28T20:10:00Z", updated_at: "2026-12-28T20:14:00Z" },
  { id: "c3", project_id: null, messages: 0, created_at: "2026-12-23T12:00:00Z", updated_at: "2026-12-23T12:00:00Z" },
];
const turns = [
  { seq: 1, role: "user", text: "¿Con cuánto tiempo aviso si no quiero renovar el arriendo del local?" },
  { seq: 2, role: "assistant", text: "Con sesenta días de anticipación al vencimiento del período, por carta certificada. [1]", abstained: false, citations: [arriendo], conflicts: [] },
  { seq: 3, role: "user", text: "¿Cuánto le compramos a Maderas del Sur en diciembre?" },
  { seq: 4, role: "assistant", text: "Suman $811.073 con IVA en dos facturas: la 1846 por $592.073 [1] y la 1790 por $219.000. [2]", abstained: false, citations: [f1846, f1790, cite("d2", "F33_1207_distribuidora-lonquen.xml", 1, "Folio 1207  Emisor Distribuidora Lonquén (ejemplo)  RUT 88.888.888-8"), cite("d5", "factura-0932-molino-san-jose.pdf", 2, "Folio 932  Total 148.750")], conflicts: [{ kind: "amount", sources: [] }], tables: [{ title: "Facturas de Maderas del Sur", columns: ["folio", "fecha_emision", "monto_neto", "iva", "monto_total"], rows: [["1846", "2026-12-18", "497.540", "94.533", "592.073"], ["1790", "2026-12-03", "184.034", "34.966", "219.000"]] }] },
  { seq: 5, role: "user", text: "¿Quién paga las contribuciones?" },
  { seq: 6, role: "assistant", text: "No encuentro información suficiente en los documentos autorizados para responder con respaldo.", abstained: true, citations: [], conflicts: [] },
];
const step = (index, tool, label, status, extra = {}) => ({ index, tool, label, sensitive: false, arguments: {}, status, error: null, summary: null, table: null, citations: [], hidden: false, excel_available: false, pending_action: null, ...extra });
const plan = { id: "pl1", status: "awaiting_confirmation", order: "Suma las facturas de Maderas del Sur, déjalas en Excel y elimina el escaneo repetido", planner: "model", mode: "sync", warnings: [], error: null, current_step: 2, progress: { done: 2, total: 3 }, created_at: "2026-12-29T15:10:00Z", steps: [
  step(0, "aggregate_amounts", "Sumar montos", "done", { summary: "Dos facturas suman $811.073 con IVA.", table: { title: "Montos", columns: ["documento", "folio", "fecha_emision", "monto_total"], rows: [["factura-1846-maderas-del-sur.pdf", "1846", "2026-12-18", "592.073"], ["factura-1790-maderas-del-sur.pdf", "1790", "2026-12-03", "219.000"]], total_rows: 2 } }),
  step(1, "generate_excel", "Generar Excel", "done", { summary: "Planilla con 2 filas.", excel_available: true }),
  step(2, "delete_document", "Eliminar documento (requiere confirmacion)", "awaiting_confirmation", { sensitive: true, pending_action: { id: "pa1", status: "pending", summary: "Eliminar el documento 'scan0043.pdf' de la organización.", expires_at: "2026-12-29T15:25:00Z" } }),
] };
const scoped = (mode, extra) => ({ mode, answer_mode: "extractive", abstained: false, message: null, dropped_claims: 1, scope: { type: "documents", project_id: null, documents: [] }, ...extra });
const answers = {
  compare: scoped("compare", { columns: [
    { document_id: "d3", document: "arriendo-local-irarrazaval.pdf", abstained: false, answer: "Sesenta días antes del vencimiento, por carta certificada.", citations: [arriendo] },
    { document_id: "d10", document: "arriendo-bodega-quilicura.pdf", abstained: false, answer: "Treinta días antes, por correo electrónico.", citations: [cite("d10", "arriendo-bodega-quilicura.pdf", 3, "Cualquiera de las partes podrá poner término al contrato dando aviso por correo electrónico con treinta días de anticipación.")] },
    { document_id: "d6", document: "poliza-incendio-bodega.pdf", abstained: true, answer: "No encuentro información suficiente en este documento.", citations: [] },
  ] }),
  contradictions: scoped("contradictions", { contradictions: [{ kind: "value_mismatch", method: "structured_values", needs_human_review: true, sides: [{ claim: "", citation: arriendo }, { claim: "", citation: cite("d11", "anexo-arriendo-irarrazaval.pdf", 1, "Las partes acuerdan que el aviso de no renovación deberá enviarse con noventa días de anticipación.", { page_basis: "estimated" }) }] }] }),
  obligations: scoped("obligations", { obligations: [{ document_id: "d3", document: "arriendo-local-irarrazaval.pdf", abstained: false, items: [
    { text: "Pagar la renta dentro de los primeros cinco días de cada mes.", deadline: "Primeros cinco días de cada mes", responsible: "Arrendataria", method: "rules", citation: cite("d3", "arriendo-local-irarrazaval.pdf", 2, "") },
    { text: "Restituir el inmueble al término del contrato.", deadline: "2027-02-28", responsible: null, method: "rules", citation: cite("d3", "arriendo-local-irarrazaval.pdf", 6, "") } ] },
    { document_id: "d6", document: "poliza-incendio-bodega.pdf", abstained: true, items: [] }] }),
};
export function fixtures(path, q, method) {
  const is = (re) => re.test(path);
  const empty = globalThis.__vacio === true;
  if (is(/\/conversations\/c\d$/) && method === "DELETE") return undefined; // 404: así se ve la falla al borrar
  if (is(/\/conversations$/)) return method === "POST" ? { id: "c9", project_id: null, messages: 0, updated_at: "2026-12-29T16:00:00Z" } : empty ? [] : convs;
  if (is(/\/conversations\/c1$/)) return { ...convs[0], turns };
  if (is(/\/conversations\/c[239]$/)) return { ...convs[1], turns: [] };
  if (is(/assistant\/plans$/)) return method === "POST" ? plan : empty ? [] : [{ id: "pl1", status: "awaiting_confirmation", order_preview: plan.order, progress: plan.progress, created_at: plan.created_at }, { id: "pl0", status: "completed", order_preview: "Resume los contratos de arriendo", progress: { done: 1, total: 1 }, created_at: "2026-12-22T13:30:00Z" }];
  if (is(/assistant\/plans\/pl[01]$/)) return plan;
  if (is(/\/ask$/) && method === "POST") return { answer: turns[1].text, abstained: false, citations: [arriendo], conflicts: [] };
  if (is(/ask\/multidoc$/)) return answers[globalThis.__modo ?? "compare"];
  const cola = [
    { document_id: "d5", filename: "factura-0932-molino-san-jose.pdf", run_id: "r2", issue_count: 1, flagged_fields: ["rut_emisor"], created_at: "2026-12-27T13:04:00Z" },
    { document_id: "d8", filename: "balance-8-columnas-2025.xlsx", run_id: "r3", issue_count: 0, flagged_fields: ["fecha", "iva", "monto_neto", "monto_total", "razon_social"], created_at: "2026-12-28T10:30:00Z" },
    { document_id: "d1", filename: "factura-1846-maderas-del-sur.pdf", run_id: "r1", issue_count: 2, flagged_fields: ["fecha_vencimiento", "folio"], created_at: "2026-12-29T14:13:00Z" },
  ];
  if (globalThis.__falla) {
    // Como lo ve quien no administra: sin consumo, nada por revisar, el plan en otra parte.
    if (is(/review\/queue$/)) return [];
    if (is(/\/usage$/)) return { consumption: {} };
    if (is(/\/organizations$/)) return [{ id: "o1", name: "Estudio de ejemplo", role: "viewer" }];
  }
  if (is(/review\/queue$/) && !empty) return cola;
  if (empty) {
    if (is(/\/documents$/) || is(/review\/queue$/) || is(/ask\/history$/) || is(/\/projects$/)) return [];
    if (is(/dashboard\/summary$/)) return { documents: { total: 0, completed: 0, processing: 0, failed: 0, pending_review: 0, total_pages: 0, storage_bytes: 0 }, queries_30d: 0, ai_cost_mtd_usd: 0, series_14d: [] };
  }
  return undefined;
}
