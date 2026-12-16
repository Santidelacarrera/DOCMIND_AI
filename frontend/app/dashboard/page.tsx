"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import {
  formatBytesCL,
  formatCLP,
  formatDateTimeCL,
  formatNumberCL,
  formatUSD,
  translateCategory,
  translateStatus,
  USD_TO_CLP_REF,
} from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";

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

function statusTone(status: string | null): "ok" | "warn" | "danger" | "neutral" {
  const s = (status || "").toUpperCase();
  if (s === "COMPLETED") return "ok";
  if (s === "FAILED" || s === "CANCELLED") return "danger";
  if (s === "PROCESSING" || s === "OCR_PROCESSING" || s === "EXTRACTING" || s === "VALIDATING" || s === "QUEUED") {
    return "warn";
  }
  return "neutral";
}

function resourceLabel(resource: string): string {
  const map: Record<string, string> = {
    pages_per_month: "Páginas procesadas este mes",
    documents: "Documentos activos",
    storage_bytes: "Almacenamiento utilizado",
    queries_per_month: "Consultas del mes",
    ai_tokens_per_month: "Tokens de IA del mes",
    users: "Usuarios y invitaciones",
  };
  return map[resource] ?? resource;
}

export default function DashboardPage() {
  const { orgs, orgId, role, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [docs, setDocs] = useState<DocRow[]>([]);
  const [reviewQueue, setReviewQueue] = useState<ReviewRow[]>([]);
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
          setError("No se pudieron cargar los datos de la organización.");
          return;
        }
        setDocs((await docsRes.json()) as DocRow[]);
        if (revRes.ok) setReviewQueue((await revRes.json()) as ReviewRow[]);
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
          <p>Inicia sesión para ver la actividad documental de tu organización.</p>
          <Link href="/login" className="btn">
            Ir a iniciar sesión
          </Link>
        </div>
      </div>
    );
  }

  const processed = docs.filter((d) => (d.status || "").toUpperCase() === "COMPLETED").length;
  const pending = docs.filter((d) =>
    ["UPLOADED", "QUEUED", "PROCESSING", "OCR_PROCESSING", "EXTRACTING", "VALIDATING"].includes(
      (d.status || "").toUpperCase(),
    ),
  ).length;
  const failed = docs.filter((d) => (d.status || "").toUpperCase() === "FAILED").length;
  const totalBytes = docs.reduce((acc, d) => acc + (d.size_bytes || 0), 0);
  const totalPages = docs.reduce((acc, d) => acc + (d.pages || 0), 0);

  const meters = usage?.consumption
    ? Object.entries(usage.consumption).filter(([k]) =>
        ["documents", "pages_per_month", "storage_bytes", "queries_per_month", "users"].includes(k),
      )
    : [];

  return (
    <AppShell current="dashboard" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow={usage?.limits?.name ? `Plan ${usage.limits.name}` : "Operación documental"}
        title="Panel de control"
        description="Actividad en tiempo real, estado de procesamiento, revisiones pendientes y consumo de tu organización."
        actions={
          <>
            <Link href="/documents" className="btn btn-secondary">
              Subir documentos
            </Link>
            <Link href="/assistant" className="btn">
              Abrir DocMind Assistant
            </Link>
          </>
        }
      />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}

      {!loading && docs.length === 0 && (
        <div style={{ marginBottom: 16 }}>
          <AlertBanner tone="ok">
            Aún no hay documentos en esta organización. Completa la{" "}
            <Link href="/onboarding" style={{ textDecoration: "underline", fontWeight: 600 }}>
              puesta en marcha guiada
            </Link>{" "}
            para crear tu proyecto, activar un esquema y subir el primer archivo.
          </AlertBanner>
        </div>
      )}

      {usage?.alerts && usage.alerts.length > 0 && (
        <div style={{ marginBottom: 16 }}>
          <AlertBanner tone="warn">
            Alerta de consumo: {usage.alerts.map((a) => resourceLabel(a.resource)).join(", ")}.
            Revisa tu plan en{" "}
            <Link href="/billing" style={{ textDecoration: "underline", fontWeight: 600 }}>
              Facturación
            </Link>
            .
          </AlertBanner>
        </div>
      )}

      <div className="stack">
        <section className="stats-grid" aria-label="Indicadores de organización">
          <div className="stat-card">
            <small>Documentos almacenados</small>
            <strong>{formatNumberCL(docs.length)}</strong>
            <span className="stat-meta">{formatNumberCL(totalPages)} páginas totales</span>
          </div>
          <div className="stat-card">
            <small>Procesados</small>
            <strong>{formatNumberCL(processed)}</strong>
            <span className="stat-meta">{formatNumberCL(pending)} en curso o cola</span>
          </div>
          <div className="stat-card">
            <small>Requieren revisión</small>
            <strong>{formatNumberCL(reviewQueue.length)}</strong>
            <span className="stat-meta">Bandeja de validación humana</span>
          </div>
          <div className="stat-card">
            <small>Con error</small>
            <strong>{formatNumberCL(failed)}</strong>
            <span className="stat-meta">Reintentables desde biblioteca</span>
          </div>
          <div className="stat-card">
            <small>Almacenamiento activo</small>
            <strong>{formatBytesCL(summary?.documents.storage_bytes ?? usage?.consumption?.storage_bytes?.used ?? totalBytes)}</strong>
            <span className="stat-meta">
              {formatNumberCL(summary?.queries_30d ?? queries.length)} consultas últimos 30 días
            </span>
          </div>
          {summary && (
            <div className="stat-card">
              <small>Consumo IA acumulado (mes)</small>
              <strong>{formatUSD(summary.ai_cost_mtd_usd)}</strong>
              <span className="stat-meta">
                Ref. {formatCLP(summary.ai_cost_mtd_usd * USD_TO_CLP_REF)}
              </span>
            </div>
          )}
        </section>

        {summary && summary.series_14d.length > 0 && (
          <section className="panel stack">
            <div className="section-head">
              <h2>Tendencia de actividad real (14 días)</h2>
              <div className="toolbar" style={{ fontSize: 12 }}>
                <Badge tone="accent">Documentos</Badge>
                <Badge tone="ok">Consultas IA</Badge>
              </div>
            </div>
            {(() => {
              const maxVal = Math.max(
                1,
                ...summary.series_14d.map((p) => Math.max(p.documents, p.queries)),
              );
              return (
                <svg
                  viewBox="0 0 560 120"
                  role="img"
                  aria-label="Gráfico de actividad real últimos 14 días"
                  style={{ width: "100%", height: 120, display: "block" }}
                >
                  {summary.series_14d.map((point, idx) => {
                    const x = idx * 40 + 8;
                    const docH = Math.round((point.documents / maxVal) * 76);
                    const qH = Math.round((point.queries / maxVal) * 76);
                    return (
                      <g key={point.date}>
                        <rect x={x} y={90 - docH} width={11} height={docH} rx={2} fill="#1E40AF" />
                        <rect x={x + 13} y={90 - qH} width={11} height={qH} rx={2} fill="#047857" />
                        <text
                          x={x + 12}
                          y={108}
                          textAnchor="middle"
                          fontSize="9"
                          fill="#64748B"
                        >
                          {point.date.slice(8)}
                        </text>
                      </g>
                    );
                  })}
                </svg>
              );
            })()}
          </section>
        )}

        {!loading && docs.length === 0 && (
          <section className="panel stack">
            <div className="section-head">
              <h2>Puesta en marcha de tu organización</h2>
              <Badge tone="accent">Onboarding</Badge>
            </div>
            <p>Completa estos tres pasos para indexar y consultar los primeros expedientes:</p>
            <div className="grid-3">
              <div className="card stack">
                <strong>1. Crear proyecto</strong>
                <p style={{ fontSize: 13 }}>
                  {projectsCount > 0
                    ? `Ya tienes ${projectsCount} proyecto(s) activo(s).`
                    : "Organiza documentos por cliente, contrato o área contable."}
                </p>
                <Link href="/projects" className="btn btn-secondary btn-sm">
                  Gestionar proyectos
                </Link>
              </div>
              <div className="card stack">
                <strong>2. Cargar archivos</strong>
                <p style={{ fontSize: 13 }}>
                  Sube PDF, Word, Excel, PowerPoint o imágenes con extracción automática y OCR.
                </p>
                <Link href="/documents" className="btn btn-sm">
                  Cargar primer documento
                </Link>
              </div>
              <div className="card stack">
                <strong>3. Consultar al asistente</strong>
                <p style={{ fontSize: 13 }}>
                  Haz preguntas en lenguaje natural con citas por página y detección de contradicciones.
                </p>
                <Link href="/assistant" className="btn btn-secondary btn-sm">
                  Ir a DocMind Assistant
                </Link>
              </div>
            </div>
          </section>
        )}

        <div className="grid-2">
          <section className="panel stack">
            <div className="section-head">
              <h2>Documentos recientes</h2>
              <Link href="/documents" style={{ color: "var(--accent)", fontSize: 13, fontWeight: 500 }}>
                Ver biblioteca completa
              </Link>
            </div>
            {loading ? (
              <p>Cargando documentos...</p>
            ) : docs.length === 0 ? (
              <EmptyState
                title="Sin documentos cargados"
                description="Sube el primer documento en la biblioteca para iniciar el procesamiento."
              />
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Documento</th>
                      <th>Categoría</th>
                      <th>Estado</th>
                      <th>Páginas</th>
                    </tr>
                  </thead>
                  <tbody>
                    {docs.slice(0, 6).map((d) => (
                      <tr key={d.id}>
                        <td>
                          <Link
                            href={`/documents/${d.id}`}
                            style={{ color: "var(--accent)", fontWeight: 500 }}
                          >
                            {d.filename}
                          </Link>
                        </td>
                        <td>{translateCategory(d.category)}</td>
                        <td>
                          <Badge tone={statusTone(d.status)}>{translateStatus(d.status)}</Badge>
                        </td>
                        <td className="tabular">{formatNumberCL(d.pages)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <section className="panel stack">
            <div className="section-head">
              <h2>Pendientes de revisión humana</h2>
              <Link href="/review" style={{ color: "var(--accent)", fontSize: 13, fontWeight: 500 }}>
                Abrir bandeja
              </Link>
            </div>
            {reviewQueue.length === 0 ? (
              <EmptyState
                title="Sin revisiones pendientes"
                description="No hay campos ambiguos ni inconsistencias esperando validación en este momento."
              />
            ) : (
              <ul className="clean-list">
                {reviewQueue.slice(0, 5).map((item) => (
                  <li key={item.document_id}>
                    <div>
                      <Link
                        href={`/documents/${item.document_id}`}
                        style={{ color: "var(--accent)", fontWeight: 500 }}
                      >
                        {item.filename}
                      </Link>
                      <div style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
                        Campos observados: {item.flagged_fields.join(", ") || "revisión general"}
                      </div>
                    </div>
                    <Badge tone="warn">{formatNumberCL(item.issue_count)} alertas</Badge>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>

        <div className="grid-2">
          <section className="panel stack">
            <div className="section-head">
              <h2>Consumo mensual del plan</h2>
              {["owner", "admin"].includes((role || "").toLowerCase()) && (
                <Link href="/billing" style={{ color: "var(--accent)", fontSize: 13, fontWeight: 500 }}>
                  Administrar plan
                </Link>
              )}
            </div>
            {meters.length === 0 ? (
              <p style={{ fontSize: 13 }}>
                Los medidores de cuota completos están disponibles para administradores en{" "}
                <Link href="/billing" style={{ color: "var(--accent)" }}>
                  Facturación
                </Link>
                .
              </p>
            ) : (
              <div className="stack">
                {meters.map(([key, meter]) => {
                  const pct = Math.min(100, meter.percent ?? 0);
                  const usedText =
                    key === "storage_bytes" ? formatBytesCL(meter.used) : formatNumberCL(meter.used);
                  const limitText =
                    meter.limit === null
                      ? "Ilimitado"
                      : key === "storage_bytes"
                        ? formatBytesCL(meter.limit)
                        : formatNumberCL(meter.limit);
                  const cls =
                    meter.status === "exceeded" ? "danger" : meter.status === "warning" ? "warn" : "";
                  return (
                    <div className="meter" key={key}>
                      <div className="meter-head">
                        <span>{resourceLabel(key)}</span>
                        <span className="tabular">
                          {usedText} / {limitText}
                        </span>
                      </div>
                      <div className="progress">
                        <span className={cls} style={{ width: `${pct}%` }} />
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </section>

          <section className="panel stack">
            <div className="section-head">
              <h2>Últimas consultas realizadas</h2>
              <Link href="/assistant" style={{ color: "var(--accent)", fontSize: 13, fontWeight: 500 }}>
                Nueva consulta
              </Link>
            </div>
            {queries.length === 0 ? (
              <EmptyState
                title="Aún no hay consultas"
                description="Formula una pregunta en DocMind Assistant sobre los documentos autorizados."
              />
            ) : (
              <ul className="clean-list">
                {queries.slice(0, 5).map((q) => (
                  <li key={q.id}>
                    <div>
                      <div style={{ fontWeight: 500 }}>{q.question}</div>
                      <div style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
                        {formatDateTimeCL(q.created_at)}
                      </div>
                    </div>
                    {q.abstained && <Badge tone="warn">Sin respaldo</Badge>}
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      </div>
    </AppShell>
  );
}
