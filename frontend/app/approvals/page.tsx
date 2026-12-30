"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import AppShell from "../../components/AppShell";
import { PenTick } from "../../components/PenMark";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import {
  type ApprovalDecision,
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
import { count, fieldLabel } from "../../lib/fieldLabels";
import { formatDateCL, formatDateTimeCL, translateCategory } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";
import "./approvals.css";

type Project = { id: string; name: string };
type DocumentRow = { id: string; filename: string };
type Member = { user_id: string; email: string; role: string };

const PAGE = 20;
const MAX_WORKFLOWS = 50;

// What a flow can be limited to by name; an organization's own category is typed in.
const CATEGORIES = [
  "invoice",
  "contract",
  "policy",
  "financial_report",
  "receipt",
  "technical",
  "spreadsheet",
  "presentation",
  "general",
];

async function errorText(res: Response, fallback: string): Promise<string> {
  const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
  const detail = body.detail as { pending_fields?: unknown } | null | undefined;
  if (detail && typeof detail === "object" && Array.isArray(detail.pending_fields)) {
    // The missing fields by the name people see, not the one the API uses.
    const pending_fields = detail.pending_fields.map((name) => fieldLabel(String(name)));
    return approvalErrorMessage({ ...detail, pending_fields }, fallback);
  }
  return approvalErrorMessage(body.detail, fallback);
}

/** What one person decided, as it would be on paper: their tick, their name and the day. */
function Signature({ decision: d, fresh }: { decision: ApprovalDecision; fresh: boolean }) {
  const approved = d.decision === "approve";
  return (
    <li className={approved ? "approvals-signature" : "approvals-signature rejected"}>
      {approved && <PenTick seed={d.id} draw={fresh} />}
      <span>
        <strong>{d.user_email ?? "Una persona"}</strong> {approved ? "aprobó" : "rechazó"}
        {d.created_at && (
          <>
            {" "}
            el <span className="tabular">{formatDateTimeCL(d.created_at)}</span>
          </>
        )}
        {d.comment && <span className="approvals-comment">«{d.comment}»</span>}
      </span>
    </li>
  );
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
  const [freshId, setFreshId] = useState<string | null>(null);
  const slipTitle = useRef<HTMLHeadingElement>(null);
  const [busy, setBusy] = useState(false);
  const [workflows, setWorkflows] = useState<ApprovalWorkflow[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [documents, setDocuments] = useState<DocumentRow[]>([]);
  const [members, setMembers] = useState<Member[]>([]);
  const [requestDoc, setRequestDoc] = useState("");
  const [wfName, setWfName] = useState("");
  const [wfAppliesTo, setWfAppliesTo] = useState("any");
  const [wfOwnCategory, setWfOwnCategory] = useState(false);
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

  // On a phone the slip is below the list: take the reader to it when another one opens.
  const selectedId = selected?.id;
  useEffect(() => {
    if (selectedId) slipTitle.current?.focus();
  }, [selectedId]);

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
    if (decision === "reject" && !window.confirm("¿Rechazar? La solicitud se cierra y no pasa a las etapas que siguen.")) {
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
      setError(await errorText(res, "No se pudo guardar tu decisión. Prueba de nuevo en un momento."));
      await openDetail(selected.id);
      return;
    }
    const updated = (await res.json()) as ApprovalRequest;
    setSelected(updated);
    setFreshId(updated.decisions?.filter((d) => d.user_id === me?.id).at(-1)?.id ?? null);
    setComment("");
    setNotice(
      updated.status === "approved"
        ? "Diste el último visto bueno. Los datos del documento quedaron aprobados."
        : updated.status === "rejected"
          ? "Rechazaste la solicitud. Quedó cerrada."
          : "Diste tu visto bueno.",
    );
    await loadRequests();
  }

  async function cancel() {
    if (!orgId || !selected) return;
    if (!window.confirm("¿Cancelar esta solicitud de aprobación? Nadie más podrá decidir sobre ella.")) return;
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
    setNotice("Solicitud abierta. Quienes deciden la primera etapa ya la ven en sus Aprobaciones.");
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
    setNotice("Flujo creado. Se usa desde la próxima solicitud de los documentos que le tocan.");
    setWfName("");
    setWfAppliesTo("any");
    setWfOwnCategory(false);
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
    members.find((m) => m.user_id === id)?.email ?? (me && me.id === id ? me.email : "una persona elegida");
  const projectName = (id: string | null) =>
    id ? `en ${projects.find((p) => p.id === id)?.name ?? "un proyecto"}` : "en todos los proyectos";
  const deciders = members.filter((m) => m.role !== "VIEWER");
  const canCancel =
    selected !== null && selected.status === "pending" && (isAdmin || (me !== null && selected.created_by === me.id));
  const missingNow =
    selected?.status === "pending"
      ? Math.max(
          1,
          (selected.steps[selected.current_step]?.required_approvals ?? 1) - (selected.approvals_at_current_step ?? 0),
        )
      : 0;
  const lastWord = selected !== null && selected.current_step === selected.steps.length - 1 && missingNow === 1;

  function show(next: "mine" | "history") {
    if (next === view) return;
    setOffset(0);
    setPage(null);
    setView(next);
  }

  return (
    <AppShell current="approvals" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={me?.email}>
      <PageHeader title="Aprobaciones" />

      {error && (
        <AlertBanner tone="danger" role="alert">
          {error}
        </AlertBanner>
      )}
      {notice && <AlertBanner tone="ok">{notice}</AlertBanner>}

      <div className="stack">
        <div className={selected ? "approvals-desk open" : "approvals-desk"}>
          <section className="stack" aria-label="Solicitudes">
            <div className="tabs" role="group" aria-label="Qué solicitudes ver">
              <button
                type="button"
                className={view === "mine" ? "active" : ""}
                aria-pressed={view === "mine"}
                onClick={() => show("mine")}
              >
                Esperan tu visto bueno
              </button>
              <button
                type="button"
                className={view === "history" ? "active" : ""}
                aria-pressed={view === "history"}
                onClick={() => show("history")}
              >
                Todas las solicitudes
              </button>
            </div>

            {view === "history" && (
              <label className="approvals-status">
                Estado
                <select
                  value={statusFilter}
                  onChange={(e) => {
                    setOffset(0);
                    setStatusFilter(e.target.value as ApprovalStatus | "");
                  }}
                >
                  <option value="">Todos</option>
                  {(Object.keys(STATUS_LABELS) as ApprovalStatus[]).map((s) => (
                    <option key={s} value={s}>
                      {STATUS_LABELS[s]}
                    </option>
                  ))}
                </select>
              </label>
            )}

            {!page ? (
              !error && <p role="status">Buscando solicitudes.</p>
            ) : page.items.length === 0 ? (
              <EmptyState
                title={
                  view === "mine"
                    ? "Nada espera tu visto bueno"
                    : statusFilter
                      ? "Ninguna solicitud está en ese estado"
                      : "Todavía nadie ha pedido una aprobación"
                }
                description={
                  view === "mine"
                    ? "Cuando un documento llegue a una etapa que decides tú, aparece aquí."
                    : "Cuando alguien pida aprobar un documento, queda aquí con quién decidió y cuándo."
                }
              />
            ) : (
              <>
                <h2 className="approvals-count">
                  {view === "mine" ? (
                    <>
                      <mark>{count(page.total, "documento", "documentos")}</mark>{" "}
                      {page.total === 1 ? "espera" : "esperan"} tu visto bueno
                    </>
                  ) : (
                    count(page.total, "solicitud", "solicitudes")
                  )}
                </h2>
                <ul className="approvals-list">
                  {page.items.map((r) => (
                    <li key={r.id} aria-current={r.id === selectedId ? "true" : undefined}>
                      <div className="approvals-name">
                        <strong>{r.document_filename}</strong>
                        <span className="quiet">
                          {r.status === "pending" ? `${progressLabel(r)}, pedida` : "Pedida"}
                          {r.created_at && (
                            <>
                              {" "}
                              el <span className="approvals-date">{formatDateCL(r.created_at)}</span>
                            </>
                          )}
                        </span>
                      </div>
                      {view === "history" && r.status !== "pending" && (
                        <span className="approvals-state">
                          {r.status === "approved" ? (
                            <span className="approvals-approved">
                              <PenTick seed={r.id} />
                              {STATUS_LABELS.approved}
                            </span>
                          ) : (
                            <Badge tone={STATUS_TONES[r.status]}>{STATUS_LABELS[r.status]}</Badge>
                          )}
                        </span>
                      )}
                      <button
                        type="button"
                        className={r.can_decide ? "btn-sm" : "btn-secondary btn-sm"}
                        aria-label={`${r.can_decide ? "Revisar" : "Ver"} ${r.document_filename}`}
                        onClick={() => void openDetail(r.id)}
                      >
                        {r.can_decide ? "Revisar" : "Ver"}
                      </button>
                    </li>
                  ))}
                </ul>
              </>
            )}
            {page && page.total > PAGE && (
              <div className="toolbar">
                <button
                  type="button"
                  className="btn-secondary btn-sm"
                  disabled={offset === 0}
                  onClick={() => setOffset(Math.max(0, offset - PAGE))}
                >
                  Anteriores
                </button>
                <span className="quiet">
                  {offset + 1} a {Math.min(offset + PAGE, page.total)} de {page.total}
                </span>
                <button
                  type="button"
                  className="btn-secondary btn-sm"
                  disabled={offset + PAGE >= page.total}
                  onClick={() => setOffset(offset + PAGE)}
                >
                  Siguientes
                </button>
              </div>
            )}
          </section>

          {selected && (
            <section className="approvals-slip" aria-labelledby="slip-title">
              <div className="approvals-sheet">
                <div className="approvals-sheet-head">
                  <h2 id="slip-title" ref={slipTitle} tabIndex={-1}>
                    {selected.document_filename}
                  </h2>
                  <button type="button" className="btn-ghost btn-sm" onClick={() => setSelected(null)}>
                    Cerrar
                  </button>
                </div>
                <p>
                  <Link href={`/documents/${selected.document_id}`}>Abrir el documento</Link>
                </p>
                <p className="quiet">
                  Pedida{selected.created_at ? ` el ${formatDateCL(selected.created_at)}` : ""}.
                  {selected.separation_of_duties && " Quien pidió esta aprobación no puede darla."}
                </p>

                <ol className="approvals-steps">
                  {selected.steps.map((step, i) => {
                    const current = selected.status === "pending" && i === selected.current_step;
                    const decisions = (selected.decisions ?? []).filter((d) => d.step === i);
                    return (
                      <li key={i}>
                        <div className="approvals-step-head">
                          <h3>
                            {i + 1}. {step.name}
                          </h3>
                          {current &&
                            (selected.can_decide ? (
                              <Badge tone="warn">Te toca a ti</Badge>
                            ) : (
                              <span className="quiet">
                                {missingNow === 1 ? "Falta 1 aprobación" : `Faltan ${missingNow} aprobaciones`}
                              </span>
                            ))}
                        </div>
                        <p className="quiet">{describeStep(step, emailOf)}</p>
                        {decisions.length > 0 && (
                          <ul className="approvals-signatures">
                            {decisions.map((d) => (
                              <Signature key={d.id} decision={d} fresh={d.id === freshId} />
                            ))}
                          </ul>
                        )}
                      </li>
                    );
                  })}
                </ol>

                {selected.status !== "pending" && (
                  <p className={selected.status === "rejected" ? "approvals-end rejected" : "approvals-end"}>
                    {selected.status === "approved"
                      ? "Aprobada en todas sus etapas"
                      : selected.status === "rejected"
                        ? "Rechazada"
                        : "Cancelada"}
                    {selected.closed_at ? ` el ${formatDateCL(selected.closed_at)}` : ""}.
                  </p>
                )}

                {selected.can_decide && (
                  <div className="approvals-decide">
                    <label>
                      Comentario (opcional)
                      <textarea
                        value={comment}
                        maxLength={MAX_COMMENT}
                        onChange={(e) => setComment(e.target.value)}
                        rows={2}
                      />
                    </label>
                    {lastWord && <p>Es el último que falta: con él quedan aprobados los datos del documento.</p>}
                    <div className="toolbar">
                      <button type="button" disabled={busy} onClick={() => void decide("approve")}>
                        Dar mi visto bueno
                      </button>
                      <button
                        type="button"
                        className="btn-secondary approvals-reject"
                        disabled={busy}
                        onClick={() => void decide("reject")}
                      >
                        Rechazar
                      </button>
                    </div>
                  </div>
                )}
                {canCancel && (
                  <button type="button" className="btn-ghost btn-sm danger approvals-cancel" onClick={() => void cancel()}>
                    Cancelar solicitud
                  </button>
                )}
              </div>
            </section>
          )}
        </div>

        <section className="panel stack" aria-labelledby="ask-title">
          <h2 id="ask-title">Pedir una aprobación</h2>
          <form onSubmit={createRequest} className="approvals-ask">
            <label>
              Documento
              <select value={requestDoc} onChange={(e) => setRequestDoc(e.target.value)} required>
                <option value="">{documents.length > 0 ? "Elige uno" : "Todavía no hay documentos"}</option>
                {documents.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.filename}
                  </option>
                ))}
              </select>
            </label>
            <button type="submit" className="btn-secondary" disabled={!requestDoc}>
              Pedir aprobación
            </button>
          </form>
        </section>

        <section className="panel stack" aria-labelledby="flows-title">
          <div className="section-head">
            <h2 id="flows-title">Quién aprueba qué</h2>
            {workflows.length > 0 && (
              <span className="quiet">
                {workflows.length} de {MAX_WORKFLOWS} flujos
              </span>
            )}
          </div>
          <p>
            Un flujo dice por qué etapas pasa un documento y quién decide en cada una. Las etapas van en orden, y un solo
            rechazo cierra la solicitud.
          </p>

          {workflows.length === 0 ? (
            <EmptyState
              title="Todavía no hay flujos de aprobación"
              description={
                isAdmin
                  ? "Crea el primero aquí abajo: por ejemplo, que toda factura la vea primero el área y después gerencia."
                  : "Los crea alguien que administre la organización. Sin uno, no se puede pedir una aprobación."
              }
            />
          ) : (
            <ul className="approvals-flows">
              {workflows.map((w) => (
                <li key={w.id}>
                  <div>
                    <h3>
                      {w.name} {!w.active && <Badge>En pausa</Badge>}
                    </h3>
                    <p className="quiet">
                      {w.applies_to === "any" ? "Todos los documentos" : translateCategory(w.applies_to)},{" "}
                      {projectName(w.project_id)}.
                      {w.separation_of_duties ? " Quien pide la aprobación no puede darla." : ""}
                    </p>
                    <ol>
                      {w.steps.map((s, i) => (
                        <li key={i}>
                          <strong>{s.name}</strong>, {describeStep(s, emailOf)}
                        </li>
                      ))}
                    </ol>
                  </div>
                  {isAdmin && (
                    <div className="toolbar">
                      <button
                        type="button"
                        className="btn-ghost btn-sm"
                        aria-label={`${w.active ? "Pausar" : "Activar"} ${w.name}`}
                        onClick={() => void toggleWorkflow(w)}
                      >
                        {w.active ? "Pausar" : "Activar"}
                      </button>
                      <button
                        type="button"
                        className="btn-ghost btn-sm danger"
                        aria-label={`Eliminar ${w.name}`}
                        onClick={() => void deleteWorkflow(w)}
                      >
                        Eliminar
                      </button>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}

          {isAdmin && (
            <details className="more-filters">
              <summary>Crear un flujo</summary>
              <form onSubmit={createWorkflow} className="approvals-flow-form">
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
                <div className="grid-2">
                  <label>
                    Qué documentos
                    <select
                      value={wfOwnCategory ? "own" : wfAppliesTo}
                      onChange={(e) => {
                        const own = e.target.value === "own";
                        setWfOwnCategory(own);
                        setWfAppliesTo(own ? "" : e.target.value);
                      }}
                    >
                      <option value="any">Todos</option>
                      {CATEGORIES.map((c) => (
                        <option key={c} value={c}>
                          {translateCategory(c)}
                        </option>
                      ))}
                      <option value="own">Otra categoría de tu organización</option>
                    </select>
                  </label>
                  <label>
                    De qué proyecto
                    <select value={wfProject} onChange={(e) => setWfProject(e.target.value)}>
                      <option value="">Todos</option>
                      {projects.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.name}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
                {wfOwnCategory && (
                  <label>
                    Nombre de la categoría, igual que en Clasificación
                    <input
                      type="text"
                      value={wfAppliesTo}
                      maxLength={64}
                      onChange={(e) => setWfAppliesTo(e.target.value)}
                      required
                    />
                  </label>
                )}
                <label className="inline-check">
                  <input type="checkbox" checked={wfSeparation} onChange={(e) => setWfSeparation(e.target.checked)} />
                  <span>Quien pide la aprobación no puede darla (separación de funciones)</span>
                </label>

                {wfSteps.map((step, i) => (
                  <fieldset key={i} className="approvals-flow-step">
                    <legend>Etapa {i + 1}</legend>
                    <div className="approvals-step-fields">
                      <label>
                        Nombre de la etapa
                        <input
                          type="text"
                          value={step.name}
                          maxLength={80}
                          onChange={(e) => setStep(i, { name: e.target.value })}
                          placeholder={i === 0 ? "Revisión del área" : "Gerencia"}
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
                          <option value="member">Miembros o administradores</option>
                          <option value="admin">Solo administradores</option>
                          <option value="people">Las personas que elijas</option>
                        </select>
                      </label>
                      <label>
                        Aprobaciones que pide
                        <input
                          type="number"
                          min={1}
                          max={MAX_REQUIRED}
                          value={step.required}
                          onChange={(e) => setStep(i, { required: e.target.value })}
                        />
                      </label>
                    </div>
                    {step.mode === "people" && (
                      <div className="approvals-people" role="group" aria-label={`Personas que deciden la etapa ${i + 1}`}>
                        {deciders.map((m) => (
                          <label key={m.user_id} className="inline-check">
                            <input
                              type="checkbox"
                              checked={step.userIds.includes(m.user_id)}
                              onChange={(e) =>
                                setStep(i, {
                                  userIds: e.target.checked
                                    ? [...step.userIds, m.user_id]
                                    : step.userIds.filter((id) => id !== m.user_id),
                                })
                              }
                            />
                            <span>{m.email}</span>
                          </label>
                        ))}
                      </div>
                    )}
                    {wfSteps.length > 1 && (
                      <button
                        type="button"
                        className="btn-ghost btn-sm danger"
                        aria-label={`Quitar la etapa ${i + 1}`}
                        onClick={() => setWfSteps((prev) => prev.filter((_, j) => j !== i))}
                      >
                        Quitar etapa
                      </button>
                    )}
                  </fieldset>
                ))}
                <div className="toolbar">
                  <button type="submit" disabled={workflows.length >= MAX_WORKFLOWS}>
                    Crear flujo
                  </button>
                  <button
                    type="button"
                    className="btn-secondary"
                    disabled={wfSteps.length >= MAX_STEPS}
                    onClick={() => setWfSteps((prev) => [...prev, { ...EMPTY_STEP }])}
                  >
                    Agregar otra etapa
                  </button>
                </div>
              </form>
            </details>
          )}
        </section>
      </div>
    </AppShell>
  );
}
