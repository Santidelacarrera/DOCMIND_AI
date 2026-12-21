"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { formatDateTimeCL, translateStatus } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";

type AuditItem = { action: string; target_type: string; target_id: string; created_at: string };
type JobItem = {
  job_id: string;
  document_id: string;
  filename: string;
  status: string;
  attempt: number;
  failure_code: string | null;
  created_at: string;
};

export default function AuditPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [logs, setLogs] = useState<AuditItem[]>([]);
  const [jobs, setJobs] = useState<JobItem[]>([]);
  const [tab, setTab] = useState<"audit" | "jobs">("audit");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void api("/api/v1/auth/me").then(async (res) => {
      if (res.ok) {
        const me = (await res.json()) as { email?: string };
        if (me.email) setUserEmail(me.email);
      }
    });
  }, []);

  const load = useCallback(async () => {
    if (!orgId) return;
    setError(null);
    const [aRes, jRes] = await Promise.all([
      api(`/api/v1/audit-logs?organization_id=${orgId}`),
      api(`/api/v1/jobs?organization_id=${orgId}`),
    ]);
    if (!aRes.ok && aRes.status === 403) {
      setError("La vista de auditoría completa está restringida a administradores o propietarios.");
    } else if (aRes.ok) {
      setLogs((await aRes.json()) as AuditItem[]);
    }
    if (jRes.ok) setJobs((await jRes.json()) as JobItem[]);
  }, [orgId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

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

  return (
    <AppShell current="audit" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Trazabilidad operativa"
        title="Auditoría y cola de procesamiento"
        description="Registro inmutable de eventos de seguridad, accesos y ejecuciones asíncronas sin exponer contenido confidencial ni credenciales."
        actions={
          <button type="button" className="btn-secondary" onClick={() => void load()}>
            Actualizar registros
          </button>
        }
      />

      {error && <AlertBanner tone="warn">{error}</AlertBanner>}

      <section className="panel stack">
        <div className="tabs" style={{ padding: "0 0 10px" }}>
          <button
            type="button"
            className={tab === "audit" ? "active" : ""}
            onClick={() => setTab("audit")}
          >
            Registro de auditoría ({logs.length})
          </button>
          <button
            type="button"
            className={tab === "jobs" ? "active" : ""}
            onClick={() => setTab("jobs")}
          >
            Trabajos en segundo plano ({jobs.length})
          </button>
        </div>

        {tab === "audit" ? (
          logs.length === 0 ? (
            <EmptyState
              title="Sin eventos de auditoría"
              description="Los inicios de sesión, descargas, eliminaciones y consultas aparecerán aquí."
            />
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Evento</th>
                    <th>Recurso</th>
                    <th>Identificador</th>
                    <th>Fecha y hora</th>
                  </tr>
                </thead>
                <tbody>
                  {logs.map((row, idx) => (
                    <tr key={`${row.target_id}-${row.created_at}-${idx}`}>
                      <td>
                        <code>{row.action}</code>
                      </td>
                      <td>{row.target_type}</td>
                      <td>
                        <code>{row.target_id}</code>
                      </td>
                      <td>{formatDateTimeCL(row.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        ) : jobs.length === 0 ? (
          <EmptyState
            title="Sin trabajos registrados"
            description="Sube documentos para monitorear el historial de ingesta."
          />
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Documento</th>
                  <th>Estado</th>
                  <th>Intento</th>
                  <th>Detalle error</th>
                  <th>Creado</th>
                </tr>
              </thead>
              <tbody>
                {jobs.map((j) => (
                  <tr key={j.job_id}>
                    <td>
                      <Link href={`/documents/${j.document_id}`} style={{ color: "var(--accent)" }}>
                        {j.filename}
                      </Link>
                    </td>
                    <td>
                      <Badge
                        tone={
                          j.status.toUpperCase() === "COMPLETED"
                            ? "ok"
                            : j.status.toUpperCase() === "FAILED"
                              ? "danger"
                              : "warn"
                        }
                      >
                        {translateStatus(j.status)}
                      </Badge>
                    </td>
                    <td className="tabular">{j.attempt}</td>
                    <td>{j.failure_code ?? "—"}</td>
                    <td>{formatDateTimeCL(j.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </AppShell>
  );
}
