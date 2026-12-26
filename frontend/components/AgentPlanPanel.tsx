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
  statusTone,
  stepStatusLabel,
} from "../lib/agentPlans";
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

async function errorOf(res: Response): Promise<string> {
  const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
  return planErrorMessage(res.status, body.detail);
}

/**
 * Agent plans (M8): the person writes an order, sees the proposed steps, runs them, follows the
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
      setNotice(approved ? "Acción confirmada: el plan continúa." : "Acción rechazada: el plan se detuvo.");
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
    <section className="panel stack" aria-labelledby="agent-plan-title" style={{ marginTop: 16 }}>
      <div className="toolbar" style={{ justifyContent: "space-between" }}>
        <h2 id="agent-plan-title" style={{ fontSize: 16, margin: 0 }}>
          Plan del agente
        </h2>
        {plan && <Badge tone={statusTone(plan.status)}>{planStatusLabel(plan.status)}</Badge>}
      </div>
      <p style={{ fontSize: 12.5, color: "var(--ink-tertiary)", margin: 0 }}>
        Para órdenes de varios pasos: el agente propone un plan con herramientas de DocuMind, lo revisas y lo
        ejecutas. Usa el mismo alcance de proyecto y documentos elegido a la izquierda.
      </p>

      {error && (
        <AlertBanner tone="danger" role="alert">
          {error}
        </AlertBanner>
      )}
      {notice && <AlertBanner tone="ok">{notice}</AlertBanner>}

      <form onSubmit={propose} className="stack" style={{ gap: 6 }}>
        <label htmlFor="agent-plan-order" style={{ fontSize: 12.5 }}>
          Orden para el agente
        </label>
        <textarea
          id="agent-plan-order"
          rows={2}
          maxLength={2000}
          value={order}
          onChange={(e) => setOrder(e.target.value)}
          placeholder="Ej.: Resume los contratos del proyecto, suma los montos y genera un Excel con los campos."
        />
        <div className="toolbar">
          <button type="submit" className="btn-sm" disabled={busy || order.trim().length < 2}>
            Proponer plan
          </button>
        </div>
      </form>

      {plan && (
        <div className="stack" style={{ gap: 8 }}>
          {plan.order && (
            <div style={{ fontSize: 13 }}>
              <strong>Orden:</strong> {plan.order}
            </div>
          )}
          {plan.warnings.length > 0 && (
            <AlertBanner tone="warn">
              {plan.warnings.includes("DELETE_NEEDS_ONE_DOCUMENT")
                ? "Para eliminar, elige exactamente un documento en el alcance; ese paso no se incluyó."
                : "El plan se armó con reglas porque la propuesta del modelo no era válida."}
            </AlertBanner>
          )}
          <div
            role="progressbar"
            aria-label="Progreso del plan"
            aria-valuemin={0}
            aria-valuemax={plan.progress.total}
            aria-valuenow={plan.progress.done}
            style={{ background: "var(--surface-2, #eee)", borderRadius: 4, height: 8 }}
          >
            <div
              style={{
                width: `${progressPercent(plan.progress)}%`,
                background: "var(--accent)",
                height: 8,
                borderRadius: 4,
              }}
            />
          </div>
          <div style={{ fontSize: 12 }}>
            {plan.progress.done} de {plan.progress.total} pasos listos
            {plan.mode === "async" ? " · en segundo plano" : ""}
            {shouldPoll(plan.status) ? " · actualizando…" : ""}
          </div>
          {plan.error && <AlertBanner tone="danger">{planCodeMessage(plan.error)}</AlertBanner>}

          <ol className="stack" style={{ gap: 8, paddingLeft: 18, margin: 0 }}>
            {plan.steps.map((step) => (
              <li key={step.index} className="card stack" style={{ gap: 6 }}>
                <div className="toolbar" style={{ justifyContent: "space-between" }}>
                  <strong style={{ fontSize: 13 }}>
                    {step.label}
                    {step.sensitive ? " ⚠" : ""}
                  </strong>
                  <Badge tone={statusTone(step.status)}>{stepStatusLabel(step.status)}</Badge>
                </div>
                {step.summary && <div style={{ fontSize: 13 }}>{step.summary}</div>}
                {step.error && <div style={{ fontSize: 12 }}>{planCodeMessage(step.error)}</div>}
                {step.table && step.table.rows.length > 0 && (
                  <div className="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          {step.table.columns.map((col) => (
                            <th key={col}>{col}</th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {step.table.rows.map((row, ridx) => (
                          <tr key={ridx}>
                            {row.map((cell, cidx) => (
                              <td key={cidx}>{cell}</td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                    {step.table.total_rows !== undefined && step.table.total_rows > step.table.rows.length && (
                      <div style={{ fontSize: 12 }}>
                        Mostrando {step.table.rows.length} de {step.table.total_rows} filas.
                      </div>
                    )}
                  </div>
                )}
                {step.pending_action && step.pending_action.status === "pending" && (
                  <div className="stack" style={{ gap: 6 }}>
                    <div style={{ fontSize: 13 }}>{step.pending_action.summary}</div>
                    <div className="toolbar">
                      <button
                        type="button"
                        className="btn-danger btn-sm"
                        disabled={busy}
                        onClick={() => void resolveAction(step.pending_action!.id, true)}
                      >
                        Confirmar y continuar
                      </button>
                      <button
                        type="button"
                        className="btn-secondary btn-sm"
                        disabled={busy}
                        onClick={() => void resolveAction(step.pending_action!.id, false)}
                      >
                        Rechazar
                      </button>
                    </div>
                  </div>
                )}
                {step.excel_available && !step.hidden && (
                  <div className="toolbar">
                    <button type="button" className="btn-secondary btn-sm" onClick={() => void downloadExcel(step.index)}>
                      Descargar Excel
                    </button>
                  </div>
                )}
              </li>
            ))}
          </ol>

          <div className="toolbar">
            {plan.status === "proposed" && (
              <button type="button" className="btn-sm" disabled={busy} onClick={() => void act("run")}>
                Ejecutar plan
              </button>
            )}
            {canCancel(plan.status) && (
              <button type="button" className="btn-secondary btn-sm" disabled={busy} onClick={() => void act("cancel")}>
                Cancelar plan
              </button>
            )}
          </div>
        </div>
      )}

      {recent.length > 0 && (
        <div>
          <div className="nav-group-label" style={{ paddingLeft: 0 }}>
            Planes recientes
          </div>
          <ul className="clean-list">
            {recent.slice(0, 8).map((p) => (
              <li key={p.id}>
                <button
                  type="button"
                  className="btn-ghost btn-sm"
                  style={{ padding: 0, minHeight: "auto", textAlign: "left" }}
                  onClick={() => void refresh(p.id)}
                >
                  {planStatusLabel(p.status)} · {p.progress.done}/{p.progress.total} ·{" "}
                  {p.order_preview || "Plan"} · {formatDateTimeCL(p.created_at)}
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
