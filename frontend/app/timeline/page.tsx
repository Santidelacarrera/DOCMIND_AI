"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { formatDateCL, formatNumberCL, translateCategory } from "../../lib/format";
import {
  EMPTY_FILTERS,
  EVENT_TYPE_OPTIONS,
  documentHref,
  filtersError,
  groupByMonth,
  provenanceMark,
  timelineErrorMessage,
  timelinePath,
  type TimelineEvent,
  type TimelineFilters,
  type TimelineResponse,
} from "../../lib/timeline";
import { useWorkspace } from "../../lib/workspace";

type Project = { id: string; name: string };

// Las categorías que asigna la clasificación automática (app.intelligence.classify_document).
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

export default function TimelinePage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [projects, setProjects] = useState<Project[]>([]);
  const [draft, setDraft] = useState<TimelineFilters>(EMPTY_FILTERS);
  const [applied, setApplied] = useState<TimelineFilters>(EMPTY_FILTERS);
  const [events, setEvents] = useState<TimelineEvent[]>([]);
  const [meta, setMeta] = useState<Omit<TimelineResponse, "events"> | null>(null);
  const [loading, setLoading] = useState(false);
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
    if (!orgId) return;
    void api(`/api/v1/projects?organization_id=${orgId}`).then(async (res) => {
      if (res.ok) setProjects((await res.json()) as Project[]);
    });
  }, [orgId]);

  const load = useCallback(
    async (filters: TimelineFilters, offset: number) => {
      if (!orgId) return;
      setLoading(true);
      setError(null);
      try {
        const res = await api(timelinePath(orgId, filters, offset));
        if (!res.ok) {
          const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
          setError(timelineErrorMessage(res.status, body.detail));
          if (offset === 0) {
            setEvents([]);
            setMeta(null);
          }
          return;
        }
        const data = (await res.json()) as TimelineResponse;
        const { events: page, ...rest } = data;
        setEvents((prev) => (offset === 0 ? page : [...prev, ...page]));
        setMeta(rest);
      } catch {
        setError("No se pudo conectar con el servidor.");
      } finally {
        setLoading(false);
      }
    },
    [orgId],
  );

  useEffect(() => {
    void Promise.resolve().then(() => load(EMPTY_FILTERS, 0));
  }, [load]);

  function applyFilters(e: FormEvent) {
    e.preventDefault();
    const problem = filtersError(draft);
    if (problem) {
      setError(problem);
      return;
    }
    setApplied(draft);
    void load(draft, 0);
  }

  function clearFilters() {
    setDraft(EMPTY_FILTERS);
    setApplied(EMPTY_FILTERS);
    void load(EMPTY_FILTERS, 0);
  }

  function set<K extends keyof TimelineFilters>(key: K, value: string) {
    setDraft((prev) => ({ ...prev, [key]: value }));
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

  const groups = groupByMonth(events);

  return (
    <AppShell current="timeline" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Inteligencia documental"
        title="Línea de tiempo"
        description="Fechas de emisión, vencimiento, pago, firma, vigencia, renovación y plazos procesales de tus documentos, en orden cronológico. Cada evento muestra la página y el fragmento literal que lo respalda."
      />

      {error && (
        <AlertBanner tone="danger" role="alert">
          {error}
        </AlertBanner>
      )}

      <div className="stack">
        <section className="panel stack" aria-label="Filtros de la línea de tiempo">
          <form onSubmit={applyFilters} className="stack">
            <div className="grid-3">
              <label>
                Proyecto
                <select value={draft.projectId} onChange={(e) => set("projectId", e.target.value)}>
                  <option value="">Todos los proyectos visibles</option>
                  {projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Categoría
                <select value={draft.category} onChange={(e) => set("category", e.target.value)}>
                  <option value="">Todas las categorías</option>
                  {CATEGORIES.map((c) => (
                    <option key={c} value={c}>
                      {translateCategory(c)}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Tipo de evento
                <select value={draft.eventType} onChange={(e) => set("eventType", e.target.value)}>
                  <option value="">Todos los tipos</option>
                  {(meta?.event_types ?? EVENT_TYPE_OPTIONS).map((t) => (
                    <option key={t.code} value={t.code}>
                      {t.label}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Desde
                <input type="date" value={draft.dateFrom} onChange={(e) => set("dateFrom", e.target.value)} />
              </label>
              <label>
                Hasta
                <input type="date" value={draft.dateTo} onChange={(e) => set("dateTo", e.target.value)} />
              </label>
            </div>
            <div className="toolbar">
              <button type="submit" disabled={loading || !orgId}>
                {loading ? "Cargando..." : "Aplicar filtros"}
              </button>
              <button type="button" className="btn-secondary" onClick={clearFilters} disabled={loading || !orgId}>
                Limpiar filtros
              </button>
            </div>
          </form>
        </section>

        {meta?.documents_truncated && (
          <AlertBanner tone="warn">
            Se analizaron los {formatNumberCL(meta.max_documents)} documentos más recientes que cumplen los filtros.
            Filtra por proyecto, categoría o fechas para ver eventos de documentos más antiguos.
          </AlertBanner>
        )}

        <section className="panel stack">
          <div className="section-head">
            <h2>Eventos</h2>
            {meta && (
              <Badge tone="accent">
                {formatNumberCL(meta.total)} evento(s) · {formatNumberCL(meta.documents_scanned)} documento(s)
              </Badge>
            )}
          </div>

          {loading && events.length === 0 ? (
            <p>Cargando línea de tiempo...</p>
          ) : events.length === 0 ? (
            <EmptyState
              title="Sin eventos fechados"
              description={
                applied === EMPTY_FILTERS
                  ? "Aún no hay fechas en los documentos procesados que puedes ver."
                  : "Ningún evento cumple los filtros elegidos."
              }
              action={
                <Link href="/documents" className="btn btn-secondary">
                  Ir a documentos
                </Link>
              }
            />
          ) : (
            <div className="stack">
              {groups.map((group) => (
                <section key={group.key} aria-label={group.label} className="stack">
                  <h3 style={{ fontSize: 15, margin: 0 }}>{group.label}</h3>
                  <ul className="clean-list">
                    {group.events.map((ev) => {
                      const mark = provenanceMark(ev);
                      return (
                        <li key={ev.id} style={{ alignItems: "flex-start" }}>
                          <div style={{ display: "grid", gap: 4, minWidth: 0 }}>
                            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
                              <strong className="tabular">{formatDateCL(ev.date)}</strong>
                              <Badge>{ev.type_label}</Badge>
                              <Badge tone={mark.tone}>{mark.label}</Badge>
                              {ev.confidence !== null && (
                                <span style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
                                  Confianza {Math.round(ev.confidence * 100)} %
                                </span>
                              )}
                            </div>
                            <div style={{ fontSize: 13 }}>
                              <Link href={documentHref(ev)} style={{ color: "var(--accent)", fontWeight: 500 }}>
                                {ev.document.filename}
                              </Link>
                              {ev.page ? ` · página ${ev.page}` : ""}
                              {ev.document.project_name ? ` · ${ev.document.project_name}` : ""}
                              {` · ${translateCategory(ev.document.category)}`}
                              {ev.field_name ? ` · campo «${ev.field_name}»` : ""}
                            </div>
                            {ev.fragment && (
                              <blockquote
                                style={{
                                  margin: 0,
                                  fontSize: 12,
                                  color: "var(--ink-secondary)",
                                  borderLeft: "2px solid var(--border-default)",
                                  paddingLeft: 8,
                                  overflowWrap: "anywhere",
                                }}
                              >
                                «{ev.fragment}»
                              </blockquote>
                            )}
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                </section>
              ))}
              {meta?.has_more && (
                <div className="toolbar">
                  <button
                    type="button"
                    className="btn-secondary"
                    disabled={loading}
                    onClick={() => void load(applied, events.length)}
                  >
                    {loading ? "Cargando..." : "Cargar más eventos"}
                  </button>
                </div>
              )}
            </div>
          )}
        </section>
      </div>
    </AppShell>
  );
}
