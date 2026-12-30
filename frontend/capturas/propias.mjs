// Oficina ficticia "o1" (llena), "o2" (recién creada) y "o3" (la persona es solo miembro).
const PEOPLE = [
  { user_id: "u1", email: "camila@estudio.example", role: "OWNER" },
  { user_id: "u2", email: "rodrigo.paredes@estudio.example", role: "ADMIN" },
  { user_id: "u3", email: "fernanda@estudio.example", role: "MEMBER" },
  { user_id: "u4", email: "practica-contabilidad@estudio.example", role: "VIEWER" },
];
const t = (type, extra = {}) => ({ type, ...extra });
const props = {
  rut_emisor: { type: "string", title: "RUT del emisor", format: "cl-rut", "x-normalize": "rut", "x-min-confidence": 0.85 },
  folio: { type: "string", title: "Folio", "x-normalize": "trim", "x-min-confidence": 0.9 },
  fecha_emision: { type: ["string", "null"], title: "Fecha de emisión", format: "date", "x-normalize": "date" },
  monto_total: { type: "number", title: "Monto total", minimum: 0, "x-normalize": "amount" },
  forma_pago: { type: ["string", "null"], title: "Forma de pago", enum: ["Contado", "Crédito", null] },
};
const schema = (p) => ({ type: "object", properties: p, required: Object.keys(p), additionalProperties: false });
const plain = (names) => schema(Object.fromEntries(names.map((n) => [n, { type: ["string", "null"] }])));
const cand = { category: "orden_compra", label: "Orden de compra", hits: 2, min_hits: 2, priority: 5, matched_keywords: ["orden de compra", "plazo de entrega"] };
const log = (action, target_type, target_id, created_at) => ({ action, target_type, target_id, created_at });
const id = (n) => `3f2a91c4-0000-4000-8000-00000000000${n}`;
const LOGS = [
  log("extraction.edit", "extraction_field", id(1), "2026-12-29T14:30:00Z"),
  log("document.upload", "document", "d1", "2026-12-29T14:12:00Z"),
  log("automation.add_tag", "document", "d2", "2026-12-29T14:11:00Z"),
  log("document.upload", "document", "d2", "2026-12-29T14:10:00Z"),
  log("login", "user", id(2), "2026-12-29T12:02:00Z"),
  log("project.member.grant", "project", "p1", "2026-12-28T20:40:00Z"),
  log("documents.export", "organization", "o1", "2026-12-28T20:15:00Z"),
  log("document.delete", "document", id(3), "2026-12-28T19:58:00Z"),
  log("approval_request.approved", "approval_request", id(4), "2026-12-28T19:41:00Z"),
  log("invitation.create", "invitation", id(5), "2026-12-26T13:20:00Z"),
  log("algo.nuevo", "document", "d6", "2026-12-26T13:05:00Z"),
];
const job = (job_id, document_id, filename, status, created_at, attempt = 1, failure_code = null) => ({ job_id, document_id, filename, status, attempt, failure_code, created_at });
export function fixtures(path, q, method) {
  const org = q.get("organization_id");
  const is = (re) => re.test(path);
  if (is(/\/organizations$/)) return [
    { id: "o1", name: "Estudio de ejemplo", role: "OWNER" },
    { id: "o2", name: "Oficina recién creada", role: "OWNER" },
    { id: "o3", name: "Oficina de otra persona", role: "MEMBER" },
  ];
  const fresh = org === "o2", guest = org === "o3";
  if (is(/members$/) && is(/projects/)) return [{ user_id: "u3", access: "write" }, { user_id: "u4", access: "read" }];
  if (is(/\/members$/)) return guest ? [] : fresh ? PEOPLE.slice(0, 1) : PEOPLE;
  if (is(/\/invitations$/)) return fresh || guest ? [] : [
    { id: "i1", email: "marcela.soto@estudio.example", role: "MEMBER", status: "PENDING", created_at: "2026-12-28T13:00:00Z", expires_at: "2026-12-31T13:00:00Z" },
    { id: "i2", email: "fernanda@estudio.example", role: "MEMBER", status: "ACCEPTED", created_at: "2026-11-03T13:00:00Z", expires_at: "2026-11-06T13:00:00Z" },
  ];
  if (is(/\/summarize$/)) return { summary: "Diciembre junta compras de madera, terciado y ferretería a dos proveedores.\nLa factura más alta es la 1846, por $592.073, y vence el 17 de enero de 2027.\nLa póliza de incendio de la bodega cubre hasta junio." };
  if (is(/\/projects$/)) return fresh ? [] : [
    { id: "p1", name: "Ferretería El Roble", description: "Compras y ventas de 2026" },
    { id: "p2", name: "Panadería Los Aromos", description: null },
    { id: "p3", name: "Contratos 2026", description: "Arriendos, aseo y seguros" },
    { id: "p4", name: "Causa C-0000-2026 (ejemplo)", description: null },
  ];
  if (fresh && is(/\/documents$/)) return [];

  if (is(/classification\/rules$/)) return {
    rules: fresh ? [] : [
      { id: "r1", category: "orden_compra", label: "Orden de compra", keywords: ["orden de compra", "o/c n°", "plazo de entrega"], min_hits: 2, priority: 5, active: true, created_at: "", updated_at: "" },
      { id: "r2", category: "guia_despacho", label: "Guía de despacho", keywords: ["guía de despacho electrónica"], min_hits: 1, priority: 0, active: true, created_at: "", updated_at: "" },
      { id: "r3", category: "liquidacion", label: "Liquidación de sueldo", keywords: ["liquidación de sueldo", "total haberes", "líquido a pagar"], min_hits: 1, priority: 0, active: false, created_at: "", updated_at: "" },
    ],
    builtin_categories: ["invoice", "contract", "policy", "financial_report", "receipt", "technical", "spreadsheet", "presentation", "general"],
    limits: { max_rules: 100, max_keywords: 50, max_keyword_chars: 80, min_hits: [1, 20], priority: [-100, 100] },
  };
  if (is(/classification\/review$/)) return fresh ? { items: [], total: 0, limit: 25, offset: 0, next_offset: null } : {
    items: [
      { document_id: "d7", filename: "scan0043.pdf", project_id: "p2", category: "general", category_source: "builtin", tags: [], created_at: "2026-12-26T12:00:00Z" },
      { document_id: "d9", filename: "nota-venta-y-despacho-diciembre-bodega-norte.pdf", project_id: "p1", category: "orden_compra", category_source: "org_rule", tags: [], created_at: "2026-12-24T12:00:00Z" },
    ], total: 2, limit: 25, offset: 0, next_offset: null };
  if (is(/classification\/test$/)) return {
    document_id: "d1", filename: "factura-1846-maderas-del-sur.pdf",
    current: { category: "invoice", source: "builtin", needs_review: false },
    result: { category: "orden_compra", source: "org_rule", needs_review: false, tags: [], matched_keywords: ["orden de compra", "plazo de entrega"], candidates: [cand, { ...cand, category: "guia_despacho", label: "Guía de despacho", hits: 1, priority: 0, matched_keywords: ["guía de despacho electrónica"] }], reason: "org_rule" },
    proposed_rule: { category: "orden_compra", hits: 2, min_hits: 2, matched_keywords: ["orden de compra", "plazo de entrega"], reaches_min_hits: true, wins: true },
    pages_looked_at: 1, manual_kept: false };
  if (is(/classification\/reclassify$/)) return { processed: 148, changed: 6, needs_review: 2, skipped_unprocessed: 1, skipped_unknown_source: 11, skipped_approval_flow: 3, has_more: false, next_offset: null, limit: 2000 };

  if (is(/\/schemas$/)) return fresh ? [] : [
    { id: "s1", name: "Factura de compra", description: "Lo que pide contabilidad cada mes", active: true },
    { id: "s2", name: "Contrato de arriendo", description: null, active: true },
  ];
  if (is(/schemas\/s1\/versions$/)) return [{ id: "sv2", version: 2, json_schema: schema(props) }, { id: "sv1", version: 1, json_schema: plain(["rut_emisor", "folio"]) }];
  if (is(/schemas\/s2\/versions$/)) return [{ id: "sv3", version: 1, json_schema: plain(["arrendador", "arrendatario", "renta_mensual", "fecha_vencimiento"]) }];
  if (is(/schemas\/templates$/)) return [
    { id: "invoice", json_schema: plain(["invoice_number", "issue_date", "total_amount"]) },
    { id: "dte_cl", json_schema: plain(["tipo_dte", "folio", "fecha_emision", "emisor_rut", "receptor_rut", "monto_neto", "iva", "monto_total"]) },
    { id: "contract", json_schema: plain(["counterparty", "effective_date"]) },
    { id: "policy", json_schema: plain(["policy_number"]) },
    { id: "receipt", json_schema: plain(["receipt_number"]) },
  ];
  if (is(/schemas\/preview$/)) return { valid: true, problems: [], strict_output: true, document: q.get("document_id") ? {
    document_id: "d1", filename: "factura-1846-maderas-del-sur.pdf", run_id: "r1", requires_review: true, missing: ["forma_pago"], document_issues: [],
    fields: [
      { name: "rut_emisor", value: "77.777.777-7", normalized_value: "77777777-7", normalization: "rut", confidence: 0.97, review_threshold: 0.85, issues: [] },
      { name: "folio", value: "1846", normalized_value: "1846", normalization: "trim", confidence: 0.58, review_threshold: 0.9, issues: [{ field: "folio", rule: "low_confidence", message: "x" }] },
      { name: "fecha_emision", value: "18 de diciembre de 2026", normalized_value: "2026-12-18", normalization: "date", confidence: 0.95, review_threshold: 0.7, issues: [] },
      { name: "monto_total", value: "592.073", normalized_value: 592073, normalization: "amount", confidence: 0.98, review_threshold: 0.7, issues: [] },
    ] } : null };

  if (is(/automations\/rules$/)) return {
    items: fresh ? [] : [
      { id: "a1", name: "Facturas grandes", event: "document.processed", conditions: [t("category", { equals: "invoice" }), t("field", { field: "monto_total", op: "gt", number: 500000 })], actions: [t("add_tag", { tag: "grande" }), t("request_approval", { workflow_id: "w1" })], project_id: "p1", active: true, created_at: null, updated_at: null },
      { id: "a2", name: "Lecturas dudosas", event: "document.processed", conditions: [t("low_confidence", { min_fields: 2 })], actions: [t("add_tag", { tag: "revisar" })], project_id: null, active: true, created_at: null, updated_at: null },
      { id: "a3", name: "Aviso a contabilidad", event: "approval.completed", conditions: [t("approval_outcome", { equals: "approved" })], actions: [t("send_webhook", { webhook_id: "h1" })], project_id: null, active: false, created_at: null, updated_at: null },
    ],
    limits: { active_rules: 20, rules: 100, actions_per_rule: 10, conditions_per_rule: 10 },
  };
  if (is(/automations\/rules\/a1\/test$/)) return { in_scope: true, would_run: false, conditions: [{ index: 0, type: "category", matched: true, reason: "CATEGORY_MATCH" }, { index: 1, type: "field", matched: false, reason: "FIELD_NO_MATCH" }], actions: [] };
  if (is(/automations\/runs$/)) {
    const run = (rid, rule_name, document_id, filename, status, detail, created_at) => ({ id: rid, rule_id: "a1", rule_name, document_id, filename, event: "document.processed", status, detail, created_at });
    const items = fresh ? [] : [
      run("x1", "Facturas grandes", "d1", "factura-1846-maderas-del-sur.pdf", "ok", "add_tag:TAGGED; request_approval:APPROVAL_REQUESTED", "2026-12-29T14:13:00Z"),
      run("x2", "Lecturas dudosas", "d1", "factura-1846-maderas-del-sur.pdf", "ok", "add_tag:TAGGED", "2026-12-29T14:13:00Z"),
      run("x3", "Facturas grandes", "d2", "F33_1207_distribuidora-lonquen.xml", "skipped", "conditions: field:FIELD_NO_MATCH", "2026-12-29T14:11:00Z"),
      run("x4", "Facturas grandes", "d6", "poliza-incendio-bodega.pdf", "failed", "add_tag:TAGGED; request_approval:APPROVAL_WORKFLOW_NOT_FOUND", "2026-12-26T16:22:00Z"),
    ];
    return { items, total: items.length, limit: 20, offset: 0, next_offset: null };
  }
  if (is(/approvals\/workflows$/)) return fresh ? [] : [{ id: "w1", name: "Facturas sobre medio millón" }];
  if (is(/\/webhooks$/)) return fresh ? [] : [{ id: "h1", url: "https://contabilidad.example/avisos", active: true }];

  if (is(/audit-logs$/)) return fresh || guest ? [] : LOGS;
  if (is(/\/jobs$/)) return fresh || guest ? [] : [
    job("j1", "d4", "boleta-luz-noviembre.jpg", "OCR_PROCESSING", "2026-12-29T14:15:00Z"),
    job("j2", "d1", "factura-1846-maderas-del-sur.pdf", "COMPLETED", "2026-12-29T14:12:00Z"),
    job("j3", "d7", "scan0043.pdf", "FAILED", "2026-12-26T12:00:00Z", 3, "PDF_ENCRYPTED"),
  ];
  return undefined;
}
