"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { count } from "../../lib/fieldLabels";
import { formatDateCL, translateStatus } from "../../lib/format";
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
        description="Lo que se ha hecho en esta oficina. No se puede editar ni borrar, y aquí no aparece lo que dicen los documentos ni las contraseñas."
        actions={
          <button type="button" className="btn-secondary" onClick={() => void load()}>
            Actualizar
          </button>
        }
      />

      {error && <AlertBanner tone="warn">{error}</AlertBanner>}

      <div className="tabs" role="group" aria-label="Qué ver del registro">
        <button
          type="button"
          className={tab === "audit" ? "active" : ""}
          aria-pressed={tab === "audit"}
          onClick={() => setTab("audit")}
        >
          Lo que se hizo ({logs.length})
        </button>
        <button
          type="button"
          className={tab === "jobs" ? "active" : ""}
          aria-pressed={tab === "jobs"}
          onClick={() => setTab("jobs")}
        >
          Lectura de documentos ({jobs.length})
        </button>
      </div>

      {!loaded && <p className="quiet audit-note">Abriendo el registro</p>}

      {loaded && tab === "audit" && logs.length === 0 && !error && (
        <EmptyState
          title="El registro está en blanco"
          description="Cada vez que alguien entre, suba, descargue, corrija o elimine algo, va a quedar anotado aquí."
        />
      )}
      {tab === "audit" && logs.length > 0 && (
        <>
          <div className="section-head audit-note">
            <span className="quiet">
              {logs.length >= 100 ? "Las 100 anotaciones más nuevas" : count(logs.length, "anotación", "anotaciones")}
            </span>
            <label className="inline-check">
              <input type="checkbox" checked={showCodes} onChange={(e) => setShowCodes(e.target.checked)} />
              Mostrar los códigos
            </label>
          </div>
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
                        {actionText(row.action)}
                        {showCodes && (
                          <span className="audit-code">
                            {row.action}, {row.target_type} {row.target_id}
                          </span>
                        )}
                      </span>
                      {documentId && <Link href={`/documents/${documentId}`}>Ver el documento</Link>}
                    </li>
                  );
                })}
              </ul>
            </section>
          ))}
        </>
      )}

      {loaded && tab === "jobs" && jobs.length === 0 && !error && (
        <EmptyState
          title="Todavía no se lee ningún documento"
          description="Cuando subas uno en Documentos, aquí vas a ver si se leyó bien o qué lo detuvo."
        />
      )}
      {tab === "jobs" && jobs.length > 0 && (
        <>
          <p className="quiet audit-note">
            {jobs.length >= 50 ? "Las 50 lecturas más nuevas" : count(jobs.length, "lectura", "lecturas")}
          </p>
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
                      {j.attempt > 1 && <span className="quiet">Intento {j.attempt}</span>}
                      {j.failure_code && <span className="audit-failure">No se pudo leer ({j.failure_code}).</span>}
                    </span>
                    <span>
                      {j.status.toUpperCase() === "FAILED" ? (
                        <Badge tone="danger">{translateStatus(j.status)}</Badge>
                      ) : (
                        translateStatus(j.status)
                      )}
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </>
      )}
    </AppShell>
  );
}
