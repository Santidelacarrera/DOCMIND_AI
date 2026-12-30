"use client";

import Link from "next/link";
import { FormEvent, Fragment, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { PenTick } from "../../components/PenMark";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { count, fieldLabel } from "../../lib/fieldLabels";
import { formatDateCL, formatNumberCL, translateCategory } from "../../lib/format";
import {
  EMPTY_FILTERS,
  EVENT_TYPE_OPTIONS,
  documentHref,
  filtersError,
  firstFromToday,
  groupByMonth,
  provenanceMark,
  timelineErrorMessage,
  timelinePath,
  todayISO,
  type TimelineEvent,
  type TimelineFilters,
  type TimelineResponse,
} from "../../lib/timeline";
import { useWorkspace } from "../../lib/workspace";
import "./timeline.css";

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

/** Where today falls between what already happened and what is coming. */
function TodayLine({ today, as: Tag = "li" }: { today: string; as?: "li" | "div" }) {
  return (
    <Tag id="hoy" className="timeline-today">
      <strong>
        Hoy, <span className="tabular">{formatDateCL(today)}</span>
      </strong>
    </Tag>
  );
}

/** The day, what it is and where it says so. How it was found and the words themselves open from its name. */
function TimelineRow({ event: ev }: { event: TimelineEvent }) {
  const mark = provenanceMark(ev);
  const { document: doc } = ev;
  return (
    <li className="timeline-event">
      <strong className="tabular timeline-date">{formatDateCL(ev.date)}</strong>
      <details className="timeline-what">
        <summary>
          <h4>{ev.type_label}</h4>
          {mark.byPerson && <PenTick seed={ev.id} label={mark.label} />}
        </summary>
        {ev.fragment && <blockquote className="citation-quote">{ev.fragment}</blockquote>}
        <p className="quiet">
          {mark.label}
          {ev.field_name ? ` (${fieldLabel(ev.field_name)})` : ""}
          {ev.confidence !== null && !mark.byPerson ? `, lectura al ${Math.round(ev.confidence * 100)}%` : ""}
        </p>
        <p className="quiet">{[translateCategory(doc.category), doc.project_name].filter(Boolean).join(", ")}</p>
      </details>
      <Link href={documentHref(ev)} className="timeline-doc">
        {doc.filename}
        {ev.page ? `, página ${ev.page}` : ""}
      </Link>
    </li>
  );
}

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
        setError("No hay conexión con DocuMind. Revisa tu internet y prueba de nuevo.");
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
  const filtersOn = Object.values(applied).filter(Boolean).length;
  const today = todayISO();
  const firstAhead = firstFromToday(events, today);
  // With more events to load, "today" may still be further on.
  const todayAtEnd = events.length > 0 && !firstAhead && !meta?.has_more;
  const thisMonth = today.slice(0, 7);

  return (
    <AppShell current="timeline" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader title="Línea de tiempo" />

      {error && (
        <AlertBanner tone="danger" role="alert">
          {error}
        </AlertBanner>
      )}

      <div className="stack">
        <details className="more-filters">
          <summary>
            Filtrar
            {filtersOn > 0 && <Badge tone="accent">{count(filtersOn, "filtro puesto", "filtros puestos")}</Badge>}
          </summary>
          <form onSubmit={applyFilters} className="timeline-filters" aria-label="Filtros de la línea de tiempo">
            <label>
              Proyecto
              <select value={draft.projectId} onChange={(e) => set("projectId", e.target.value)}>
                <option value="">Todos</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Tipo de fecha
              <select value={draft.eventType} onChange={(e) => set("eventType", e.target.value)}>
                <option value="">Todas</option>
                {(meta?.event_types ?? EVENT_TYPE_OPTIONS).map((t) => (
                  <option key={t.code} value={t.code}>
                    {t.label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Tipo de documento
              <select value={draft.category} onChange={(e) => set("category", e.target.value)}>
                <option value="">Todos</option>
                {CATEGORIES.map((c) => (
                  <option key={c} value={c}>
                    {translateCategory(c)}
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
            <div className="toolbar">
              <button type="submit" disabled={loading || !orgId}>
                Filtrar
              </button>
              {filtersOn > 0 && (
                <button type="button" className="btn-ghost" onClick={clearFilters} disabled={loading || !orgId}>
                  Quitar filtros
                </button>
              )}
            </div>
          </form>
        </details>

        {meta?.documents_truncated && (
          <AlertBanner tone="warn">
            Solo están los {formatNumberCL(meta.max_documents)} documentos más recientes. Filtra para ver los más antiguos.
          </AlertBanner>
        )}

        {events.length === 0 ? (
          loading || (!meta && !error) ? (
            <p role="status">Ordenando las fechas de tus documentos.</p>
          ) : (
            !error && (
              <EmptyState
                title={filtersOn > 0 ? "Ninguna fecha calza con esos filtros" : "Todavía no hay fechas"}
                description={
                  filtersOn > 0 ? "Quita alguno." : "Salen de tus contratos, demandas y facturas."
                }
                action={
                  filtersOn > 0 ? undefined : (
                    <Link href="/documents" className="btn">
                      Subir documentos
                    </Link>
                  )
                }
              />
            )
          )
        ) : (
          <section aria-labelledby="timeline-title">
            <div className="section-head">
              <h2 id="timeline-title">{meta ? count(meta.total, "fecha", "fechas") : "Fechas"}</h2>
              {(firstAhead || todayAtEnd) && (
                <a href="#hoy" className="btn btn-secondary">
                  Ir a hoy
                </a>
              )}
            </div>
            {groups.map((group, index) => {
              // Today goes between two months unless one of them is this month.
              const before = group.key > thisMonth && group.events[0].id === firstAhead;
              const last = todayAtEnd && index === groups.length - 1;
              return (
                <Fragment key={group.key}>
                  {before && <TodayLine today={today} as="div" />}
                  <section className="timeline-month" aria-labelledby={`mes-${group.key}`}>
                    <h3 id={`mes-${group.key}`}>{group.label}</h3>
                    <ol className="timeline-events">
                      {group.events.map((ev) => (
                        <Fragment key={ev.id}>
                          {ev.id === firstAhead && !before && <TodayLine today={today} />}
                          <TimelineRow event={ev} />
                        </Fragment>
                      ))}
                      {last && group.key === thisMonth && <TodayLine today={today} />}
                    </ol>
                  </section>
                  {last && group.key !== thisMonth && <TodayLine today={today} as="div" />}
                </Fragment>
              );
            })}
            {meta?.has_more && (
              <button
                type="button"
                className="btn-secondary"
                disabled={loading}
                onClick={() => void load(applied, events.length)}
              >
                {loading ? "Cargando" : "Ver más fechas"}
              </button>
            )}
          </section>
        )}
      </div>
    </AppShell>
  );
}
