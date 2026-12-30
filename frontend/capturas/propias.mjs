const orgs = [{ id: "o1", name: "Estudio de ejemplo", role: "OWNER" }, { id: "o2", name: "Oficina nueva", role: "OWNER" }];
const now = new Date();
const pad = (n) => String(n).padStart(2, "0");
const iso = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const day = (n) => iso(new Date(now.getFullYear(), now.getMonth(), n));
const plus = (n) => iso(new Date(now.getFullYear(), now.getMonth(), now.getDate() + n));
const month = (back) => iso(new Date(now.getFullYear(), now.getMonth() - back, 1)).slice(0, 7);
const cl = (s) => s.split("-").reverse().join("-");

const st = (count, total, o = {}) => ({ count, total, mean: count ? Math.round(total / count) : null, median: count ? Math.round((total / count) * 0.8) : null, min: count ? 18900 : null, max: count ? Math.round(total * 0.4) : null, low_confidence: 0, corrected: 0, credit_notes: 0, credit_notes_total: 0, ...o });
const totals = [2410500, 3120900, 1874300, 0, 4218700, 3630200, 2980400, 5107800, 4466100, 6204300, 5381900, 5938432];
const docs = [9, 12, 7, 0, 15, 13, 11, 17, 14, 19, 16, 18];
const monthly = totals.map((t, i) => ({ month: month(11 - i), ...st(docs[i], t, i === 11 ? { low_confidence: 3, corrected: 1 } : {}) }));
const finance = {
  currency: "CLP", filters: {}, kpis: st(154, 45741932, { low_confidence: 3, corrected: 2, credit_notes: 3, credit_notes_total: -412300, min: -214900, max: 2380000 }),
  monthly, undated: { ...st(2, 408500), included: true },
  top_suppliers: [
    { rut: "777777777", name: "Maderas del Sur Ltda.", share: 0.284, ...st(31, 12990700, { low_confidence: 2, corrected: 1 }) },
    { rut: "888888888", name: "Distribuidora Lonquén SpA", share: 0.196, ...st(44, 8965400) },
    { rut: "666666666", name: "Molino San José", share: 0.151, ...st(26, 6907000, { low_confidence: 1 }) },
    { rut: "555555555", name: "Transportes y Encomiendas Hermanos Riquelme Limitada", share: 0.08, ...st(12, 3659300) },
    { rut: "444444444", name: null, share: 0.021, ...st(3, 960600, { corrected: 1 }) },
  ],
  unidentified_supplier: st(4, 731200),
  distribution: { count: 151, credit_notes: 3, p10: 30000, p25: 90000, p50: 210000, p75: 420000, p90: 760000, iqr: 330000, lower_fence: -405000, upper_fence: 915000 },
  excluded: { not_clp: 1, ambiguous: 2, foreign_currency: 1, outside_date_range: 0, row_limit: 0 }, low_confidence_threshold: 0.7, truncated: false,
};
const out = [
  { document_id: "d1", filename: "factura-1846-maderas-del-sur.pdf", project_id: "p1", field: "monto_total", amount: 2380000, date: day(18), supplier_rut: "777777777", supplier_name: "Maderas del Sur Ltda.", low_confidence: true, corrected: false, direction: "high" },
  { document_id: "d5", filename: "factura-0932-molino-san-jose.pdf", project_id: "p2", field: "monto_total", amount: 1142000, date: null, supplier_rut: "666666666", supplier_name: "Molino San José", low_confidence: false, corrected: true, direction: "high" },
];
const ev = (role, label, value, snippet, page = 1) => ({ role, label, field: role, value, page, snippet });
const review = {
  documents_reviewed: 18, truncated: false, summary: { findings: 3, not_evaluable: 2, by_type: {} },
  findings: [
    { type: "folio_repetido", severity: "alta", message: "El folio 1846 del emisor 77.777.777-7 (DTE 33) aparece en 2 documentos.", documents: [
      { document_id: "d1", filename: "factura-1846-maderas-del-sur.pdf", project_id: "p1", evidence: [ev("folio", "folio", "1846", "N° 1846"), ev("emisor_rut", "RUT del emisor", "77.777.777-7", "R.U.T.: 77.777.777-7"), ev("fecha", "fecha de emisión", day(18), "18 de diciembre"), ev("total", "monto total", "592.073", "Total 592.073")] },
      { document_id: "d9", filename: "scan0051-maderas.pdf", project_id: "p1", evidence: [ev("folio", "folio", "1846", "FACTURA ELECTRONICA N° 1846", 2), ev("emisor_rut", "RUT del emisor", "77.777.777-7", "77.777.777-7", 2), ev("total", "monto total", "592.073", null, null)] } ] },
    { type: "iva_descuadre", severity: "alta", message: "El IVA $94.533 no es el 19 % del neto $479.540 ($91.113); diferencia $3.420, tolerancia ±$1.", documents: [
      { document_id: "d5", filename: "factura-0932-molino-san-jose.pdf", project_id: "p2", evidence: [ev("neto", "monto neto", 479540, "Monto neto 479.540"), ev("iva", "IVA", 94533, "I.V.A. 19% 94.533")] } ] },
    { type: "rut_invalido", severity: "media", message: "RUT del receptor 76.000.000-1: dígito verificador 1 no corresponde (módulo 11 da 0).", documents: [
      { document_id: "d2", filename: "F33_1207_distribuidora-lonquen.xml", project_id: "p1", evidence: [ev("receptor_rut", "RUT del receptor", "76.000.000-1", "<RUTRecep>76.000.000-1</RUTRecep>")] } ] },
  ],
  not_evaluable: [ { document_id: "d4", filename: "boleta-luz-noviembre.jpg", check: "iva", reason: "Falta el monto neto." }, { document_id: "d7", filename: "scan0043.pdf", check: "folio", reason: "El folio no tiene página ni fragmento que lo respalde." } ],
};
const sup = (emisor_rut, razon_social, documents, neto, exento = 0, o = {}) => ({ emisor_rut, razon_social, documents, credit_notes: 0, neto, iva: Math.round(neto * 0.19), exento, total: Math.round(neto * 1.19) + exento, missing: { neto: 0, iva: 0, exento: 0, total: 0 }, date_from: day(2), date_to: day(27), ...o });
const suppliers = { documents_reviewed: 18, truncated: false, documents_without_valid_issuer_rut: 1, documents_foreign_currency: 1, suppliers: [
  sup("77.777.777-7", "Maderas del Sur Ltda.", 6, 2140300, 0, { credit_notes: 1 }), sup("88.888.888-8", "Distribuidora Lonquén SpA", 7, 1690200, 84000, { missing: { neto: 0, iva: 2, exento: 0, total: 0 } }),
  sup("66.666.666-6", "Molino San José", 3, 803100, 0, { documents_foreign_currency: 1, foreign_currency: { USD: { documents: 1, total: 1250 } } }), sup("55.555.555-5", null, 1, 90200, 0, { date_from: day(12), date_to: day(12) }) ] };
const scope = { truncated: false, own_rut_configured: true, own_rut: "76.000.000-0", documents_reviewed: 18, documents_included: 14, excluded: { receptor_mismatch: 1, receptor_missing: 2, receptor_invalid: 1, purchase_invoice_not_own: 0 } };

const DIS = "Cada fila sale de un documento de DocuMind y cita su página y fragmento literal, o el campo extraído con su estado de verificación. Una sección sin datos lo indica; no se completa con supuestos.";
const sec = (id, title, description) => ({ id, title, description });
const templates = [
  { id: "ejecutivo", name: "Ejecutivo", description: "Documentos del alcance, categorías, estado de procesamiento y campos clave por documento.", disclaimer: DIS, sections: [sec("alcance", "Documentos del alcance", "Lista de documentos incluidos."), sec("categorias", "Categorías", "Documentos por categoría."), sec("procesamiento", "Estado de procesamiento", "Estados y fallas de procesamiento."), sec("campos_clave", "Campos clave por documento", "Campos extraídos con su verificación y evidencia.")] },
  { id: "vencimientos", name: "Vencimientos", description: "Fechas de vencimiento, pago y término de campos extraídos y del texto, ordenadas respecto de una fecha de corte.", disclaimer: DIS + " Las fechas numéricas se leen como día/mes/año.", sections: [sec("proximos", "Próximos 90 días", "Fechas entre el corte y 90 días después, en ventanas de 30, 60 y 90 días."), sec("vencidos", "Anteriores a la fecha de corte", "Fechas ya pasadas."), sec("posteriores", "Después de 90 días", "Fechas más lejanas."), sec("no_interpretadas", "Campos de fecha no interpretables", "Campos de fecha cuyo valor no es una fecha reconocible.")] },
  { id: "financiero", name: "Financiero", description: "Montos de campos extraídos por documento y totales por moneda.", disclaimer: DIS + " Este informe no es contabilidad oficial ni reemplaza la revisión de un contador: agrega montos tal como se extrajeron, y marca «No verificado» todo lo que no revisó una persona.", sections: [sec("montos", "Montos por documento", "Cada monto con su moneda, verificación y evidencia."), sec("totales", "Totales por moneda", "Sumas por moneda y campo, separando lo verificado.")] },
  { id: "auditoria", name: "Auditoría de extracción", description: "Campos, confianza, evidencia, correcciones y pendientes de revisión.", disclaimer: DIS, sections: [sec("resumen", "Resumen por documento", "Evidencia y revisión de cada documento."), sec("campos", "Campos extraídos", "Todos los campos con confianza y evidencia."), sec("correcciones", "Correcciones humanas", "Campos corregidos o confirmados por una persona."), sec("pendientes", "Pendientes de revisión", "Campos que esperan revisión humana.")] },
];
const report = { title: "Informe ejecutivo", template_name: "Ejecutivo", notes: "Falta la factura de noviembre de la distribuidora.", cutoff_date: plus(0), generated_at: now.toISOString(), disclaimer: DIS, scope: { kind: "project", project_name: "Ferretería El Roble", documents: 4, truncated: false, limit: 200 }, sections: [
  { id: "campos_clave", title: "Campos clave por documento", empty: false, blocks: [{ type: "table", columns: [["documento", "Documento"], ["campo", "Campo"], ["valor", "Valor"], ["verificacion", "Verificación"], ["pagina", "Página"], ["fragmento", "Fragmento literal"]].map(([key, label]) => ({ key, label })), items: [ { documento: "factura-1846-maderas-del-sur.pdf", campo: "folio", valor: "1846", verificacion: "No verificado", pagina: 1, fragmento: "N° 1846" }, { documento: "factura-1846-maderas-del-sur.pdf", campo: "fecha_emision", valor: day(18), verificacion: "Verificado por una persona", pagina: 1, fragmento: "18 de diciembre de 2026" } ], total_items: 2, truncated: false }] },
  { id: "categorias", title: "Categorías", empty: true, blocks: [{ type: "paragraph", text: "No hay datos para esta sección en el alcance seleccionado." }] } ] };

const rule = (id, name, kind, params, active = true, project_id = null) => ({ id, name, kind, params, project_id, active, created_at: null, updated_at: null });
const rules = [ rule("r1", "Vencimientos de la semana", "date_due", { days: 7 }), rule("r2", "Facturas sobre $1.000.000", "field_threshold", { op: "gt", amount: 1000000, field: "monto_total" }, true, "p1"), rule("r3", "Contratos nuevos", "new_document_category", { category: "contract" }, false) ];
const note = (id, title, body, evidence, document_id, h, read = false) => ({ id, rule_id: "r1", document_id, title, body, payload: { evidence, rule_name: title.split(': ')[1] }, created_at: new Date(now - h * 3600e3).toISOString(), read_at: read ? now.toISOString() : null });
const notes = [
  note("n1", "Vencimiento próximo: Vencimientos de la semana", `El campo «fecha_vencimiento» de «factura-1846-maderas-del-sur.pdf» vence el ${cl(plus(3))} (en 3 días).`, [{ field: "fecha_vencimiento", value: plus(3), page: 1, snippet: "Vencimiento: 2 de enero de 2027" }], "d1", 2),
  note("n2", "Alerta de monto: Facturas sobre $1.000.000", "El campo «monto_total» de «factura-0932-molino-san-jose.pdf» vale $1.142.000, mayor que $1.000.000.", [{ field: "monto_total", value: "1.142.000", page: 2, snippet: "Total 1.142.000" }], "d5", 20),
  note("n3", "Falló el procesamiento: Un documento no se pudo leer", "No se pudo procesar «scan0043.pdf» (código PDF_ENCRYPTED).", [{ failure_code: "PDF_ENCRYPTED" }], "d7", 74),
  note("n4", "Extracción con confianza baja: Lecturas dudosas", "2 campo(s) de «boleta-luz-noviembre.jpg» quedaron bajo la confianza 0.70: folio, rut_emisor.", [{ field: "folio", value: "00812", page: 1, confidence: 0.4 }, { field: "rut_emisor", value: "99.999.999-9", page: 1, confidence: 0.5 }], "d4", 98, true),
];

const T = { vencimiento: "Vencimiento", pago: "Pago", renovacion: "Renovación", audiencia_plazo: "Audiencia / plazo", otro: "Otro" };
let k = 0;
const e = (date, type, filename, project, fragment, o = {}) => ({ id: `e${++k}`, date, type, type_label: T[type], timeline_type: type === "audiencia_plazo" ? "plazo_procesal" : type, timeline_type_label: T[type], document: { id: "d1", filename, project_id: "p1", project_name: project, category: "invoice" }, page: 1, fragment, origin: "texto", origin_label: "Texto", field_name: null, verified: false, ...o });
const t = now.getDate();
const evs = [
  e(day(3), "pago", "arriendo-local-irarrazaval.pdf", "Contratos 2026", "el arrendatario pagará dentro de los primeros cinco días de cada mes"),
  e(day(5), "vencimiento", "F33_1207_distribuidora-lonquen.xml", "Ferretería El Roble", "FchVenc 05", { origin: "campo_extraido", field_name: "fecha_vencimiento", verified: true }),
  e(day(12), "audiencia_plazo", "resolucion-c-0000.pdf", "Causa de ejemplo", "se fija audiencia preparatoria"), e(day(12), "pago", "factura-0932-molino-san-jose.pdf", "Panadería Los Aromos", "pago contra entrega"), e(day(12), "pago", "factura-0941.pdf", "Panadería Los Aromos", null),
  e(day(18), "otro", "factura-1846-maderas-del-sur.pdf", "Ferretería El Roble", "18 de diciembre de 2026", { timeline_type: "emision", timeline_type_label: "Emisión" }),
  e(day(t), "vencimiento", "factura-1846-maderas-del-sur.pdf", "Ferretería El Roble", "Vencimiento: a 12 días de la emisión", { origin: "campo_extraido", field_name: "fecha_vencimiento", verified: true }),
  e(day(t), "renovacion", "poliza-incendio-bodega.pdf", "Ferretería El Roble", "La póliza se renueva automáticamente salvo aviso", { page: 3 }),
  e(day(Math.min(t + 1, 28 + (t > 27 ? 3 : 0))), "pago", "honorarios-contador.pdf", "Panadería Los Aromos", "a pagar el último día del mes"),
];
const calendar = (q) => {
  const from = q.get("from"), to = q.get("to");
  const own = q.get("organization_id") === "o2" ? [] : evs.filter((x) => x.date >= from && x.date <= to);
  const dates = [...new Set(own.map((x) => x.date))].sort();
  return { organization_id: "o1", from, to, days: dates.map((d) => { const events = own.filter((x) => x.date === d); return { date: d, count: events.length, events }; }), total: own.length, events_truncated: false, max_events: 5000, max_range_days: 400, documents_scanned: own.length ? 148 : 0, documents_truncated: false, max_documents: 500, text_truncated: false, max_text_chars: 1, event_types: Object.entries(T).map(([code, label]) => ({ code, label })) };
};

export function fixtures(path, q, method) {
  const empty = q.get("organization_id") === "o2";
  const is = (re) => re.test(path);
  if (is(/\/organizations$/)) return orgs;
  if (empty && is(/\/(projects|documents)$/)) return [];
  if (is(/finance\/summary$/)) return empty || q.get("date_from") ? { ...finance, kpis: st(0, 0), monthly: [], undated: { ...st(0, 0), included: true }, top_suppliers: [], unidentified_supplier: st(0, 0), excluded: { ...finance.excluded, not_clp: 0, ambiguous: 0, foreign_currency: 0, outside_date_range: q.get("date_from") ? 3 : 0 } } : finance;
  if (is(/finance\/outliers$/)) return { outliers: empty || q.get("date_from") ? [] : out };
  if (is(/tax\/cl\/review$/)) return empty || q.get("date_from")?.startsWith(month(2)) ? { ...review, documents_reviewed: 0, findings: [], not_evaluable: [], summary: { findings: 0, not_evaluable: 0, by_type: {} } } : q.get("date_from")?.startsWith(month(1)) ? { ...review, findings: [], not_evaluable: [], summary: { findings: 0, not_evaluable: 0, by_type: {} } } : review;
  if (is(/tax\/cl\/suppliers$/)) return empty ? { ...suppliers, suppliers: [] } : suppliers;
  if (is(/tax\/cl\/purchase-book$/)) return empty ? { ...scope, own_rut_configured: false, own_rut: null, documents_included: 0, documents_reviewed: 0 } : scope;
  if (is(/reports\/templates$/)) return templates;
  if (is(/\/reports$/) && method === "POST") return report;
  if (is(/alerts\/rules$/)) return empty ? [] : rules;
  if (is(/alerts\/rules\/.*\/test$/)) return { would_fire: true, findings: [{ title: "x", body: "El campo «monto_total» de «factura-0932-molino-san-jose.pdf» vale $1.142.000, mayor que $1.000.000." }] };
  if (is(/alerts\/notifications$/)) { const items = empty ? [] : q.get("unread") ? notes.filter((n) => !n.read_at) : notes; return { items, total: items.length, unread_count: empty ? 0 : 3, limit: 20, offset: 0 }; }
  if (is(/\/calendar$/)) return calendar(q);
  return undefined;
}
