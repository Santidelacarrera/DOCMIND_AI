"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import {
  ALERTS_CHANGED_EVENT,
  type AlertKind,
  type AlertNotification,
  type AlertRule,
  EMPTY_FORM,
  KIND_LABELS,
  KINDS,
  type NotificationPage,
  type RuleForm,
  apiErrorMessage,
  buildParams,
  describeRule,
  notificationsPath,
} from "../../lib/alerts";
import { api } from "../../lib/api";
import { formatDateTimeCL } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";

type Project = { id: string; name: string };
type DocumentRow = { id: string; filename: string };
type TestResult = { would_fire: boolean; findings: { title: string; body: string }[] };

const PAGE = 20;

async function errorText(res: Response, fallback: string): Promise<string> {
  const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
  return apiErrorMessage(body.detail, fallback);
}

function announce() {
  window.dispatchEvent(new Event(ALERTS_CHANGED_EVENT));
}

export default function AlertsPage() {
  const { orgs, orgId, role, ready, authenticated, selectOrg } = useWorkspace();
  const isAdmin = role === "OWNER" || role === "ADMIN";
  const [userEmail, setUserEmail] = useState("");
  const [rules, setRules] = useState<AlertRule[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [documents, setDocuments] = useState<DocumentRow[]>([]);
  const [inbox, setInbox] = useState<NotificationPage | null>(null);
  const [onlyUnread, setOnlyUnread] = useState(true);
  const [offset, setOffset] = useState(0);
  const [name, setName] = useState("");
  const [kind, setKind] = useState<AlertKind>("field_threshold");
  const [projectId, setProjectId] = useState("");
  const [form, setForm] = useState<RuleForm>(EMPTY_FORM);
  const [testDocument, setTestDocument] = useState("");
  const [testResult, setTestResult] = useState<{ ruleId: string; result: TestResult } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void api("/api/v1/auth/me").then(async (res) => {
      if (res.ok) {
        const me = (await res.json()) as { email?: string };
        if (me.email) setUserEmail(me.email);
      }
    });
  }, []);

  const loadRules = useCallback(async () => {
    if (!orgId) return;
    const [rRes, pRes, dRes] = await Promise.all([
      api(`/api/v1/alerts/rules?organization_id=${orgId}`),
      api(`/api/v1/projects?organization_id=${orgId}`),
      api(`/api/v1/documents?organization_id=${orgId}`),
    ]);
    if (rRes.ok) setRules((await rRes.json()) as AlertRule[]);
    else setError(await errorText(rRes, "No se pudieron cargar las reglas."));
    if (pRes.ok) setProjects((await pRes.json()) as Project[]);
    if (dRes.ok) setDocuments(((await dRes.json()) as DocumentRow[]).slice(0, 200));
  }, [orgId]);

  const loadInbox = useCallback(async () => {
    if (!orgId) return;
    const res = await api(notificationsPath(orgId, { unread: onlyUnread, limit: PAGE, offset }));
    if (!res.ok) {
      setError(await errorText(res, "No se pudo cargar la bandeja de alertas."));
      return;
    }
    setInbox((await res.json()) as NotificationPage);
  }, [orgId, onlyUnread, offset]);

  useEffect(() => {
    void Promise.resolve().then(loadRules);
  }, [loadRules]);

  useEffect(() => {
    void Promise.resolve().then(loadInbox);
  }, [loadInbox]);

  function setField(key: keyof RuleForm, value: string) {
    setForm((prev) => ({ ...prev, [key]: value }));
  }

  async function createRule(e: FormEvent) {
    e.preventDefault();
    if (!orgId) return;
    setError(null);
    setNotice(null);
    const built = buildParams(kind, form);
    if ("error" in built) {
      setError(built.error);
      return;
    }
    const res = await api(`/api/v1/alerts/rules?organization_id=${orgId}`, {
      method: "POST",
      body: JSON.stringify({
        name: name.trim() || KIND_LABELS[kind],
        kind,
        params: built.params,
        project_id: projectId || null,
      }),
    });
    if (!res.ok) {
      setError(await errorText(res, "No se pudo crear la regla."));
      return;
    }
    setNotice("Regla creada. Se aplicará a los próximos documentos procesados.");
    setName("");
    setForm(EMPTY_FORM);
    await loadRules();
  }

  async function toggleRule(rule: AlertRule) {
    if (!orgId) return;
    setError(null);
    const res = await api(`/api/v1/alerts/rules/${rule.id}?organization_id=${orgId}`, {
      method: "PATCH",
      body: JSON.stringify({ active: !rule.active }),
    });
    if (!res.ok) {
      setError(await errorText(res, "No se pudo actualizar la regla."));
      return;
    }
    await loadRules();
  }

  async function deleteRule(rule: AlertRule) {
    if (!orgId) return;
    if (!window.confirm(`¿Eliminar la regla «${rule.name}» y sus notificaciones?`)) return;
    setError(null);
    const res = await api(`/api/v1/alerts/rules/${rule.id}?organization_id=${orgId}`, { method: "DELETE" });
    if (!res.ok) {
      setError(await errorText(res, "No se pudo eliminar la regla."));
      return;
    }
    setNotice("Regla eliminada.");
    await Promise.all([loadRules(), loadInbox()]);
    announce();
  }

  async function testRule(rule: AlertRule) {
    if (!orgId || !testDocument) {
      setError("Elige un documento para probar la regla.");
      return;
    }
    setError(null);
    const res = await api(`/api/v1/alerts/rules/${rule.id}/test?organization_id=${orgId}`, {
      method: "POST",
      body: JSON.stringify({ document_id: testDocument }),
    });
    if (!res.ok) {
      setError(await errorText(res, "No se pudo probar la regla."));
      return;
    }
    setTestResult({ ruleId: rule.id, result: (await res.json()) as TestResult });
  }

  async function runDue() {
    if (!orgId) return;
    setError(null);
    const res = await api(`/api/v1/alerts/run-due?organization_id=${orgId}`, { method: "POST" });
    if (!res.ok) {
      setError(await errorText(res, "No se pudieron revisar los vencimientos."));
      return;
    }
    const body = (await res.json()) as { notifications: number };
    setNotice(`Revisión de vencimientos lista: ${body.notifications} notificación(es) nueva(s).`);
    await loadInbox();
    announce();
  }

  async function markRead(item: AlertNotification) {
    if (!orgId) return;
    const res = await api(`/api/v1/alerts/notifications/${item.id}/read?organization_id=${orgId}`, {
      method: "POST",
    });
    if (!res.ok) {
      setError(await errorText(res, "No se pudo marcar como leída."));
      return;
    }
    await loadInbox();
    announce();
  }

  async function markAll() {
    if (!orgId) return;
    const res = await api(`/api/v1/alerts/notifications/read-all?organization_id=${orgId}`, { method: "POST" });
    if (!res.ok) {
      setError(await errorText(res, "No se pudieron marcar las alertas."));
      return;
    }
    setOffset(0);
    await loadInbox();
    announce();
  }

  if (ready && !authenticated) {
    return (
      <div className="auth-shell">
        <div className="auth-card">
          <h1>Sesión requerida</h1>
          <Link href="/login" className="btn">
            Iniciar sesión
          </Link>
        </div>
      </div>
    );
  }

  const projectName = (id: string | null) =>
    id ? (projects.find((p) => p.id === id)?.name ?? "Proyecto") : "Todos los proyectos";

  return (
    <AppShell current="alerts" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Alertas automáticas"
        title="Reglas y bandeja de alertas"
        description="Avisos internos cuando un documento cumple una condición: montos, vencimientos, confianza baja, categorías o fallos. Cada aviso trae su evidencia."
        actions={
          isAdmin ? (
            <button type="button" className="btn-secondary" onClick={() => void runDue()}>
              Revisar vencimientos ahora
            </button>
          ) : undefined
        }
      />

      {error && (
        <AlertBanner tone="danger" role="alert">
          {error}
        </AlertBanner>
      )}
      {notice && <AlertBanner tone="ok">{notice}</AlertBanner>}

      <div className="grid-2">
        <section className="panel stack" aria-labelledby="inbox-title">
          <div className="section-head">
            <h2 id="inbox-title">Mis alertas</h2>
            <Badge tone={inbox && inbox.unread_count > 0 ? "warn" : "neutral"}>
              {inbox ? `${inbox.unread_count} sin leer` : "…"}
            </Badge>
          </div>
          <div className="toolbar">
            <label className="inline-check">
              <input
                type="checkbox"
                checked={onlyUnread}
                onChange={(e) => {
                  setOffset(0);
                  setOnlyUnread(e.target.checked);
                }}
              />
              <span>Solo sin leer</span>
            </label>
            <button
              type="button"
              className="btn-ghost btn-sm"
              disabled={!inbox || inbox.unread_count === 0}
              onClick={() => void markAll()}
            >
              Marcar todas como leídas
            </button>
          </div>
          {!inbox || inbox.items.length === 0 ? (
            <EmptyState
              title={onlyUnread ? "Sin alertas pendientes" : "Sin alertas"}
              description="Cuando una regla se cumpla en un documento que puedes ver, el aviso aparecerá aquí."
            />
          ) : (
            <ul className="clean-list">
              {inbox.items.map((n) => (
                <li key={n.id}>
                  <div>
                    <strong>{n.title}</strong>
                    <div>{n.body}</div>
                    {(n.payload.evidence ?? []).slice(0, 3).map((ev, i) => (
                      <div key={i} style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
                        {ev.field ? `Campo ${ev.field}` : ev.category ? `Categoría ${ev.category}` : ""}
                        {ev.page ? ` · página ${ev.page}` : ""}
                        {ev.value ? ` · valor «${ev.value}»` : ""}
                        {ev.failure_code ? ` · código ${ev.failure_code}` : ""}
                      </div>
                    ))}
                    <div style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
                      {n.created_at ? formatDateTimeCL(n.created_at) : ""}
                      {n.document_id && (
                        <>
                          {" · "}
                          <Link href={`/documents/${n.document_id}`}>Ver documento</Link>
                        </>
                      )}
                    </div>
                  </div>
                  <div className="toolbar">
                    {n.read_at ? (
                      <Badge>Leída</Badge>
                    ) : (
                      <button type="button" className="btn-ghost btn-sm" onClick={() => void markRead(n)}>
                        Marcar leída
                      </button>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
          {inbox && inbox.total > PAGE && (
            <div className="toolbar">
              <button
                type="button"
                className="btn-ghost btn-sm"
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - PAGE))}
              >
                Anteriores
              </button>
              <span style={{ fontSize: 12 }}>
                {offset + 1}–{Math.min(offset + PAGE, inbox.total)} de {inbox.total}
              </span>
              <button
                type="button"
                className="btn-ghost btn-sm"
                disabled={offset + PAGE >= inbox.total}
                onClick={() => setOffset(offset + PAGE)}
              >
                Siguientes
              </button>
            </div>
          )}
        </section>

        <section className="panel stack" aria-labelledby="rules-title">
          <div className="section-head">
            <h2 id="rules-title">Reglas de la organización</h2>
            <Badge>{rules.length} / 50</Badge>
          </div>

          {isAdmin && (
            <form onSubmit={createRule}>
              <label>
                Nombre
                <input
                  type="text"
                  value={name}
                  maxLength={120}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Facturas sobre $5.000.000"
                />
              </label>
              <label>
                Tipo de alerta
                <select value={kind} onChange={(e) => setKind(e.target.value as AlertKind)}>
                  {KINDS.map((k) => (
                    <option key={k} value={k}>
                      {KIND_LABELS[k]}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Proyecto
                <select value={projectId} onChange={(e) => setProjectId(e.target.value)}>
                  <option value="">Todos los proyectos</option>
                  {projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </label>

              {(kind === "field_threshold" || kind === "date_due") && (
                <label>
                  Campo (opcional)
                  <input
                    type="text"
                    value={form.field}
                    maxLength={64}
                    onChange={(e) => setField("field", e.target.value)}
                    placeholder={kind === "field_threshold" ? "total_amount" : "fecha_vencimiento"}
                  />
                </label>
              )}
              {kind === "field_threshold" && (
                <>
                  <label>
                    Comparación
                    <select value={form.op} onChange={(e) => setField("op", e.target.value)}>
                      <option value="gt">Mayor que</option>
                      <option value="gte">Mayor o igual a</option>
                      <option value="lt">Menor que</option>
                      <option value="lte">Menor o igual a</option>
                    </select>
                  </label>
                  <label>
                    Monto en pesos (CLP)
                    <input
                      type="text"
                      inputMode="numeric"
                      value={form.amount}
                      onChange={(e) => setField("amount", e.target.value)}
                      placeholder="5.000.000"
                      required
                    />
                  </label>
                </>
              )}
              {kind === "date_due" && (
                <label>
                  Avisar con cuántos días de anticipación
                  <input
                    type="number"
                    min={0}
                    max={365}
                    value={form.days}
                    onChange={(e) => setField("days", e.target.value)}
                    required
                  />
                </label>
              )}
              {kind === "low_confidence" && (
                <>
                  <label>
                    Umbral de confianza (opcional, 0 a 1)
                    <input
                      type="text"
                      inputMode="decimal"
                      value={form.threshold}
                      onChange={(e) => setField("threshold", e.target.value)}
                      placeholder="0,7"
                    />
                  </label>
                  <label>
                    Campos bajo el umbral para avisar
                    <input
                      type="number"
                      min={1}
                      max={50}
                      value={form.minFields}
                      onChange={(e) => setField("minFields", e.target.value)}
                    />
                  </label>
                </>
              )}
              {kind === "new_document_category" && (
                <label>
                  Categoría
                  <input
                    type="text"
                    value={form.category}
                    maxLength={64}
                    onChange={(e) => setField("category", e.target.value)}
                    placeholder="invoice"
                    required
                  />
                </label>
              )}
              <button type="submit" disabled={rules.length >= 50}>
                Crear regla
              </button>
            </form>
          )}

          {isAdmin && rules.length > 0 && (
            <label>
              Documento para probar reglas
              <select value={testDocument} onChange={(e) => setTestDocument(e.target.value)}>
                <option value="">Elige un documento…</option>
                {documents.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.filename}
                  </option>
                ))}
              </select>
            </label>
          )}

          {rules.length === 0 ? (
            <EmptyState
              title="Sin reglas"
              description={
                isAdmin
                  ? "Crea una regla para recibir avisos automáticos."
                  : "Un administrador de la organización puede crear reglas de alerta."
              }
            />
          ) : (
            <ul className="clean-list">
              {rules.map((r) => (
                <li key={r.id}>
                  <div>
                    <strong>{r.name}</strong>
                    <div style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
                      {KIND_LABELS[r.kind]} · {describeRule(r)} · {projectName(r.project_id)}
                    </div>
                    {testResult && testResult.ruleId === r.id && (
                      <div style={{ fontSize: 12 }} role="status">
                        {testResult.result.would_fire
                          ? `Se cumpliría: ${testResult.result.findings.map((f) => f.body).join(" ")}`
                          : "No se cumple en ese documento."}
                      </div>
                    )}
                  </div>
                  <div className="toolbar">
                    <Badge tone={r.active ? "ok" : "neutral"}>{r.active ? "Activa" : "Pausada"}</Badge>
                    {isAdmin && (
                      <>
                        <button
                          type="button"
                          className="btn-ghost btn-sm"
                          disabled={!testDocument}
                          onClick={() => void testRule(r)}
                        >
                          Probar
                        </button>
                        <button type="button" className="btn-ghost btn-sm" onClick={() => void toggleRule(r)}>
                          {r.active ? "Pausar" : "Activar"}
                        </button>
                        <button
                          type="button"
                          className="btn-ghost btn-sm"
                          style={{ color: "var(--danger)" }}
                          onClick={() => void deleteRule(r)}
                        >
                          Eliminar
                        </button>
                      </>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </AppShell>
  );
}
