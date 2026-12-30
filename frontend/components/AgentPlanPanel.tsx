"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { api } from "../lib/api";
import {
  AgentPlan,
  canCancel,
  excelFilename,
  planCodeMessage,
  planErrorMessage,
  planStatusLabel,
  progressPercent,
  shouldPoll,
  stepStatusLabel,
} from "../lib/agentPlans";
import { APP_NAME } from "../lib/brand";
import { count, fieldLabel, toShown } from "../lib/fieldLabels";
import { formatDateTimeCL } from "../lib/format";
import { AlertBanner, Badge } from "./ui";

type PlanSummary = {
  id: string;
  status: string;
  order_preview: string;
  progress: { done: number; total: number };
  created_at: string;
};

const POLL_MS = 2000;

// The API names its tools without accents; these are the same steps in the words of the office.
const STEP_NAMES: Record<string, string> = {
  search_documents: "Buscar documentos",
  search_fragments: "Buscar dentro de los documentos",
  get_extracted_fields: "Reunir los datos leídos",
  compare_documents: "Comparar documentos",
  aggregate_amounts: "Sumar los montos",
  extract_dates_and_deadlines: "Buscar fechas y vencimientos",
  identify_entities: "Buscar los RUT",
  summarize_document: "Resumir",
  get_processing_status: "Ver qué documentos ya se leyeron",
  generate_excel: "Hacer el Excel",
  delete_document: "Eliminar un documento",
};

/** Plain text while things go as expected; a mark only when it waits for someone or went wrong. */
function Status({ status, label }: { status: string; label: string }) {
  if (status === "awaiting_confirmation") return <Badge tone="warn">{label}</Badge>;
  if (status === "failed" || status === "rejected") return <Badge tone="danger">{label}</Badge>;
  if (status === "completed") return <Badge tone="ok">{label}</Badge>;
  return <span className="quiet">{label}</span>;
}

async function errorOf(res: Response): Promise<string> {
  const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
  return planErrorMessage(res.status, body.detail);
}

/**
 * Agent plans (M8), in the orders of /assistant and with its styles: the person writes an order, sees the proposed steps, runs them, follows the
 * progress (polling while queued or running), confirms or rejects a sensitive step, cancels, and
 * downloads the Excel of a "Generar Excel" step through the authenticated endpoint.
 */
export default function AgentPlanPanel({
  orgId,
  projectScope,
  selectedDocIds,
}: {
  orgId: string;
  projectScope: string;
  selectedDocIds: string[];
}) {
  const [order, setOrder] = useState("");
  const [plan, setPlan] = useState<AgentPlan | null>(null);
  const [recent, setRecent] = useState<PlanSummary[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const loadRecent = useCallback(async () => {
    if (!orgId) return;
    const res = await api(`/api/v1/assistant/plans?organization_id=${orgId}`);
    if (res.ok) setRecent((await res.json()) as PlanSummary[]);
  }, [orgId]);

  const refresh = useCallback(
    async (planId: string) => {
      const res = await api(`/api/v1/assistant/plans/${planId}?organization_id=${orgId}`);
      if (!res.ok) {
        setError(await errorOf(res));
        return;
      }
      setPlan((await res.json()) as AgentPlan);
    },
    [orgId],
  );

  useEffect(() => {
    void Promise.resolve().then(loadRecent);
  }, [loadRecent]);

  useEffect(() => {
    if (!plan || !shouldPoll(plan.status)) return;
    const timer = setTimeout(() => void refresh(plan.id), POLL_MS);
    return () => clearTimeout(timer);
  }, [plan, refresh]);

  async function propose(e: FormEvent) {
    e.preventDefault();
    if (!orgId || order.trim().length < 2 || busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const body: Record<string, unknown> = { order: order.trim() };
      if (projectScope) body.project_id = projectScope;
      if (selectedDocIds.length > 0) body.document_ids = selectedDocIds;
      const res = await api(`/api/v1/assistant/plans?organization_id=${orgId}`, {
        method: "POST",
        body: JSON.stringify(body),
      });
      if (!res.ok) {
        setError(await errorOf(res));
        return;
      }
      setPlan((await res.json()) as AgentPlan);
      await loadRecent();
    } finally {
      setBusy(false);
    }
  }

  async function act(path: "run" | "cancel") {
    if (!plan) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api(`/api/v1/assistant/plans/${plan.id}/${path}?organization_id=${orgId}`, {
        method: "POST",
      });
      if (!res.ok) {
        setError(await errorOf(res));
        return;
      }
      setPlan((await res.json()) as AgentPlan);
      if (path === "cancel") setNotice("Plan cancelado.");
      await loadRecent();
    } finally {
      setBusy(false);
    }
  }

  async function resolveAction(actionId: string, approved: boolean) {
    if (!plan) return;
    setBusy(true);
    setError(null);
    try {
      const res = await api(`/api/v1/assistant/confirm/${actionId}?organization_id=${orgId}`, {
        method: "POST",
        body: JSON.stringify({ approved }),
      });
      if (!res.ok) {
        setError(await errorOf(res));
        return;
      }
      setNotice(approved ? "Lo confirmaste: el plan sigue." : "Lo rechazaste: el plan se detuvo.");
      await refresh(plan.id);
    } finally {
      setBusy(false);
    }
  }

  async function downloadExcel(stepIndex: number) {
    if (!plan) return;
    setError(null);
    const res = await api(`/api/v1/assistant/plans/${plan.id}/excel?organization_id=${orgId}&step=${stepIndex}`);
    if (!res.ok) {
      setError(await errorOf(res));
      return;
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = excelFilename(res.headers.get("Content-Disposition"), `docmind-plan-paso-${stepIndex + 1}.xlsx`);
    a.click();
    URL.revokeObjectURL(url);
  }

  return (
    <details className="assistant-order">
      <summary>Pedir un trabajo de varios pasos</summary>
      <div className="stack">
        <p>
          Por ejemplo, resumir los contratos de un proyecto, sumar sus montos y dejarlo en Excel. {APP_NAME} arma un
          plan, tú lo revisas y recién cuando lo ejecutas empieza. Trabaja con los mismos documentos que elegiste
          arriba, en «Buscar en».
        </p>

        {error && (
          <AlertBanner tone="danger" role="alert">
            {error}
          </AlertBanner>
        )}
        {notice && <AlertBanner>{notice}</AlertBanner>}

        <form onSubmit={propose} className="assistant-plan-form">
          <label htmlFor="agent-plan-order">
            Qué necesitas
            <textarea
              id="agent-plan-order"
              rows={2}
              maxLength={2000}
              value={order}
              onChange={(e) => setOrder(e.target.value)}
              placeholder="Resume los contratos, suma los montos y déjalo en Excel"
            />
          </label>
          <button type="submit" className="btn-secondary" disabled={busy || order.trim().length < 2}>
            Armar el plan
          </button>
        </form>

        {plan && (
          <section className="stack" aria-label="Plan">
            <div className="section-head">
              <h3>{plan.order || "Plan"}</h3>
              <Status status={plan.status} label={planStatusLabel(plan.status)} />
            </div>
            {plan.warnings.length > 0 && (
              <AlertBanner tone="warn">
                {plan.warnings.includes("DELETE_NEEDS_ONE_DOCUMENT")
                  ? "Para eliminar, elige un solo documento en «Buscar en». Ese paso no quedó en el plan."
                  : "Este plan se armó con reglas fijas, porque la propuesta del modelo no era válida. Míralo bien antes de ejecutarlo."}
              </AlertBanner>
            )}
            <div className="meter">
              <div className="meter-head">
                <span>
                  {plan.progress.done} de {count(plan.progress.total, "paso listo", "pasos listos")}
                  {plan.mode === "async" && ", se hace en segundo plano"}
                </span>
                {shouldPoll(plan.status) && <span>Se actualiza solo</span>}
              </div>
              <div
                className="progress"
                role="progressbar"
                aria-label="Progreso del plan"
                aria-valuemin={0}
                aria-valuemax={plan.progress.total}
                aria-valuenow={plan.progress.done}
              >
                <span style={{ width: `${progressPercent(plan.progress)}%` }} />
              </div>
            </div>
            {plan.error && <AlertBanner tone="danger">{planCodeMessage(plan.error)}</AlertBanner>}

            <ol className="assistant-plan-steps">
              {plan.steps.map((step) => (
                <li key={step.index}>
                  <div className="section-head">
                    <strong>{STEP_NAMES[step.tool] ?? step.label}</strong>
                    <Status status={step.status} label={stepStatusLabel(step.status)} />
                  </div>
                  {step.sensitive && step.status === "pending" && (
                    <p className="quiet">Antes de hacerlo te pide confirmación.</p>
                  )}
                  {step.summary && <p>{step.summary}</p>}
                  {step.error && <p className="doc-failure">{planCodeMessage(step.error)}</p>}
                  {step.table && step.table.rows.length > 0 && (
                    <>
                      <div
                        className="table-wrap"
                        tabIndex={0}
                        role="region"
                        aria-label={step.table.title || STEP_NAMES[step.tool] || step.label}
                      >
                        <table>
                          <thead>
                            <tr>
                              {step.table.columns.map((col) => (
                                <th key={col}>{fieldLabel(col)}</th>
                              ))}
                            </tr>
                          </thead>
                          <tbody>
                            {step.table.rows.map((row, ridx) => (
                              <tr key={ridx}>
                                {row.map((cell, cidx) => (
                                  <td key={cidx} className="printed">
                                    {fieldLabel(toShown(String(cell ?? "")))}
                                  </td>
                                ))}
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                      {step.table.total_rows !== undefined && step.table.total_rows > step.table.rows.length && (
                        <p className="quiet">
                          Se ven {step.table.rows.length} de {count(step.table.total_rows, "fila", "filas")}.
                        </p>
                      )}
                    </>
                  )}
                  {step.pending_action && step.pending_action.status === "pending" && (
                    <div className="assistant-confirm">
                      <p>{step.pending_action.summary}</p>
                      <div className="toolbar">
                        <button
                          type="button"
                          className="btn-danger"
                          disabled={busy}
                          onClick={() => void resolveAction(step.pending_action!.id, true)}
                        >
                          Confirmar y continuar
                        </button>
                        <button
                          type="button"
                          className="btn-secondary"
                          disabled={busy}
                          onClick={() => void resolveAction(step.pending_action!.id, false)}
                        >
                          Rechazar
                        </button>
                      </div>
                    </div>
                  )}
                  {step.excel_available && !step.hidden && (
                    <button type="button" className="btn-secondary btn-sm" onClick={() => void downloadExcel(step.index)}>
                      Descargar Excel
                    </button>
                  )}
                </li>
              ))}
            </ol>

            <div className="toolbar">
              {plan.status === "proposed" && (
                <button type="button" disabled={busy} onClick={() => void act("run")}>
                  Ejecutar plan
                </button>
              )}
              {canCancel(plan.status) && (
                <button type="button" className="btn-secondary" disabled={busy} onClick={() => void act("cancel")}>
                  Cancelar plan
                </button>
              )}
            </div>
          </section>
        )}

        {recent.length > 0 && (
          <div>
            <h3>Planes recientes</h3>
            <ul className="assistant-plan-recent">
              {recent.slice(0, 8).map((p) => (
                <li key={p.id}>
                  <button type="button" className="btn-ghost btn-sm" onClick={() => void refresh(p.id)}>
                    {p.order_preview || "Plan sin nombre"}
                  </button>
                  <span className="quiet">
                    {planStatusLabel(p.status)}, {p.progress.done} de {count(p.progress.total, "paso", "pasos")}, del{" "}
                    {formatDateTimeCL(p.created_at)}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </details>
  );
}
