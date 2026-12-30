"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import RowMenu from "../../components/RowMenu";
import { AlertBanner, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { formatDateCL, translateFailure, translateStatus } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";
import { actionText, documentOf } from "./actions";
import "./audit.css";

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

const TIME = new Intl.DateTimeFormat("es-CL", { hour: "2-digit", minute: "2-digit" });

/** Entries in the order they came, split by calendar day, as in a paper log book. */
function byDay<T extends { created_at: string }>(rows: T[]): Array<{ day: string; rows: T[] }> {
  const days: Array<{ day: string; rows: T[] }> = [];
  for (const row of rows) {
    const day = formatDateCL(row.created_at);
    const last = days[days.length - 1];
    if (last?.day === day) last.rows.push(row);
    else days.push({ day, rows: [row] });
  }
  return days;
}

const failed = (job: JobItem) => job.status.toUpperCase() === "FAILED";

export default function AuditPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [logs, setLogs] = useState<AuditItem[]>([]);
  const [jobs, setJobs] = useState<JobItem[]>([]);
  const [tab, setTab] = useState<"audit" | "jobs">("audit");
  const [showCodes, setShowCodes] = useState(false);
  const [loaded, setLoaded] = useState(false);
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
    setLoaded(true);
    if (!aRes.ok && aRes.status === 403) {
      setError("Solo un administrador o un propietario puede ver el registro.");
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
        title="Registro"
        description="No se puede editar ni borrar. No muestra contraseñas ni lo que dicen los documentos."
      />

      {error && <AlertBanner tone="warn">{error}</AlertBanner>}

      <div className="audit-bar">
        <div className="tabs" role="group" aria-label="Qué ver del registro">
          <button
            type="button"
            className={tab === "audit" ? "active" : ""}
            aria-pressed={tab === "audit"}
            onClick={() => setTab("audit")}
          >
            Lo que se hizo
          </button>
          <button
            type="button"
            className={tab === "jobs" ? "active" : ""}
            aria-pressed={tab === "jobs"}
            onClick={() => setTab("jobs")}
          >
            Lectura de documentos
          </button>
        </div>
        <RowMenu label="Opciones del registro">
          <button type="button" className="btn-ghost" onClick={() => void load()}>
            Actualizar
          </button>
          <button type="button" className="btn-ghost" onClick={() => setShowCodes((shown) => !shown)}>
            {showCodes ? "Ocultar los códigos" : "Mostrar los códigos"}
          </button>
        </RowMenu>
      </div>

      {!loaded && <p className="quiet audit-note">Abriendo el registro</p>}

      {loaded && tab === "audit" && logs.length === 0 && !error && (
        <EmptyState
          title="El registro está en blanco"
          description="Aquí queda anotado cuando alguien entra, sube, descarga, corrige o elimina algo."
        />
      )}
      {tab === "audit" && logs.length > 0 && (
        <>
          {byDay(logs).map(({ day, rows }) => (
            <section key={day} className="audit-day" aria-label={day}>
              <h2 className="tabular">{day}</h2>
              <ul className="clean-list">
                {rows.map((row, idx) => {
                  const documentId = documentOf(row);
                  return (
                    <li key={`${row.target_id}-${row.created_at}-${idx}`}>
                      <time dateTime={row.created_at} className="tabular">
                        {TIME.format(new Date(row.created_at))}
                      </time>
                      <span className="audit-what">
                        {documentId ? (
                          <Link href={`/documents/${documentId}`}>{actionText(row.action)}</Link>
                        ) : (
                          actionText(row.action)
                        )}
                        {showCodes && (
                          <span className="audit-code">
                            {row.action}, {row.target_type} {row.target_id}
                          </span>
                        )}
                      </span>
                    </li>
                  );
                })}
              </ul>
            </section>
          ))}
          {logs.length >= 100 && <p className="quiet">Se muestran las 100 anotaciones más nuevas.</p>}
        </>
      )}

      {loaded && tab === "jobs" && jobs.length === 0 && !error && (
        <EmptyState
          title="Todavía no se lee ningún documento"
          description="Aquí vas a ver si se leyó bien o qué lo detuvo."
        />
      )}
      {tab === "jobs" && jobs.length > 0 && (
        <>
          {byDay(jobs).map(({ day, rows }) => (
            <section key={day} className="audit-day" aria-label={day}>
              <h2 className="tabular">{day}</h2>
              <ul className="clean-list">
                {rows.map((j) => (
                  <li key={j.job_id}>
                    <time dateTime={j.created_at} className="tabular">
                      {TIME.format(new Date(j.created_at))}
                    </time>
                    <span className="audit-what">
                      <Link href={`/documents/${j.document_id}`}>{j.filename}</Link>
                      {(j.failure_code || failed(j)) && (
                        <span className="audit-failure">
                          {j.failure_code ? translateFailure(j.failure_code) : translateStatus(j.status)}
                        </span>
                      )}
                      {showCodes && j.failure_code && <span className="audit-code">{j.failure_code}</span>}
                    </span>
                    {/* A finished reading says nothing: only what is under way or was tried again. */}
                    <span className="quiet">
                      {[
                        !failed(j) && j.status.toUpperCase() !== "COMPLETED" ? translateStatus(j.status) : "",
                        j.attempt > 1 ? `Intento ${j.attempt}` : "",
                      ]
                        .filter(Boolean)
                        .join(", ")}
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          ))}
          {jobs.length >= 50 && <p className="quiet">Se muestran las 50 lecturas más nuevas.</p>}
        </>
      )}
    </AppShell>
  );
}
