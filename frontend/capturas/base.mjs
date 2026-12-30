const org = { id: "o1", name: "Estudio de ejemplo", role: "owner" };
const P = [ { id: "p1", name: "Ferretería El Roble", description: null }, { id: "p2", name: "Panadería Los Aromos", description: null }, { id: "p3", name: "Contratos 2026", description: null } ];
const doc = (id, filename, category, status, pages, size, created_at, project_id, tags = [], failure_code = null) => ({ id, filename, mime_type: filename.endsWith(".pdf") ? "application/pdf" : filename.endsWith(".jpg") ? "image/jpeg" : "application/xml", size_bytes: size, pages, category, tags, tables_detected: 0, status, failure_code, created_at, deleted_at: null, project_id });
const D = [
  doc("d1", "factura-1846-maderas-del-sur.pdf", "invoice", "COMPLETED", 1, 184320, "2026-12-29T14:12:00Z", "p1", ["diciembre"]),
  doc("d2", "F33_1207_distribuidora-lonquen.xml", "invoice", "COMPLETED", 1, 9216, "2026-12-29T14:10:00Z", "p1", ["diciembre"]),
  doc("d3", "arriendo-local-irarrazaval.pdf", "contract", "COMPLETED", 12, 1887436, "2026-12-28T19:40:00Z", "p3"),
  doc("d4", "boleta-luz-noviembre.jpg", "receipt", "OCR_PROCESSING", 1, 2411724, "2026-12-29T14:15:00Z", "p2"),
  doc("d5", "factura-0932-molino-san-jose.pdf", "invoice", "COMPLETED", 2, 220160, "2026-12-27T13:02:00Z", "p2", ["diciembre"]),
  doc("d6", "poliza-incendio-bodega.pdf", "policy", "COMPLETED", 8, 912384, "2026-12-26T16:21:00Z", "p1"),
  doc("d7", "scan0043.pdf", null, "FAILED", 0, 5242880, "2026-12-26T12:00:00Z", "p2", [], "PDF_ENCRYPTED"),
  doc("d8", "balance-8-columnas-2025.xlsx", "spreadsheet", "COMPLETED", 3, 48128, "2026-12-22T15:30:00Z", "p1"),
];
const R = [
  { document_id: "d1", filename: D[0].filename, run_id: "r1", issue_count: 2, flagged_fields: ["folio", "fecha_vencimiento"], created_at: "2026-12-29T14:13:00Z" },
  { document_id: "d5", filename: D[4].filename, run_id: "r2", issue_count: 1, flagged_fields: ["rut_emisor"], created_at: "2026-12-27T13:04:00Z" },
];
const f = (id, name, value, confidence, extra = {}) => ({ id, name, value, original_value: value, confidence, manually_verified: false, needs_review: false, correction_reason: null, corrected_at: null, correction_count: 0, trust: "automatic_evidenced", evidence: { status: "located", document_id: "d1", page: 1, snippet: String(value) }, ...extra });
const text = `MADERAS DEL SUR LTDA. (EJEMPLO)
Giro: venta de maderas y materiales
Camino Los Pinos 0000, Temuco

R.U.T.: 77.777.777-7
FACTURA ELECTRONICA
N° 1846
S.I.I. - TEMUCO

Señor(es): Ferretería El Roble (ejemplo)
R.U.T.: 76.000.000-0
Fecha emisión: 18 de diciembre de 2026
Vencimiento: 17 de enero de 2027

Cant.  Detalle                         Precio      Total
40     Pino cepillado 2x4 x 3,20 m      3.890    155.600
12     Terciado estructural 15 mm      24.500    294.000
6      Caja tornillo volcanita          7.990     47.940

Monto neto      497.540
I.V.A. 19%       94.533
Total           592.073`;
export function fixtures(path, q, method) {
  const is = (re) => re.test(path);
  if (is(/auth\/me$/)) return { email: "camila@estudio.example", csrf_token: "x" };
  if (is(/sso\/providers$/)) return { oidc_enabled: false };
  if (is(/\/organizations$/)) return [org];
  if (is(/\/notifications/)) return { items: [], unread_count: 3, total: 0 };
  if (is(/\/projects$/)) return P;
  if (is(/\/schemas$/)) return [{ id: "s1", name: "Factura de compra" }];
  if (is(/schemas\/s1\/versions$/)) return [{ id: "sv1", version: 2 }];
  if (is(/review\/queue$/)) return R;
  if (is(/ask\/history$/)) return [ { id: "q1", question: "¿Cuánto le compramos a Maderas del Sur en diciembre?", created_at: "2026-12-29T15:00:00Z" }, { id: "q2", question: "¿Qué día vence el arriendo del local?", created_at: "2026-12-28T20:11:00Z" }, { id: "q3", question: "¿Hay multa por salir antes?", abstained: true, created_at: "2026-12-28T20:14:00Z" } ];
  if (is(/\/usage$/)) return { plan: "starter", limits: { name: "Starter" }, consumption: { documents: { used: 148, limit: 500, percent: 30, status: "ok" }, pages_per_month: { used: 412, limit: 500, percent: 82, status: "warning" }, storage_bytes: { used: 218103808, limit: 1073741824, percent: 20, status: "ok" }, queries_per_month: { used: 64, limit: 1000, percent: 6, status: "ok" }, users: { used: 4, limit: 10, percent: 40, status: "ok" } }, alerts: [{ resource: "pages_per_month", status: "warning", used: 412, limit: 500, percent: 82 }] };
  if (is(/dashboard\/summary$/)) return { documents: { total: 148, completed: 141, processing: 1, failed: 1, pending_review: 2, total_pages: 612, storage_bytes: 218103808 }, queries_30d: 64, ai_cost_mtd_usd: 1.84, series_14d: Array.from({ length: 14 }, (_, i) => ({ date: `2026-12-${String(16 + i).padStart(2, "0")}`, documents: [6, 9, 3, 0, 0, 14, 11, 8, 2, 0, 0, 5, 7, 12][i], queries: [2, 4, 1, 0, 0, 6, 8, 3, 0, 0, 0, 2, 5, 9][i] })) };
  if (is(/documents\/d1$/)) return { ...D[0], category_source: "rule", category_needs_review: false, protected: false };
  if (is(/documents\/d1\/status$/)) return { status: "COMPLETED" };
  if (is(/documents\/d1\/preview$/)) return { pages: [{ page_number: 1, text, ocr_used: true, ocr_confidence: 0.91 }] };
  if (is(/documents\/d1\/extraction$/)) return { run_id: "r1", requires_review: true, validation_issues: [], review: { status: "pending", pending_fields: ["folio", "fecha_vencimiento"], approved_at: null }, method: { kind: "rules", text_source: "ocr", confidence_calibrated: false }, model: null, fields: [
    f("f1", "rut_emisor", "77.777.777-7", 0.97), f("f2", "folio", "1846", 0.58, { needs_review: true, trust: "review_required", evidence: { status: "located", document_id: "d1", page: 1, snippet: "N° 1846" } }), f("f3", "fecha_emision", "2026-12-18", 0.95, { manually_verified: true, trust: "human_reviewed", evidence: { status: "located", document_id: "d1", page: 1, snippet: "18 de diciembre de 2026" } }), f("f4", "fecha_vencimiento", "2027-01-17", 0.61, { needs_review: true, trust: "review_required", evidence: { status: "located", document_id: "d1", page: 1, snippet: "17 de enero de 2027" } }), f("f5", "monto_neto", "497.540", 0.96), f("f6", "iva", "94.533", 0.96), f("f7", "monto_total", "592.073", 0.98, { original_value: "592.013", manually_verified: true, trust: "human_reviewed", correction_reason: "El 7 se leía como 1", corrected_at: "2026-12-29T14:30:00Z", correction_count: 1 }) ] };
  if (is(/documents\/d1\/entities$/)) return { entities: { tax_ids: [{ value: "77.777.777-7", page: 1 }], amounts: [{ value: "592.073", page: 1 }], dates: [{ value: "18 de diciembre de 2026", page: 1 }] } };
  if (is(/documents\/d1\/versions$/)) return [{ id: "v1", document_id: "d1", version: 1, checksum: "abc", created_at: "2026-12-29T14:12:00Z" }];
  if (is(/approvals\/requests$/)) return { total: 0, items: [] };
  if (is(/\/documents$/)) return q.get("vacio") ? [] : D;
  return undefined;
}
