"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import PaperIcon from "../../components/PaperIcon";
import { AlertBanner, Badge, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { count } from "../../lib/fieldLabels";
import {
  formatBytesCL,
  formatCLP,
  formatDateCL,
  formatDateTimeCL,
  formatNumberCL,
  formatUSD,
  translateCategory,
  translateStatus,
  USD_TO_CLP_REF,
} from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";
import DoubtfulFields from "../review/DoubtfulFields";
import "../review/review.css";
import "./dashboard.css";

type Meter = { used: number; limit: number | null; percent: number | null; status: string };

type UsageSummary = {
  plan?: string;
  limits?: { name?: string };
  consumption?: Record<string, Meter>;
  alerts?: Array<{ resource: string; status: string; used: number; limit: number | null; percent: number }>;
};

type DocRow = {
  id: string;
  filename: string;
  status: string | null;
  failure_code?: string | null;
  category: string | null;
  pages: number;
  size_bytes: number;
  created_at: string;
};

type ReviewRow = {
  document_id: string;
  filename: string;
  issue_count: number;
  flagged_fields: string[];
  created_at: string;
};

type QueryRow = {
  id: string;
  question: string;
  abstained?: boolean;
  created_at: string;
};

type DashboardSummary = {
  documents: {
    total: number;
    completed: number;
    processing: number;
    failed: number;
    pending_review: number;
    total_pages: number;
    storage_bytes: number;
  };
  queries_30d: number;
  ai_cost_mtd_usd: number;
  series_14d: Array<{ date: string; documents: number; queries: number }>;
};

const READING = ["UPLOADED", "QUEUED", "PROCESSING", "OCR_PROCESSING", "EXTRACTING", "VALIDATING"];
const TODO_SHOWN = 5;
const RECENT_SHOWN = 6;

const isStatus = (doc: DocRow, ...wanted: string[]) => wanted.includes((doc.status || "").toUpperCase());

const RESOURCES: Record<string, string> = {
  pages_per_month: "Páginas leídas este mes",
  documents: "Documentos guardados",
  storage_bytes: "Espacio usado",
  queries_per_month: "Preguntas de este mes",
  ai_tokens_per_month: "Uso de IA este mes",
  users: "Personas e invitaciones",
  subscription_status: "Pago del plan",
};
// The rest of the counters stay in Plan y facturación; one that is running out shows up here too.
const DAILY_RESOURCES = ["pages_per_month", "documents", "storage_bytes", "queries_per_month", "users"];

function amount(resource: string, value: number): string {
  return resource === "storage_bytes" ? formatBytesCL(value) : formatNumberCL(value);
}

/** One bar per day with its number on top: what the chart says can be read without the chart. */
function DayBars({
  title,
  days,
  valueOf,
  byHand = false,
}: {
  title: string;
  days: DashboardSummary["series_14d"];
  valueOf: (day: DashboardSummary["series_14d"][number]) => number;
  /** Something people did, not something that arrived: drawn in pen. */
  byHand?: boolean;
}) {
  const top = Math.max(1, ...days.map(valueOf));
  return (
    <div className="dashboard-days">
      <h3>{title}</h3>
      <ol className={byHand ? "by-hand" : undefined}>
        {days.map((day) => (
          <li key={day.date}>
            <span className="sr-only">
              {formatDateCL(day.date)}: {valueOf(day)}
            </span>
            <span aria-hidden="true" className="tabular">
              {valueOf(day)}
            </span>
            <span aria-hidden="true" className="dashboard-bar" style={{ height: Math.round((valueOf(day) / top) * 52) }} />
            <span aria-hidden="true" className="dashboard-day">
              {Number(day.date.slice(8))}
            </span>
          </li>
        ))}
      </ol>
    </div>
  );
}

export default function DashboardPage() {
  const { orgs, orgId, role, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [docs, setDocs] = useState<DocRow[]>([]);
  // null: the queue could not be read, which is not the same as an empty one.
  const [reviewQueue, setReviewQueue] = useState<ReviewRow[] | null>(null);
  const [queries, setQueries] = useState<QueryRow[]>([]);
  const [projectsCount, setProjectsCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void api("/api/v1/auth/me").then(async (res) => {
      if (res.ok) {
        const me = (await res.json()) as { email?: string };
        if (me.email) setUserEmail(me.email);
      }
    });
  }, []);

  useEffect(() => {
    let active = true;
    async function load() {
      if (!orgId) {
        if (active) setLoading(false);
        return;
      }
      if (active) {
        setLoading(true);
        setError(null);
      }
      try {
        const [docsRes, revRes, projRes, histRes, usageRes, sumRes] = await Promise.all([
          api(`/api/v1/documents?organization_id=${orgId}`),
          api(`/api/v1/review/queue?organization_id=${orgId}`),
          api(`/api/v1/projects?organization_id=${orgId}`),
          api(`/api/v1/ask/history?organization_id=${orgId}`),
          api(`/api/v1/usage?organization_id=${orgId}`),
          api(`/api/v1/dashboard/summary?organization_id=${orgId}`),
        ]);
        if (!active) return;
        if (!docsRes.ok) {
          setError("No se pudo cargar lo que hay en tu organización. Recarga la página en un momento.");
          return;
        }
        setDocs((await docsRes.json()) as DocRow[]);
        setReviewQueue(revRes.ok ? ((await revRes.json()) as ReviewRow[]) : null);
        if (projRes.ok) setProjectsCount(((await projRes.json()) as unknown[]).length);
        if (histRes.ok) setQueries((await histRes.json()) as QueryRow[]);
        if (usageRes.ok) setUsage((await usageRes.json()) as UsageSummary);
        else setUsage(null);
        if (sumRes.ok) setSummary((await sumRes.json()) as DashboardSummary);
        else setSummary(null);
      } finally {
        if (active) setLoading(false);
      }
    }
    void Promise.resolve().then(load);
    return () => {
      active = false;
    };
  }, [orgId]);

  if (ready && !authenticated) {
    return (
      <div className="auth-shell">
        <div className="auth-card">
          <h1>Sesión requerida</h1>
          <p>Entra a tu cuenta para ver qué llegó y qué falta revisar.</p>
          <Link href="/login" className="btn">
            Ir a iniciar sesión
          </Link>
        </div>
      </div>
    );
  }

  const isAdmin = ["owner", "admin"].includes((role || "").toLowerCase());
  const todo = reviewQueue ?? [];
  const failed = docs.filter((d) => isStatus(d, "FAILED"));
  const failedTotal = Math.max(failed.length, summary?.documents.failed ?? 0);
  const reading = summary?.documents.processing ?? docs.filter((d) => isStatus(d, ...READING)).length;
  const totals = {
    documents: summary?.documents.total ?? docs.length,
    pages: summary?.documents.total_pages ?? docs.reduce((acc, d) => acc + (d.pages || 0), 0),
    bytes:
      summary?.documents.storage_bytes ??
      usage?.consumption?.storage_bytes?.used ??
      docs.reduce((acc, d) => acc + (d.size_bytes || 0), 0),
  };
  const firstDay = !loading && !error && docs.length === 0;
  // What stops the work goes on top; what is only getting close stays next to its number.
  const stops = (usage?.alerts ?? []).filter((a) => a.status === "exceeded" || a.resource === "subscription_status");
  const meters = Object.entries(usage?.consumption ?? {}).filter(
    ([key, meter]) => DAILY_RESOURCES.includes(key) || meter.status === "warning" || meter.status === "exceeded",
  );

  return (
    <AppShell current="dashboard" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        title="Inicio"
        actions={
          <>
            <Link href="/assistant" className="btn btn-secondary">
              Preguntar
            </Link>
            <Link href="/documents" className="btn">
              Subir documentos
            </Link>
          </>
        }
      />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}

      {stops.length > 0 && (
        <AlertBanner tone="danger">
          {stops.some((a) => a.resource !== "subscription_status") &&
            `Llegaste al tope del plan en: ${stops
              .filter((a) => a.resource !== "subscription_status")
              .map((a) => (RESOURCES[a.resource] ?? a.resource).toLowerCase())
              .join(", ")}. `}
          {stops.some((a) => a.resource === "subscription_status") && "Hay un problema con el pago del plan. "}
          <Link href="/billing">Ver el plan</Link>
        </AlertBanner>
      )}

      {loading ? (
        <p>Viendo qué llegó y qué falta revisar</p>
      ) : firstDay ? (
        <section className="dashboard-first" aria-labelledby="first-day">
          <h2 id="first-day">Empieza con una factura</h2>
          <p>Con una sola ya ves cómo funciona. Son tres pasos y puedes parar en cualquiera.</p>
          <ol>
            <li>
              <h3>Crea un proyecto</h3>
              <p>
                {projectsCount > 0
                  ? `Ya tienes ${count(projectsCount, "proyecto", "proyectos")}. Puedes usar ese mismo o crear otro.`
                  : "Es la carpeta donde vas a guardar: un cliente, una causa o un mes."}
              </p>
              <Link href="/projects" className={projectsCount > 0 ? "btn btn-secondary btn-sm" : "btn btn-sm"}>
                {projectsCount > 0 ? "Ver proyectos" : "Crear proyecto"}
              </Link>
            </li>
            <li>
              <h3>Sube el documento</h3>
              <p>PDF, Word, Excel, PowerPoint, una foto o el XML del SII. DocuMind saca los datos.</p>
              <Link href="/documents" className={projectsCount > 0 ? "btn btn-sm" : "btn btn-secondary btn-sm"}>
                Subir documentos
              </Link>
            </li>
            <li>
              <h3>Pregúntale algo</h3>
              <p>La respuesta viene con el documento y la página de donde salió.</p>
              <Link href="/assistant" className="btn btn-secondary btn-sm">
                Preguntar
              </Link>
            </li>
          </ol>
          <p>
            ¿Prefieres que te guiemos? Sigue los <Link href="/onboarding">primeros pasos</Link>: ahí creas el proyecto,
            eliges qué datos sacar y subes el primer archivo.
          </p>
        </section>
      ) : (
        <div className="dashboard-desk">
          <div className="dashboard-work">
            <section className="dashboard-todo" aria-labelledby="todo">
              <div className="section-head">
                <h2 id="todo">
                  {reviewQueue === null
                    ? "No se pudo cargar lo que falta por revisar"
                    : todo.length === 0
                      ? "No tienes nada por revisar"
                      : `${todo.length >= 100 ? "Al menos " : ""}${count(todo.length, "documento espera", "documentos esperan")} que lo${todo.length === 1 ? "" : "s"} revises`}
                </h2>
                {todo.length > 0 && (
                  <Link href="/review" className="btn btn-secondary btn-sm">
                    {todo.length > TODO_SHOWN ? "Ver todos" : "Revisar"}
                  </Link>
                )}
              </div>
              {reviewQueue === null ? (
                <p>
                  Míralo directamente en <Link href="/review">Por revisar</Link> o recarga la página en un momento.
                </p>
              ) : todo.length === 0 ? (
                <p>Si un dato no se lee bien, el documento aparece aquí para que tú decidas.</p>
              ) : (
                <ul className="dashboard-rows">
                  {todo.slice(0, TODO_SHOWN).map((item) => (
                    <li key={item.document_id}>
                      <Link href={`/documents/${item.document_id}`} className="dashboard-name">
                        {item.filename}
                      </Link>
                      <DoubtfulFields fields={item.flagged_fields} issues={item.issue_count} />
                    </li>
                  ))}
                </ul>
              )}
            </section>

            {failedTotal > 0 && (
              <section className="dashboard-failed" aria-labelledby="failed">
                <h2 id="failed">{count(failedTotal, "documento no se pudo leer", "documentos no se pudieron leer")}</h2>
                {failed.length > 0 && (
                  <ul className="dashboard-rows">
                    {failed.slice(0, TODO_SHOWN).map((d) => (
                      <li key={d.id}>
                        <Link href={`/documents/${d.id}`} className="dashboard-name">
                          {d.filename}
                        </Link>
                        <span className="quiet">
                          Subido el {formatDateTimeCL(d.created_at)}
                          {d.failure_code ? ` (${d.failure_code})` : ""}
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
                <p>
                  En <Link href="/documents">Documentos</Link> puedes pedir que se lea de nuevo o subir otra copia.
                </p>
              </section>
            )}

            <section aria-labelledby="recent">
              <div className="section-head">
                <h2 id="recent">Lo último que llegó</h2>
                <Link href="/documents" className="back-link">
                  Ver todos
                </Link>
              </div>
              {reading > 0 && (
                <p>
                  {reading === 1
                    ? "Hay un documento leyéndose. Cuando termine, vas a ver sus datos."
                    : `Hay ${count(reading, "documento", "documentos")} leyéndose. Cuando terminen, vas a ver sus datos.`}
                </p>
              )}
              <ul className="dashboard-rows dashboard-recent">
                {docs.slice(0, RECENT_SHOWN).map((d) => (
                  <li key={d.id}>
                    <PaperIcon category={d.category} />
                    <span className="dashboard-doc">
                      <Link href={`/documents/${d.id}`} className="dashboard-name">
                        {d.filename}
                      </Link>
                      <span className="quiet">
                        {translateCategory(d.category)}
                        {d.pages > 0 && `, ${count(d.pages, "página", "páginas")}`}
                      </span>
                    </span>
                    <span className="dashboard-date">{formatDateTimeCL(d.created_at)}</span>
                    <span className="dashboard-status">
                      {isStatus(d, "FAILED", "CANCELLED") ? (
                        <Badge tone="danger">{translateStatus(d.status)}</Badge>
                      ) : (
                        translateStatus(d.status)
                      )}
                    </span>
                  </li>
                ))}
              </ul>
            </section>

            {summary && summary.series_14d.length > 0 && (
              <section className="dashboard-activity" aria-labelledby="activity">
                <div className="section-head">
                  <h2 id="activity">Las últimas dos semanas</h2>
                  <span className="quiet">
                    Del {formatDateCL(summary.series_14d[0].date)} al{" "}
                    {formatDateCL(summary.series_14d[summary.series_14d.length - 1].date)}
                  </span>
                </div>
                <DayBars title="Documentos que llegaron" days={summary.series_14d} valueOf={(d) => d.documents} />
                <DayBars title="Preguntas" days={summary.series_14d} valueOf={(d) => d.queries} byHand />
              </section>
            )}
          </div>

          <aside className="dashboard-margin" aria-label="Preguntas y plan">
            <section aria-labelledby="questions">
              <h2 id="questions">Últimas preguntas</h2>
              {queries.length === 0 ? (
                <p>
                  Todavía nadie pregunta nada. Prueba con un monto, un plazo o una cláusula en{" "}
                  <Link href="/assistant">Preguntar</Link>.
                </p>
              ) : (
                <>
                  <ul className="dashboard-questions">
                    {queries.slice(0, 5).map((q) => (
                      <li key={q.id}>
                        <span>{q.question}</span>
                        <span className="quiet">
                          {formatDateTimeCL(q.created_at)}
                          {q.abstained && ", no estaba en los documentos"}
                        </span>
                      </li>
                    ))}
                  </ul>
                  <Link href="/assistant" className="back-link">
                    Hacer otra pregunta
                  </Link>
                </>
              )}
            </section>

            <section aria-labelledby="plan">
              <h2 id="plan">{usage?.limits?.name ? `Plan ${usage.limits.name}` : "Tu plan"}</h2>
              {meters.length === 0 ? (
                <p>
                  Guardas {count(totals.documents, "documento", "documentos")}, con{" "}
                  {count(totals.pages, "página", "páginas")} y {formatBytesCL(totals.bytes)}. Cuánto queda del plan lo
                  ven los administradores en <Link href="/billing">Plan y facturación</Link>.
                </p>
              ) : (
                <>
                  <dl className="dashboard-plan">
                    {meters.map(([key, meter]) => {
                      const value =
                        meter.limit === null
                          ? `${amount(key, meter.used)}, sin límite`
                          : `${amount(key, meter.used)} de ${amount(key, meter.limit)}`;
                      return (
                        <div key={key}>
                          <dt>{RESOURCES[key] ?? key}</dt>
                          <dd className={meter.status === "exceeded" ? "tabular over" : "tabular"}>
                            {meter.status === "warning" ? <mark>{value}</mark> : value}
                          </dd>
                        </div>
                      );
                    })}
                  </dl>
                  {meters.some(([, meter]) => meter.status === "warning") && (
                    <p>Lo marcado está cerca del tope del plan.</p>
                  )}
                  <p className="quiet">
                    En total, {count(totals.pages, "página guardada", "páginas guardadas")} y{" "}
                    {count(summary?.queries_30d ?? queries.length, "pregunta", "preguntas")} en 30 días.
                  </p>
                </>
              )}
              {summary && (
                <p className="quiet">
                  La IA lleva gastado {formatUSD(summary.ai_cost_mtd_usd)} este mes, unos{" "}
                  {formatCLP(summary.ai_cost_mtd_usd * USD_TO_CLP_REF)} con el dólar a {formatCLP(USD_TO_CLP_REF)}.
                </p>
              )}
              {isAdmin && (
                <Link href="/billing" className="back-link">
                  Administrar el plan
                </Link>
              )}
            </section>
          </aside>
        </div>
      )}
    </AppShell>
  );
}
