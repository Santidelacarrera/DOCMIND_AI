"use client";

import Link from "next/link";
import { FormEvent, KeyboardEvent, useCallback, useEffect, useRef, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import {
  CALENDAR_TYPE_OPTIONS,
  EMPTY_CALENDAR_FILTERS,
  WEEKDAY_SHORT,
  buildMonthGrid,
  calendarErrorMessage,
  calendarPath,
  countByType,
  dayAriaLabel,
  eventDocumentHref,
  indexByDay,
  isoDay,
  longDay,
  monthOf,
  monthRange,
  monthTitle,
  moveFocus,
  shiftMonth,
  type CalendarFilters,
  type CalendarResponse,
  type YearMonth,
} from "../../lib/calendar";
import { formatNumberCL, translateCategory } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";

type Project = { id: string; name: string };

// Color de la marca de cada tipo en la grilla (el nombre del tipo siempre va en texto también).
const TYPE_COLORS: Record<string, string> = {
  vencimiento: "#b91c1c",
  pago: "#15803d",
  renovacion: "#7c3aed",
  audiencia_plazo: "#b45309",
  otro: "#475569",
};

function todayIso(): string {
  const now = new Date();
  return isoDay(now.getFullYear(), now.getMonth() + 1, now.getDate());
}

export default function CalendarPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [projects, setProjects] = useState<Project[]>([]);
  const [today] = useState(todayIso);
  const [month, setMonth] = useState<YearMonth>(() => monthOf(today) ?? { year: 2026, month: 1 });
  const [selected, setSelected] = useState(today);
  const [draft, setDraft] = useState<CalendarFilters>(EMPTY_CALENDAR_FILTERS);
  const [applied, setApplied] = useState<CalendarFilters>(EMPTY_CALENDAR_FILTERS);
  const [data, setData] = useState<CalendarResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const cellRefs = useRef(new Map<string, HTMLButtonElement>());
  const focusAfterRender = useRef(false);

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
    async (ym: YearMonth, filters: CalendarFilters) => {
      if (!orgId) return;
      setLoading(true);
      setError(null);
      try {
        const res = await api(calendarPath(orgId, monthRange(ym), filters));
        if (!res.ok) {
          const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
          setError(calendarErrorMessage(res.status, body.detail));
          setData(null);
          return;
        }
        setData((await res.json()) as CalendarResponse);
      } catch {
        setError("No se pudo conectar con el servidor.");
        setData(null);
      } finally {
        setLoading(false);
      }
    },
    [orgId],
  );

  useEffect(() => {
    void Promise.resolve().then(() => load(month, applied));
  }, [load, month, applied]);

  useEffect(() => {
    if (!focusAfterRender.current) return;
    focusAfterRender.current = false;
    cellRefs.current.get(selected)?.focus();
  }, [selected, month]);

  function select(iso: string, focus = false) {
    const target = monthOf(iso);
    if (!target) return;
    focusAfterRender.current = focus;
    setSelected(iso);
    if (target.year !== month.year || target.month !== month.month) setMonth(target);
  }

  function goMonth(delta: number) {
    const target = shiftMonth(month, delta);
    setMonth(target);
    setSelected(monthRange(target).from);
  }

  function onGridKey(e: KeyboardEvent<HTMLButtonElement>, iso: string) {
    const next = moveFocus(iso, e.key);
    if (next === null) return;
    e.preventDefault();
    select(next, true);
  }

  function applyFilters(e: FormEvent) {
    e.preventDefault();
    setApplied(draft);
  }

  function clearFilters() {
    setDraft(EMPTY_CALENDAR_FILTERS);
    setApplied(EMPTY_CALENDAR_FILTERS);
  }

  async function downloadIcs() {
    if (!orgId) return;
    setError(null);
    setDownloading(true);
    try {
      const res = await api(calendarPath(orgId, monthRange(month), applied, "ics"));
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
        setError(calendarErrorMessage(res.status, body.detail, "ics"));
        return;
      }
      const url = URL.createObjectURL(await res.blob());
      const a = document.createElement("a");
      a.href = url;
      const { from } = monthRange(month);
      a.download = `documind-calendario-${from.slice(0, 7)}.ics`;
      a.click();
      URL.revokeObjectURL(url);
    } catch {
      setError(calendarErrorMessage(0, null, "ics"));
    } finally {
      setDownloading(false);
    }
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

  const weeks = buildMonthGrid(month);
  const byDay = indexByDay(data?.days ?? []);
  const selectedDay = byDay.get(selected);
  const title = monthTitle(month);

  return (
    <AppShell current="calendar" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Inteligencia documental"
        title="Calendario"
        description="Vencimientos, pagos, renovaciones, audiencias y plazos de tus documentos, día por día. Cada evento muestra el documento, la página y el fragmento literal que lo respalda."
      />

      {error && (
        <AlertBanner tone="danger" role="alert">
          {error}
        </AlertBanner>
      )}

      <div className="stack">
        <section className="panel stack" aria-label="Filtros del calendario">
          <form onSubmit={applyFilters} className="stack">
            <div className="grid-3">
              <label>
                Proyecto
                <select value={draft.projectId} onChange={(e) => setDraft((p) => ({ ...p, projectId: e.target.value }))}>
                  <option value="">Todos los proyectos visibles</option>
                  {projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Tipo de evento
                <select value={draft.eventType} onChange={(e) => setDraft((p) => ({ ...p, eventType: e.target.value }))}>
                  <option value="">Todos los tipos</option>
                  {(data?.event_types ?? CALENDAR_TYPE_OPTIONS).map((t) => (
                    <option key={t.code} value={t.code}>
                      {t.label}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <div className="toolbar">
              <button type="submit" disabled={loading || !orgId}>
                {loading ? "Cargando..." : "Aplicar filtros"}
              </button>
              <button type="button" className="btn-secondary" onClick={clearFilters} disabled={loading || !orgId}>
                Limpiar filtros
              </button>
              <button
                type="button"
                className="btn-secondary"
                onClick={() => void downloadIcs()}
                disabled={downloading || !orgId}
                aria-label={`Descargar ${title} como archivo de calendario .ics`}
              >
                {downloading ? "Descargando..." : "Descargar .ics del mes"}
              </button>
            </div>
          </form>
        </section>

        {data?.documents_truncated && (
          <AlertBanner tone="warn">
            Se analizaron los {formatNumberCL(data.max_documents)} documentos más recientes. Filtra por proyecto para ver
            fechas de documentos más antiguos.
          </AlertBanner>
        )}
        {data?.text_truncated && (
          <AlertBanner tone="warn">
            Se alcanzó el tope de texto que se lee por consulta: algunas páginas no se revisaron. Filtra por proyecto para
            acotar la búsqueda.
          </AlertBanner>
        )}
        {data?.events_truncated && (
          <AlertBanner tone="warn">
            Se muestran los primeros {formatNumberCL(data.max_events)} eventos del mes. Filtra por proyecto o tipo para ver
            el resto.
          </AlertBanner>
        )}

        <section className="panel stack" aria-labelledby="calendar-month-title">
          <div className="section-head">
            <h2 id="calendar-month-title" aria-live="polite">
              {title}
            </h2>
            <div className="toolbar">
              <button type="button" className="btn-secondary btn-sm" onClick={() => goMonth(-1)} aria-label="Mes anterior">
                ‹ Anterior
              </button>
              <button
                type="button"
                className="btn-secondary btn-sm"
                onClick={() => select(today, true)}
                aria-label="Ir a hoy"
              >
                Hoy
              </button>
              <button type="button" className="btn-secondary btn-sm" onClick={() => goMonth(1)} aria-label="Mes siguiente">
                Siguiente ›
              </button>
            </div>
          </div>
          {data && (
            <p style={{ margin: 0, fontSize: 13, color: "var(--ink-tertiary)" }}>
              {formatNumberCL(data.total)} evento(s) en el mes · {formatNumberCL(data.documents_scanned)} documento(s)
              revisado(s). Usa las flechas para moverte por los días; Inicio/Fin van al comienzo y fin de la semana, RePág y
              AvPág cambian de mes.
            </p>
          )}

          <div style={{ overflowX: "auto" }}>
            <table
              role="grid"
              aria-labelledby="calendar-month-title"
              aria-busy={loading}
              style={{ width: "100%", borderCollapse: "collapse", tableLayout: "fixed", minWidth: 560 }}
            >
              <thead>
                <tr>
                  {WEEKDAY_SHORT.map((d) => (
                    <th
                      key={d}
                      scope="col"
                      style={{ fontSize: 12, color: "var(--ink-tertiary)", padding: "4px 0", fontWeight: 600 }}
                    >
                      {d}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {weeks.map((week) => (
                  <tr key={week[0].iso}>
                    {week.map((cell) => {
                      const day = byDay.get(cell.iso);
                      const counts = countByType(day);
                      const isSelected = cell.iso === selected;
                      return (
                        <td key={cell.iso} role="gridcell" aria-selected={isSelected} style={{ padding: 2, verticalAlign: "top" }}>
                          <button
                            type="button"
                            ref={(el) => {
                              if (el) cellRefs.current.set(cell.iso, el);
                              else cellRefs.current.delete(cell.iso);
                            }}
                            tabIndex={isSelected ? 0 : -1}
                            aria-label={dayAriaLabel(cell.iso, day?.count ?? 0)}
                            aria-current={cell.iso === today ? "date" : undefined}
                            onClick={() => select(cell.iso)}
                            onKeyDown={(e) => onGridKey(e, cell.iso)}
                            style={{
                              width: "100%",
                              minHeight: 72,
                              display: "flex",
                              flexDirection: "column",
                              alignItems: "flex-start",
                              gap: 4,
                              padding: 6,
                              borderRadius: 6,
                              border: isSelected ? "2px solid var(--accent)" : "1px solid var(--border-default)",
                              background: cell.inMonth ? "var(--surface)" : "var(--surface-subtle)",
                              color: cell.inMonth ? "var(--ink-primary)" : "var(--ink-muted)",
                              fontWeight: cell.iso === today ? 700 : 400,
                              textAlign: "left",
                            }}
                          >
                            <span className="tabular" aria-hidden="true">
                              {cell.day}
                            </span>
                            {counts.map((c) => (
                              <span
                                key={c.code}
                                aria-hidden="true"
                                title={c.label}
                                style={{ display: "flex", alignItems: "center", gap: 4, fontSize: 11 }}
                              >
                                <span
                                  style={{
                                    width: 8,
                                    height: 8,
                                    borderRadius: 4,
                                    background: TYPE_COLORS[c.code] ?? TYPE_COLORS.otro,
                                    flex: "none",
                                  }}
                                />
                                {c.count} {c.label}
                              </span>
                            ))}
                          </button>
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section className="panel stack" aria-labelledby="calendar-day-title" aria-live="polite">
          <div className="section-head">
            <h2 id="calendar-day-title" style={{ textTransform: "none" }}>
              {longDay(selected).charAt(0).toUpperCase() + longDay(selected).slice(1)}
            </h2>
            {selectedDay && <Badge tone="accent">{formatNumberCL(selectedDay.count)} evento(s)</Badge>}
          </div>
          {loading && !data ? (
            <p>Cargando calendario...</p>
          ) : !selectedDay ? (
            <EmptyState
              title="Sin eventos este día"
              description={
                data && data.total > 0
                  ? "Elige otro día marcado en la grilla."
                  : "No hay fechas en los documentos procesados que puedes ver para este mes."
              }
              action={
                <Link href="/documents" className="btn btn-secondary">
                  Ir a documentos
                </Link>
              }
            />
          ) : (
            <ul className="clean-list">
              {selectedDay.events.map((ev) => (
                <li key={ev.id} style={{ alignItems: "flex-start" }}>
                  <div style={{ display: "grid", gap: 4, minWidth: 0 }}>
                    <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
                      <Badge>{ev.type_label}</Badge>
                      {ev.type === "otro" && ev.timeline_type !== "otro" && (
                        <span style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>{ev.timeline_type_label}</span>
                      )}
                      <Badge tone={ev.verified ? "ok" : ev.origin === "campo_extraido" ? "accent" : "neutral"}>
                        {ev.verified
                          ? "Verificado por una persona"
                          : ev.origin === "campo_extraido"
                            ? "Campo extraído"
                            : "Detectado en el texto"}
                      </Badge>
                    </div>
                    <div style={{ fontSize: 13 }}>
                      <Link
                        href={eventDocumentHref(ev)}
                        style={{ color: "var(--accent)", fontWeight: 500 }}
                        aria-label={`Abrir ${ev.document.filename}${ev.page ? ` en la página ${ev.page}` : ""}`}
                      >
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
              ))}
            </ul>
          )}
        </section>
      </div>
    </AppShell>
  );
}
