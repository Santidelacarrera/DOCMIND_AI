"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import {
  type ApprovalRequest,
  type ApprovalStatus,
  type ApprovalWorkflow,
  EMPTY_STEP,
  MAX_COMMENT,
  MAX_REQUIRED,
  MAX_STEPS,
  type RequestPage,
  STATUS_LABELS,
  STATUS_TONES,
  type StepForm,
  approvalErrorMessage,
  buildSteps,
  describeStep,
  progressLabel,
  requestsPath,
} from "../../lib/approvals";
import { formatDateTimeCL } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";

type Project = { id: string; name: string };
type DocumentRow = { id: string; filename: string };
type Member = { user_id: string; email: string; role: string };

const PAGE = 20;

async function errorText(res: Response, fallback: string): Promise<string> {
  const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
  return approvalErrorMessage(body.detail, fallback);
}

export default function ApprovalsPage() {
  const { orgs, orgId, role, ready, authenticated, selectOrg } = useWorkspace();
  const isAdmin = role === "OWNER" || role === "ADMIN";
  const [me, setMe] = useState<{ id: string; email: string } | null>(null);
  const [view, setView] = useState<"mine" | "history">("mine");
  const [statusFilter, setStatusFilter] = useState<ApprovalStatus | "">("");
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<RequestPage | null>(null);
  const [selected, setSelected] = useState<ApprovalRequest | null>(null);
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [workflows, setWorkflows] = useState<ApprovalWorkflow[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [documents, setDocuments] = useState<DocumentRow[]>([]);
  const [members, setMembers] = useState<Member[]>([]);
  const [requestDoc, setRequestDoc] = useState("");
  const [wfName, setWfName] = useState("");
  const [wfAppliesTo, setWfAppliesTo] = useState("any");
  const [wfProject, setWfProject] = useState("");
  const [wfSeparation, setWfSeparation] = useState(true);
  const [wfSteps, setWfSteps] = useState<StepForm[]>([{ ...EMPTY_STEP }]);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void api("/api/v1/auth/me").then(async (res) => {
      if (res.ok) {
        const body = (await res.json()) as { id?: string; email?: string };
        if (body.id) setMe({ id: body.id, email: body.email ?? "" });
      }
    });
  }, []);

  const loadSetup = useCallback(async () => {
    if (!orgId) return;
    const [wRes, pRes, dRes] = await Promise.all([
      api(`/api/v1/approvals/workflows?organization_id=${orgId}`),
      api(`/api/v1/projects?organization_id=${orgId}`),
      api(`/api/v1/documents?organization_id=${orgId}`),
    ]);
    if (wRes.ok) setWorkflows((await wRes.json()) as ApprovalWorkflow[]);
    else setError(await errorText(wRes, "No se pudieron cargar los flujos."));
    if (pRes.ok) setProjects((await pRes.json()) as Project[]);
    if (dRes.ok) setDocuments(((await dRes.json()) as DocumentRow[]).slice(0, 200));
    if (isAdmin) {
      const mRes = await api(`/api/v1/members?organization_id=${orgId}`);
      if (mRes.ok) setMembers((await mRes.json()) as Member[]);
    }
  }, [orgId, isAdmin]);

  const loadRequests = useCallback(async () => {
    if (!orgId) return;
    const res = await api(
      requestsPath(orgId, { awaitingMe: view === "mine", status: statusFilter, limit: PAGE, offset }),
    );
    if (!res.ok) {
      setError(await errorText(res, "No se pudieron cargar las solicitudes."));
      return;
    }
    setPage((await res.json()) as RequestPage);
  }, [orgId, view, statusFilter, offset]);

  useEffect(() => {
    void Promise.resolve().then(loadSetup);
  }, [loadSetup]);

  useEffect(() => {
    void Promise.resolve().then(loadRequests);
  }, [loadRequests]);

  async function openDetail(id: string) {
    if (!orgId) return;
    setError(null);
    const res = await api(`/api/v1/approvals/requests/${id}?organization_id=${orgId}`);
    if (!res.ok) {
      setError(await errorText(res, "No se pudo abrir la solicitud."));
      return;
    }
    setSelected((await res.json()) as ApprovalRequest);
    setComment("");
  }

  async function decide(decision: "approve" | "reject") {
    if (!orgId || !selected) return;
    if (decision === "reject" && !window.confirm("¿Rechazar? La solicitud se cierra y no sigue a otras etapas.")) {
      return;
    }
    setBusy(true);
    setError(null);
    setNotice(null);
    const res = await api(`/api/v1/approvals/requests/${selected.id}/decide?organization_id=${orgId}`, {
      method: "POST",
      body: JSON.stringify({ step: selected.current_step, decision, comment: comment.trim() || null }),
    });
    setBusy(false);
    if (!res.ok) {
      setError(await errorText(res, "No se pudo registrar tu decisión."));
      await openDetail(selected.id);
      return;
    }
    const updated = (await res.json()) as ApprovalRequest;
    setSelected(updated);
    setComment("");
    setNotice(
      updated.status === "approved"
        ? "Aprobación final registrada. La extracción del documento quedó aprobada."
        : updated.status === "rejected"
          ? "Rechazo registrado. La solicitud quedó cerrada."
          : "Decisión registrada.",
    );
    await loadRequests();
  }

  async function cancel() {
    if (!orgId || !selected) return;
    if (!window.confirm("¿Cancelar esta solicitud de aprobación?")) return;
    setError(null);
    const res = await api(`/api/v1/approvals/requests/${selected.id}/cancel?organization_id=${orgId}`, {
      method: "POST",
    });
    if (!res.ok) {
      setError(await errorText(res, "No se pudo cancelar la solicitud."));
      return;
    }
    setSelected((await res.json()) as ApprovalRequest);
    setNotice("Solicitud cancelada.");
    await loadRequests();
  }

  async function createRequest(e: FormEvent) {
    e.preventDefault();
    if (!orgId || !requestDoc) return;
    setError(null);
    setNotice(null);
    const res = await api(`/api/v1/approvals/requests?organization_id=${orgId}`, {
      method: "POST",
      body: JSON.stringify({ document_id: requestDoc }),
    });
    if (!res.ok) {
      setError(await errorText(res, "No se pudo abrir la solicitud."));
      return;
    }
    const created = (await res.json()) as ApprovalRequest;
    setSelected(created);
    setRequestDoc("");
    setNotice("Solicitud abierta. Quienes deciden la primera etapa la verán en su bandeja.");
    await loadRequests();
  }

  function setStep(index: number, patch: Partial<StepForm>) {
    setWfSteps((prev) => prev.map((s, i) => (i === index ? { ...s, ...patch } : s)));
  }

  async function createWorkflow(e: FormEvent) {
    e.preventDefault();
    if (!orgId) return;
    setError(null);
    setNotice(null);
    const built = buildSteps(wfSteps);
    if ("error" in built) {
      setError(built.error);
      return;
    }
    const res = await api(`/api/v1/approvals/workflows?organization_id=${orgId}`, {
      method: "POST",
      body: JSON.stringify({
        name: wfName.trim() || "Flujo de aprobación",
        applies_to: wfAppliesTo.trim().toLowerCase() || "any",
        project_id: wfProject || null,
        separation_of_duties: wfSeparation,
        steps: built.steps,
      }),
    });
    if (!res.ok) {
      setError(await errorText(res, "No se pudo crear el flujo."));
      return;
    }
    setNotice("Flujo creado. Se usará en las próximas solicitudes de documentos a los que aplique.");
    setWfName("");
    setWfAppliesTo("any");
    setWfProject("");
    setWfSeparation(true);
    setWfSteps([{ ...EMPTY_STEP }]);
    await loadSetup();
  }

  async function toggleWorkflow(flow: ApprovalWorkflow) {
    if (!orgId) return;
    setError(null);
    const res = await api(`/api/v1/approvals/workflows/${flow.id}?organization_id=${orgId}`, {
      method: "PATCH",
      body: JSON.stringify({ active: !flow.active }),
    });
    if (!res.ok) {
      setError(await errorText(res, "No se pudo actualizar el flujo."));
      return;
    }
    await loadSetup();
  }

  async function deleteWorkflow(flow: ApprovalWorkflow) {
    if (!orgId) return;
    if (!window.confirm(`¿Eliminar el flujo «${flow.name}»? Las solicitudes cerradas conservan su historial.`)) return;
    setError(null);
    const res = await api(`/api/v1/approvals/workflows/${flow.id}?organization_id=${orgId}`, { method: "DELETE" });
    if (!res.ok) {
      setError(await errorText(res, "No se pudo eliminar el flujo."));
      return;
    }
    setNotice("Flujo eliminado.");
    await loadSetup();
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

  const emailOf = (id: string) =>
    members.find((m) => m.user_id === id)?.email ?? (me && me.id === id ? me.email : "persona designada");
  const projectName = (id: string | null) =>
    id ? (projects.find((p) => p.id === id)?.name ?? "Proyecto") : "Todos los proyectos";
  const deciders = members.filter((m) => m.role !== "VIEWER");
  const canCancel =
    selected !== null && selected.status === "pending" && (isAdmin || (me !== null && selected.created_by === me.id));

  return (
    <AppShell current="approvals" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={me?.email}>
      <PageHeader
        eyebrow="Aprobaciones"
        title="Flujos de aprobación multietapa"
        description="Un documento pasa por etapas en orden; cada etapa necesita sus aprobaciones y un rechazo cierra la solicitud. Al aprobarse la última etapa, la extracción queda aprobada."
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
            <h2 id="inbox-title">{view === "mine" ? "Esperan mi decisión" : "Historial de solicitudes"}</h2>
            <Badge tone={view === "mine" && page && page.total > 0 ? "warn" : "neutral"}>
              {page ? `${page.total}` : "…"}
            </Badge>
          </div>
          <div className="toolbar" role="group" aria-label="Vista de solicitudes">
            <button
              type="button"
              className={view === "mine" ? "btn-sm" : "btn-ghost btn-sm"}
              aria-pressed={view === "mine"}
              onClick={() => {
                setOffset(0);
                setView("mine");
              }}
            >
              Esperan mi decisión
            </button>
            <button
              type="button"
              className={view === "history" ? "btn-sm" : "btn-ghost btn-sm"}
              aria-pressed={view === "history"}
              onClick={() => {
                setOffset(0);
                setView("history");
              }}
            >
              Historial
            </button>
            {view === "history" && (
              <select
                aria-label="Filtrar por estado"
                value={statusFilter}
                onChange={(e) => {
                  setOffset(0);
                  setStatusFilter(e.target.value as ApprovalStatus | "");
                }}
              >
                <option value="">Todos los estados</option>
                {(Object.keys(STATUS_LABELS) as ApprovalStatus[]).map((s) => (
                  <option key={s} value={s}>
                    {STATUS_LABELS[s]}
                  </option>
                ))}
              </select>
            )}
          </div>

          {!page || page.items.length === 0 ? (
            <EmptyState
              title={view === "mine" ? "Nada pendiente" : "Sin solicitudes"}
              description={
                view === "mine"
                  ? "Cuando una etapa que puedes decidir esté esperando, la solicitud aparecerá aquí."
                  : "Las solicitudes de documentos que puedes ver aparecerán aquí."
              }
            />
          ) : (
            <ul className="clean-list">
              {page.items.map((r) => (
                <li key={r.id}>
                  <div>
                    <strong>{r.document_filename}</strong>
                    <div style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
                      {progressLabel(r)} · {r.created_at ? formatDateTimeCL(r.created_at) : ""}
                    </div>
                  </div>
                  <div className="toolbar">
                    <Badge tone={STATUS_TONES[r.status]}>{STATUS_LABELS[r.status]}</Badge>
                    <button type="button" className="btn-ghost btn-sm" onClick={() => void openDetail(r.id)}>
                      {r.can_decide ? "Decidir" : "Ver detalle"}
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}
          {page && page.total > PAGE && (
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
                {offset + 1}–{Math.min(offset + PAGE, page.total)} de {page.total}
              </span>
              <button
                type="button"
                className="btn-ghost btn-sm"
                disabled={offset + PAGE >= page.total}
                onClick={() => setOffset(offset + PAGE)}
              >
                Siguientes
              </button>
            </div>
          )}

          <form onSubmit={createRequest}>
            <label>
              Solicitar aprobación de un documento
              <select value={requestDoc} onChange={(e) => setRequestDoc(e.target.value)} required>
                <option value="">Elige un documento…</option>
                {documents.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.filename}
                  </option>
                ))}
              </select>
            </label>
            <button type="submit" disabled={!requestDoc}>
              Abrir solicitud
            </button>
          </form>
        </section>

        <section className="panel stack" aria-labelledby="detail-title">
          <div className="section-head">
            <h2 id="detail-title">Detalle</h2>
            {selected && <Badge tone={STATUS_TONES[selected.status]}>{STATUS_LABELS[selected.status]}</Badge>}
          </div>
          {!selected ? (
            <EmptyState title="Elige una solicitud" description="Verás sus etapas, quién decidió y con qué comentario." />
          ) : (
            <>
              <div>
                <strong>{selected.document_filename}</strong>
                <div style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
                  <Link href={`/documents/${selected.document_id}`}>Ver documento</Link>
                  {selected.separation_of_duties ? " · Con separación de funciones" : ""}
                </div>
              </div>
              <ol className="clean-list" aria-label="Etapas">
                {selected.steps.map((step, i) => {
                  const done = selected.status === "approved" || i < selected.current_step;
                  const current = selected.status === "pending" && i === selected.current_step;
                  const decisions = (selected.decisions ?? []).filter((d) => d.step === i);
                  return (
                    <li key={i}>
                      <div>
                        <strong>
                          {i + 1}. {step.name}
                        </strong>
                        <div style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>{describeStep(step, emailOf)}</div>
                        {decisions.map((d) => (
                          <div key={d.id} style={{ fontSize: 12 }}>
                            {d.decision === "approve" ? "Aprobó" : "Rechazó"} {d.user_email ?? "una persona"}
                            {d.created_at ? ` · ${formatDateTimeCL(d.created_at)}` : ""}
                            {d.comment ? ` · «${d.comment}»` : ""}
                          </div>
                        ))}
                      </div>
                      <Badge tone={done ? "ok" : current ? "warn" : "neutral"}>
                        {done ? "Completa" : current ? `${selected.approvals_at_current_step ?? 0}/${step.required_approvals}` : "Pendiente"}
                      </Badge>
                    </li>
                  );
                })}
              </ol>
              {selected.can_decide && (
                <div className="stack">
                  <label>
                    Comentario (opcional)
                    <textarea
                      value={comment}
                      maxLength={MAX_COMMENT}
                      onChange={(e) => setComment(e.target.value)}
                      rows={3}
                    />
                  </label>
                  <div className="toolbar">
                    <button type="button" disabled={busy} onClick={() => void decide("approve")}>
                      Aprobar etapa {selected.current_step + 1}
                    </button>
                    <button
                      type="button"
                      className="btn-secondary"
                      style={{ color: "var(--danger)" }}
                      disabled={busy}
                      onClick={() => void decide("reject")}
                    >
                      Rechazar
                    </button>
                  </div>
                </div>
              )}
              {canCancel && (
                <button type="button" className="btn-ghost btn-sm" onClick={() => void cancel()}>
                  Cancelar solicitud
                </button>
              )}
            </>
          )}
        </section>
      </div>

      <section className="panel stack" aria-labelledby="flows-title">
        <div className="section-head">
          <h2 id="flows-title">Flujos de la organización</h2>
          <Badge>{workflows.length} / 50</Badge>
        </div>

        {isAdmin && (
          <form onSubmit={createWorkflow}>
            <label>
              Nombre
              <input
                type="text"
                value={wfName}
                maxLength={120}
                onChange={(e) => setWfName(e.target.value)}
                placeholder="Facturas sobre $5.000.000"
              />
            </label>
            <label>
              Aplica a la categoría (o «any» para todas)
              <input
                type="text"
                value={wfAppliesTo}
                maxLength={64}
                onChange={(e) => setWfAppliesTo(e.target.value)}
                placeholder="invoice"
                required
              />
            </label>
            <label>
              Proyecto
              <select value={wfProject} onChange={(e) => setWfProject(e.target.value)}>
                <option value="">Todos los proyectos</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="inline-check">
              <input type="checkbox" checked={wfSeparation} onChange={(e) => setWfSeparation(e.target.checked)} />
              <span>Separación de funciones: quien abre la solicitud no la aprueba</span>
            </label>

            {wfSteps.map((step, i) => (
              <fieldset key={i} className="stack">
                <legend>Etapa {i + 1}</legend>
                <label>
                  Nombre de la etapa
                  <input
                    type="text"
                    value={step.name}
                    maxLength={80}
                    onChange={(e) => setStep(i, { name: e.target.value })}
                    required
                  />
                </label>
                <label>
                  Quién decide
                  <select
                    value={step.mode === "people" ? "people" : step.role}
                    onChange={(e) =>
                      e.target.value === "people"
                        ? setStep(i, { mode: "people" })
                        : setStep(i, { mode: "role", role: e.target.value as "member" | "admin" })
                    }
                  >
                    <option value="member">Miembros o superior</option>
                    <option value="admin">Administradores</option>
                    <option value="people">Personas específicas</option>
                  </select>
                </label>
                {step.mode === "people" && (
                  <label>
                    Personas (Ctrl o Cmd para elegir varias)
                    <select
                      multiple
                      value={step.userIds}
                      onChange={(e) => setStep(i, { userIds: Array.from(e.target.selectedOptions, (o) => o.value) })}
                    >
                      {deciders.map((m) => (
                        <option key={m.user_id} value={m.user_id}>
                          {m.email}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                <label>
                  Aprobaciones requeridas
                  <input
                    type="number"
                    min={1}
                    max={MAX_REQUIRED}
                    value={step.required}
                    onChange={(e) => setStep(i, { required: e.target.value })}
                  />
                </label>
                {wfSteps.length > 1 && (
                  <button
                    type="button"
                    className="btn-ghost btn-sm"
                    onClick={() => setWfSteps((prev) => prev.filter((_, j) => j !== i))}
                  >
                    Quitar etapa
                  </button>
                )}
              </fieldset>
            ))}
            <div className="toolbar">
              <button
                type="button"
                className="btn-secondary"
                disabled={wfSteps.length >= MAX_STEPS}
                onClick={() => setWfSteps((prev) => [...prev, { ...EMPTY_STEP }])}
              >
                Agregar etapa
              </button>
              <button type="submit" disabled={workflows.length >= 50}>
                Crear flujo
              </button>
            </div>
          </form>
        )}

        {workflows.length === 0 ? (
          <EmptyState
            title="Sin flujos"
            description={
              isAdmin
                ? "Crea un flujo para que los documentos pasen por aprobación en etapas."
                : "Un administrador de la organización puede crear flujos de aprobación."
            }
          />
        ) : (
          <ul className="clean-list">
            {workflows.map((w) => (
              <li key={w.id}>
                <div>
                  <strong>{w.name}</strong>
                  <div style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
                    {w.applies_to === "any" ? "Todas las categorías" : `Categoría «${w.applies_to}»`} ·{" "}
                    {projectName(w.project_id)}
                    {w.separation_of_duties ? " · Separación de funciones" : ""}
                  </div>
                  {w.steps.map((s, i) => (
                    <div key={i} style={{ fontSize: 12 }}>
                      {i + 1}. {s.name}: {describeStep(s, emailOf)}
                    </div>
                  ))}
                </div>
                <div className="toolbar">
                  <Badge tone={w.active ? "ok" : "neutral"}>{w.active ? "Activo" : "Pausado"}</Badge>
                  {isAdmin && (
                    <>
                      <button type="button" className="btn-ghost btn-sm" onClick={() => void toggleWorkflow(w)}>
                        {w.active ? "Pausar" : "Activar"}
                      </button>
                      <button
                        type="button"
                        className="btn-ghost btn-sm"
                        style={{ color: "var(--danger)" }}
                        onClick={() => void deleteWorkflow(w)}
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
    </AppShell>
  );
}
