// Organizaciones: o1 con datos, o2 recién creada, o3 donde la persona es solo lectora.
const ORGS = [
  { id: "o1", name: "Estudio de ejemplo", role: "OWNER" },
  { id: "o2", name: "Empresa nueva (ejemplo)", role: "OWNER" },
  { id: "o3", name: "Bodega de ejemplo", role: "VIEWER" },
];
const hook = (id, url, description, extra) => ({ id, url, description, events: ["document.completed"], project_ids: null, active: true, created_at: "2026-12-01T12:00:00Z", last_delivery_at: null, last_delivery_status: null, ...extra });
const HOOKS = [
  hook("w1", "https://contable.estudio.example/avisos/documentos", "Sistema contable", { events: ["document.completed", "document.failed"], last_delivery_at: "2026-12-29T14:13:00Z", last_delivery_status: 200 }),
  hook("w2", "https://bodega.estudio.example/entrada?origen=facturas-de-compra", "Bodega", { project_ids: ["p1", "p2"], last_delivery_at: "2026-12-28T19:41:00Z", last_delivery_status: 500 }),
  hook("w3", "https://pruebas.estudio.example/hook", null, { events: ["document.failed"], active: false }),
];
const TPL = [["invoice", "Commercial Invoice"], ["dte_cl", "DTE Chile (Factura / Boleta / NC)"], ["contract", "Commercial Contract"], ["policy", "Insurance Policy"], ["receipt", "Receipt / Expense Voucher"]].map(([id, name]) => ({ id, name, description: "", json_schema: { type: "object", properties: {} } }));
const POLICY = {
  framework: "Ley N° 19.628 (vigente) / Ley N° 21.719 modificada por Ley N° 21.855 (vigencia 15 de octubre de 2027)", effective_date: "2027-10-15", legal_certification: false,
  organization_id: "o1", llm_provider: "gemini", embedding_provider: "local", storage_provider: "s3", antivirus_provider: "clamav", rls_enforced: true, pii_detectors: ["rules"], conversations_encrypted_at_rest: true, voice_audio_retained: false,
  retention: { deleted_documents_days: 30, live_documents_days: 0, conversations_days: 90, agent_plans_days: 30, automation_runs_days: 90 },
  third_party_ai_transfer_warning: true, third_party_ai_transfer_note: "LLM_PROVIDER=gemini (Google AI Studio) is suitable for synthetic/staging data",
};
const mem = (id, text, created_at) => ({ id, project_id: null, category: "preference", text, summary: text, confidence: 0.9, created_at, updated_at: created_at });
export function fixtures(path, q, method) {
  const is = (re) => re.test(path);
  const org = q.get("organization_id");
  const nuevo = org === "o2";
  if (is(/\/organizations$/)) return method === "POST" ? { id: "o2", name: "Empresa nueva (ejemplo)" } : ORGS;
  if (is(/organizations\/profile$/)) return method === "PATCH" ? { rut: "77.777.777-7" } : { name: "x", rut: nuevo ? null : "77.777.777-7" };
  if (is(/auth\/me$/)) return { id: "u1", email: "camila@estudio.example", mfa_enabled: org !== null ? true : false, csrf_token: "x" };
  if (is(/mfa\/setup$/)) return { secret: "EJEMPLOEJEMPLOEJEMPLOEJEMPLO2222", otpauth_uri: "otpauth://totp/DocuMind:camila%40estudio.example?secret=EJEMPLOEJEMPLOEJEMPLOEJEMPLO2222&issuer=DocuMind" };
  if (is(/sessions\/revoke-all$/)) return {};
  if (is(/password-reset\/(request|confirm)$/)) return { status: "accepted" };
  if (is(/memory\/me$/)) return nuevo ? [] : [mem("m1", "Trabaja sobre todo con facturas de ferretería y prefiere los montos netos.", "2026-12-18T14:00:00Z"), mem("m2", "Revisa los arriendos los primeros días de cada mes.", "2026-12-21T14:00:00Z")];
  if (is(/\/webhooks$/)) return method === "POST" ? { ...HOOKS[0], id: "w9", signing_secret: "0000ejemplo0000ejemplo0000ejemplo0000ejemplo0000ejemplo0000ejemp" } : nuevo ? [] : HOOKS;
  if (is(/schemas\/templates$/)) return TPL;
  if (is(/privacy\/policy-summary$/)) return POLICY;
  if (is(/privacy\/me\/export$/)) return { schema_version: "cl-21719-v1" };
  if (is(/privacy\/me\/history$/)) return { queries_deleted: 12, conversations_deleted: 3 };
  if (nuevo && is(/\/(projects|documents)$/)) return [];
  if (is(/invitations\/accept$/)) return { organization_id: "o1", role: "MEMBER" };
  return undefined;
}
