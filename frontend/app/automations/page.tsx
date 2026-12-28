"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import {
  ACTION_LABELS,
  ACTION_TYPES,
  type ActionRow,
  type ActionType,
  type AutomationEvent,
  type AutomationRule,
  CONDITION_LABELS,
  type ConditionRow,
  type ConditionType,
  type DryRun,
  EVENT_LABELS,
  EVENTS,
  OP_LABELS,
  type RulesResponse,
  type RunsPage,
  STATUS_LABELS,
  apiErrorMessage,
  buildRule,
  conditionTypesFor,
  describeAction,
  describeCondition,
  emptyAction,
  emptyCondition,
  runsPath,
} from "../../lib/automations";
import { formatDateTimeCL } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";

type Project = { id: string; name: string };
type DocumentRow = { id: string; filename: string };
type Workflow = { id: string; name: string };
type Hook = { id: string; url: string; active: boolean };

const PAGE = 20;
const small = { fontSize: 12, color: "var(--ink-tertiary)" } as const;

async function errorText(res: Response, fallback: string): Promise<string> {
  const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
  return apiErrorMessage(body.detail, fallback);
}

export default function AutomationsPage() {
  const { orgs, orgId, role, ready, authenticated, selectOrg } = useWorkspace();
  const isAdmin = role === "OWNER" || role === "ADMIN";
  const [userEmail, setUserEmail] = useState("");
  const [rules, setRules] = useState<AutomationRule[]>([]);
  const [limits, setLimits] = useState<RulesResponse["limits"] | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [documents, setDocuments] = useState<DocumentRow[]>([]);
  const [workflows, setWorkflows] = useState<Workflow[]>([]);
  const [hooks, setHooks] = useState<Hook[]>([]);
  const [runs, setRuns] = useState<RunsPage | null>(null);
  const [runFilter, setRunFilter] = useState({ ruleId: "", status: "" });
  const [offset, setOffset] = useState(0);
  const [name, setName] = useState("");
  const [event, setEvent] = useState<AutomationEvent>("document.processed");
  const [projectId, setProjectId] = useState("");
  const [conditions, setConditions] = useState<ConditionRow[]>([]);
  const [actions, setActions] = useState<ActionRow[]>([emptyAction()]);
  const [testDocument, setTestDocument] = useState("");
  const [testOutcome, setTestOutcome] = useState("");
  const [dryRun, setDryRun] = useState<{ ruleId: string; result: DryRun } | null>(null);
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
      api(`/api/v1/automations/rules?organization_id=${orgId}`),
      api(`/api/v1/projects?organization_id=${orgId}`),
      api(`/api/v1/documents?organization_id=${orgId}`),
    ]);
    if (rRes.ok) {
      const body = (await rRes.json()) as RulesResponse;
      setRules(body.items);
      setLimits(body.limits);
    } else setError(await errorText(rRes, "No se pudieron cargar las reglas."));
    if (pRes.ok) setProjects((await pRes.json()) as Project[]);
    if (dRes.ok) setDocuments(((await dRes.json()) as DocumentRow[]).slice(0, 200));
  }, [orgId]);

  const loadTargets = useCallback(async () => {
    if (!orgId || !isAdmin) return;
    const [wRes, hRes] = await Promise.all([
      api(`/api/v1/approvals/workflows?organization_id=${orgId}`),
      api(`/api/v1/webhooks?organization_id=${orgId}`),
    ]);
    if (wRes.ok) setWorkflows((await wRes.json()) as Workflow[]);
    if (hRes.ok) setHooks((await hRes.json()) as Hook[]);
  }, [orgId, isAdmin]);

  const loadRuns = useCallback(async () => {
    if (!orgId) return;
    const res = await api(runsPath(orgId, { ...runFilter, limit: PAGE, offset }));
    if (!res.ok) {
      setError(await errorText(res, "No se pudo cargar el historial."));
      return;
    }
    setRuns((await res.json()) as RunsPage);
  }, [orgId, runFilter, offset]);

  useEffect(() => {
    void Promise.resolve().then(loadRules);
  }, [loadRules]);
  useEffect(() => {
    void Promise.resolve().then(loadTargets);
  }, [loadTargets]);
  useEffect(() => {
    void Promise.resolve().then(loadRuns);
  }, [loadRuns]);

  const projectName = (id: string | null) =>
    id ? (projects.find((p) => p.id === id)?.name ?? "Proyecto") : "Todos los proyectos";
  const names = {
    workflow: (id: string) => workflows.find((w) => w.id === id)?.name ?? "flujo",
    webhook: (id: string) => hooks.find((h) => h.id === id)?.url ?? "registrado",
  };

  function updateCondition(index: number, patch: Partial<ConditionRow>) {
    setConditions((prev) => prev.map((row, i) => (i === index ? { ...row, ...patch } : row)));
  }

  function updateAction(index: number, patch: Partial<ActionRow>) {
    setActions((prev) => prev.map((row, i) => (i === index ? { ...row, ...patch } : row)));
  }

  function changeEvent(value: AutomationEvent) {
    setEvent(value);
    if (value !== "approval.completed") setConditions((prev) => prev.filter((c) => c.type !== "approval_outcome"));
  }

  async function createRule(e: FormEvent) {
    e.preventDefault();
    if (!orgId) return;
    setError(null);
    setNotice(null);
    const built = buildRule(event, conditions, actions);
    if ("error" in built) {
      setError(built.error);
      return;
    }
    const res = await api(`/api/v1/automations/rules?organization_id=${orgId}`, {
      method: "POST",
      body: JSON.stringify({
        name: name.trim() || EVENT_LABELS[event],
        event,
        conditions: built.conditions,
        actions: built.actions,
        project_id: projectId || null,
      }),
    });
    if (!res.ok) {
      setError(await errorText(res, "No se pudo crear la regla."));
      return;
    }
    setNotice("Regla creada. Se aplicará a los próximos eventos.");
    setName("");
    setConditions([]);
    setActions([emptyAction()]);
    await loadRules();
  }

  async function toggleRule(rule: AutomationRule) {
    if (!orgId) return;
    setError(null);
    const res = await api(`/api/v1/automations/rules/${rule.id}?organization_id=${orgId}`, {
      method: "PATCH",
      body: JSON.stringify({ active: !rule.active }),
    });
    if (!res.ok) {
      setError(await errorText(res, "No se pudo actualizar la regla."));
      return;
    }
    await loadRules();
  }

  async function deleteRule(rule: AutomationRule) {
    if (!orgId) return;
    if (!window.confirm(`¿Eliminar la regla «${rule.name}» y su historial?`)) return;
    setError(null);
    const res = await api(`/api/v1/automations/rules/${rule.id}?organization_id=${orgId}`, { method: "DELETE" });
    if (!res.ok) {
      setError(await errorText(res, "No se pudo eliminar la regla."));
      return;
    }
    setNotice("Regla eliminada.");
    setOffset(0);
    await Promise.all([loadRules(), loadRuns()]);
  }

  async function testRule(rule: AutomationRule) {
    if (!orgId || !testDocument) {
      setError("Elige un documento para la prueba en seco.");
      return;
    }
    setError(null);
    const res = await api(`/api/v1/automations/rules/${rule.id}/test?organization_id=${orgId}`, {
      method: "POST",
      body: JSON.stringify({ document_id: testDocument, approval_outcome: testOutcome || null }),
    });
    if (!res.ok) {
      setError(await errorText(res, "No se pudo probar la regla."));
      return;
    }
    setDryRun({ ruleId: rule.id, result: (await res.json()) as DryRun });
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

  const activeCount = rules.filter((r) => r.active).length;

  return (
    <AppShell current="automations" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Automatizaciones"
        title="Evento → condición → acción"
        description="Reglas que actúan solas cuando pasa algo con un documento: etiquetar, asignar categoría, abrir una aprobación o avisar a un webhook ya registrado. Nada de lo que dice un documento decide qué se hace."
      />

      {error && (
        <AlertBanner tone="danger" role="alert">
          {error}
        </AlertBanner>
      )}
      {notice && <AlertBanner tone="ok">{notice}</AlertBanner>}

      <div className="grid-2">
        <section className="panel stack" aria-labelledby="rules-title">
          <div className="section-head">
            <h2 id="rules-title">Reglas de la organización</h2>
            <Badge>
              {activeCount} / {limits?.active_rules ?? 20} activas
            </Badge>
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
                  placeholder="Facturas grandes a aprobación"
                />
              </label>
              <label>
                Cuando ocurra
                <select value={event} onChange={(e) => changeEvent(e.target.value as AutomationEvent)}>
                  {EVENTS.map((ev) => (
                    <option key={ev} value={ev}>
                      {EVENT_LABELS[ev]}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                En el proyecto
                <select value={projectId} onChange={(e) => setProjectId(e.target.value)}>
                  <option value="">Todos los proyectos</option>
                  {projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </label>

              <fieldset className="stack">
                <legend>Si se cumple todo esto</legend>
                {conditions.length === 0 && <div style={small}>Sin condiciones: la regla corre siempre.</div>}
                {conditions.map((row, i) => (
                  <div key={i} className="stack" style={{ borderLeft: "2px solid var(--line)", paddingLeft: 8 }}>
                    <label>
                      Condición {i + 1}
                      <select
                        value={row.type}
                        onChange={(e) => updateCondition(i, emptyCondition(e.target.value as ConditionType))}
                      >
                        {conditionTypesFor(event).map((t) => (
                          <option key={t} value={t}>
                            {CONDITION_LABELS[t]}
                          </option>
                        ))}
                      </select>
                    </label>
                    {row.type === "category" && (
                      <label>
                        Categoría exacta
                        <input
                          type="text"
                          value={row.equals}
                          maxLength={64}
                          onChange={(e) => updateCondition(i, { equals: e.target.value })}
                          placeholder="invoice"
                        />
                      </label>
                    )}
                    {row.type === "project" && (
                      <label>
                        Proyecto
                        <select value={row.projectId} onChange={(e) => updateCondition(i, { projectId: e.target.value })}>
                          <option value="">Elige un proyecto…</option>
                          {projects.map((p) => (
                            <option key={p.id} value={p.id}>
                              {p.name}
                            </option>
                          ))}
                        </select>
                      </label>
                    )}
                    {row.type === "approval_outcome" && (
                      <label>
                        Resultado
                        <select value={row.equals} onChange={(e) => updateCondition(i, { equals: e.target.value })}>
                          <option value="approved">Aprobada</option>
                          <option value="rejected">Rechazada</option>
                        </select>
                      </label>
                    )}
                    {row.type === "low_confidence" && (
                      <>
                        <label>
                          Umbral (opcional, 0 a 1)
                          <input
                            type="text"
                            inputMode="decimal"
                            value={row.threshold}
                            onChange={(e) => updateCondition(i, { threshold: e.target.value })}
                            placeholder="0,7"
                          />
                        </label>
                        <label>
                          Campos bajo el umbral
                          <input
                            type="number"
                            min={1}
                            max={50}
                            value={row.minFields}
                            onChange={(e) => updateCondition(i, { minFields: e.target.value })}
                          />
                        </label>
                      </>
                    )}
                    {row.type === "field" && (
                      <>
                        <label>
                          Campo
                          <input
                            type="text"
                            value={row.field}
                            maxLength={64}
                            onChange={(e) => updateCondition(i, { field: e.target.value })}
                            placeholder="total_amount"
                          />
                        </label>
                        <label>
                          Tipo de valor
                          <select
                            value={row.valueKind}
                            onChange={(e) =>
                              updateCondition(i, {
                                valueKind: e.target.value as ConditionRow["valueKind"],
                                value: "",
                                op: "eq",
                              })
                            }
                          >
                            <option value="number">Número</option>
                            <option value="date">Fecha</option>
                            <option value="text">Texto exacto</option>
                          </select>
                        </label>
                        <label>
                          Comparación
                          <select value={row.op} onChange={(e) => updateCondition(i, { op: e.target.value })}>
                            {Object.entries(OP_LABELS)
                              .filter(([op]) => row.valueKind !== "text" || op === "eq" || op === "ne")
                              .map(([op, label]) => (
                                <option key={op} value={op}>
                                  {label}
                                </option>
                              ))}
                          </select>
                        </label>
                        <label>
                          Valor
                          <input
                            type={row.valueKind === "date" ? "date" : "text"}
                            inputMode={row.valueKind === "number" ? "decimal" : undefined}
                            value={row.value}
                            maxLength={256}
                            onChange={(e) => updateCondition(i, { value: e.target.value })}
                            placeholder={row.valueKind === "number" ? "5.000.000" : row.valueKind === "text" ? "TEST-001" : ""}
                          />
                        </label>
                      </>
                    )}
                    <button
                      type="button"
                      className="btn-ghost btn-sm"
                      onClick={() => setConditions((prev) => prev.filter((_, j) => j !== i))}
                    >
                      Quitar condición
                    </button>
                  </div>
                ))}
                <button
                  type="button"
                  className="btn-secondary btn-sm"
                  disabled={conditions.length >= (limits?.conditions_per_rule ?? 10)}
                  onClick={() => setConditions((prev) => [...prev, emptyCondition()])}
                >
                  Agregar condición
                </button>
              </fieldset>

              <fieldset className="stack">
                <legend>Hacer esto</legend>
                {actions.map((row, i) => (
                  <div key={i} className="stack" style={{ borderLeft: "2px solid var(--line)", paddingLeft: 8 }}>
                    <label>
                      Acción {i + 1}
                      <select value={row.type} onChange={(e) => updateAction(i, emptyAction(e.target.value as ActionType))}>
                        {ACTION_TYPES.map((t) => (
                          <option key={t} value={t}>
                            {ACTION_LABELS[t]}
                          </option>
                        ))}
                      </select>
                    </label>
                    {row.type === "add_tag" && (
                      <label>
                        Etiqueta
                        <input
                          type="text"
                          value={row.tag}
                          maxLength={40}
                          onChange={(e) => updateAction(i, { tag: e.target.value })}
                          placeholder="revisar"
                        />
                      </label>
                    )}
                    {row.type === "set_category" && (
                      <label>
                        Categoría (no reemplaza una elegida por una persona)
                        <input
                          type="text"
                          value={row.category}
                          maxLength={64}
                          onChange={(e) => updateAction(i, { category: e.target.value })}
                          placeholder="contract"
                        />
                      </label>
                    )}
                    {row.type === "request_approval" && (
                      <label>
                        Flujo de aprobación
                        <select value={row.workflowId} onChange={(e) => updateAction(i, { workflowId: e.target.value })}>
                          <option value="">El que aplique al documento</option>
                          {workflows.map((w) => (
                            <option key={w.id} value={w.id}>
                              {w.name}
                            </option>
                          ))}
                        </select>
                      </label>
                    )}
                    {row.type === "send_webhook" && (
                      <label>
                        Webhook registrado
                        <select value={row.webhookId} onChange={(e) => updateAction(i, { webhookId: e.target.value })}>
                          <option value="">Elige un webhook…</option>
                          {hooks.map((h) => (
                            <option key={h.id} value={h.id}>
                              {h.url}
                              {h.active ? "" : " (inactivo)"}
                            </option>
                          ))}
                        </select>
                        {hooks.length === 0 && (
                          <span style={small}>
                            No hay webhooks: regístralos en <Link href="/webhooks">Webhooks</Link>.
                          </span>
                        )}
                      </label>
                    )}
                    {actions.length > 1 && (
                      <button
                        type="button"
                        className="btn-ghost btn-sm"
                        onClick={() => setActions((prev) => prev.filter((_, j) => j !== i))}
                      >
                        Quitar acción
                      </button>
                    )}
                  </div>
                ))}
                <button
                  type="button"
                  className="btn-secondary btn-sm"
                  disabled={actions.length >= (limits?.actions_per_rule ?? 10)}
                  onClick={() => setActions((prev) => [...prev, emptyAction()])}
                >
                  Agregar acción
                </button>
              </fieldset>

              <button type="submit">Crear regla</button>
            </form>
          )}

          {isAdmin && rules.length > 0 && (
            <div className="stack">
              <label>
                Documento para la prueba en seco
                <select value={testDocument} onChange={(e) => setTestDocument(e.target.value)}>
                  <option value="">Elige un documento…</option>
                  {documents.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.filename}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Resultado de aprobación a simular (solo reglas de aprobación)
                <select value={testOutcome} onChange={(e) => setTestOutcome(e.target.value)}>
                  <option value="">Sin simular</option>
                  <option value="approved">Aprobada</option>
                  <option value="rejected">Rechazada</option>
                </select>
              </label>
            </div>
          )}

          {rules.length === 0 ? (
            <EmptyState
              title="Sin reglas"
              description={
                isAdmin
                  ? "Crea una regla para automatizar lo que se repite."
                  : "Un administrador de la organización puede crear automatizaciones."
              }
            />
          ) : (
            <ul className="clean-list">
              {rules.map((r) => (
                <li key={r.id}>
                  <div>
                    <strong>{r.name}</strong>
                    <div style={small}>
                      {EVENT_LABELS[r.event]} · {projectName(r.project_id)}
                    </div>
                    <div style={small}>
                      Si:{" "}
                      {r.conditions.length
                        ? r.conditions.map((c) => describeCondition(c, (id) => projectName(id))).join(" y ")
                        : "siempre"}
                    </div>
                    <div style={small}>Hacer: {r.actions.map((a) => describeAction(a, names)).join(", ")}</div>
                    {dryRun && dryRun.ruleId === r.id && (
                      <div style={{ fontSize: 12 }} role="status">
                        {!dryRun.result.in_scope
                          ? "Ese documento está fuera del proyecto de la regla."
                          : dryRun.result.would_run
                            ? "Se ejecutaría con ese documento (prueba en seco: no se cambió nada)."
                            : `No se ejecutaría: ${dryRun.result.conditions
                                .filter((c) => !c.matched)
                                .map((c) => `${CONDITION_LABELS[c.type] ?? c.type} (${c.reason})`)
                                .join(", ")}.`}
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
                          Probar en seco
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

        <section className="panel stack" aria-labelledby="runs-title">
          <div className="section-head">
            <h2 id="runs-title">Historial de ejecuciones</h2>
            <Badge>{runs ? runs.total : "…"}</Badge>
          </div>
          <div className="toolbar">
            <label>
              Regla
              <select
                value={runFilter.ruleId}
                onChange={(e) => {
                  setOffset(0);
                  setRunFilter((prev) => ({ ...prev, ruleId: e.target.value }));
                }}
              >
                <option value="">Todas</option>
                {rules.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Estado
              <select
                value={runFilter.status}
                onChange={(e) => {
                  setOffset(0);
                  setRunFilter((prev) => ({ ...prev, status: e.target.value }));
                }}
              >
                <option value="">Todos</option>
                <option value="ok">{STATUS_LABELS.ok}</option>
                <option value="skipped">{STATUS_LABELS.skipped}</option>
                <option value="failed">{STATUS_LABELS.failed}</option>
              </select>
            </label>
          </div>
          {!runs || runs.items.length === 0 ? (
            <EmptyState
              title="Sin ejecuciones"
              description="Cuando una regla se evalúe sobre un documento que puedes ver, aparecerá aquí."
            />
          ) : (
            <ul className="clean-list">
              {runs.items.map((run) => (
                <li key={run.id}>
                  <div>
                    <strong>{run.rule_name}</strong>
                    <div style={small}>
                      {EVENT_LABELS[run.event] ?? run.event} · {run.created_at ? formatDateTimeCL(run.created_at) : ""}
                      {run.document_id && (
                        <>
                          {" · "}
                          <Link href={`/documents/${run.document_id}`}>{run.filename}</Link>
                        </>
                      )}
                    </div>
                    {run.detail && <div style={small}>{run.detail}</div>}
                  </div>
                  <Badge tone={run.status === "ok" ? "ok" : run.status === "failed" ? "danger" : "neutral"}>
                    {STATUS_LABELS[run.status]}
                  </Badge>
                </li>
              ))}
            </ul>
          )}
          {runs && runs.total > PAGE && (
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
                {offset + 1}–{Math.min(offset + PAGE, runs.total)} de {runs.total}
              </span>
              <button
                type="button"
                className="btn-ghost btn-sm"
                disabled={runs.next_offset === null}
                onClick={() => setOffset(offset + PAGE)}
              >
                Siguientes
              </button>
            </div>
          )}
        </section>
      </div>
    </AppShell>
  );
}
