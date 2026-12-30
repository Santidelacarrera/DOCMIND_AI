"use client";

import Link from "next/link";
import { FormEvent, KeyboardEvent, useCallback, useEffect, useRef, useState } from "react";
import AppShell from "../../components/AppShell";
import { PenTick } from "../../components/PenMark";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import {
  CALENDAR_TYPE_OPTIONS,
  EMPTY_CALENDAR_FILTERS,
  WEEKDAY_NAMES,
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
  type CalendarDay,
  type CalendarEvent,
  type CalendarFilters,
  type CalendarResponse,
  type YearMonth,
} from "../../lib/calendar";
import { count, fieldLabel } from "../../lib/fieldLabels";
import { formatNumberCL, translateCategory } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";
import "./calendar.css";

type Project = { id: string; name: string };

const TYPE_CODES = CALENDAR_TYPE_OPTIONS.map((t) => t.code);

/** The kind of date, written on a slip of its colour (calendar.css): the colour never stands alone. */
function TypeSlip({ code, label }: { code: string; label: string }) {
  return <span className={`calendar-slip calendar-${TYPE_CODES.includes(code) ? code : "otro"}`}>{label}</span>;
}

function Event({ ev }: { ev: CalendarEvent }) {
  // "Otro" says nothing: the timeline knows whether it is an issue date, a signature or a start.
  const label = ev.type === "otro" && ev.timeline_type !== "otro" ? ev.timeline_type_label : ev.type_label;
  return (
    <li className="calendar-event">
      <TypeSlip code={ev.type} label={label} />
      <Link href={eventDocumentHref(ev)} aria-label={`Abrir ${ev.document.filename}${ev.page ? ` en la página ${ev.page}` : ""}`}>
        {ev.document.filename}
      </Link>
      <span className="quiet">
        {[
          ev.document.project_name ?? "",
          translateCategory(ev.document.category),
          ev.page ? `página ${ev.page}` : "",
          ev.field_name ? `dato «${fieldLabel(ev.field_name)}»` : "",
        ]
          .filter(Boolean)
          .join(", ")}
      </span>
      {ev.fragment && <blockquote className="citation-quote">{ev.fragment}</blockquote>}
      {ev.verified ? (
        <span className="calendar-by-hand">
          <PenTick seed={ev.id} />
          Revisado por una persona
        </span>
      ) : (
        <span className="quiet">
          {ev.origin === "campo_extraido" ? "Dato leído del documento, sin revisar" : "Encontrado en el texto, sin revisar"}
        </span>
      )}
    </li>
  );
}

function capital(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** The phone view: one block per day that has something. */
function AgendaDays({ days, today }: { days: CalendarDay[]; today: string }) {
  return days.map((day) => (
    <section key={day.date} className="calendar-agenda-day" aria-label={capital(longDay(day.date))}>
      <h3 className={day.date === today ? "calendar-is-today" : undefined}>
        <span className="printed">{Number(day.date.slice(8))}</span>
        <small>{day.date === today ? "hoy" : longDay(day.date).split(" ")[0]}</small>
      </h3>
      <ul>
        {day.events.map((ev) => (
          <Event key={ev.id} ev={ev} />
        ))}
      </ul>
    </section>
  ));
}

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
  const range = monthRange(month);
  // While another month loads, the answer on hand is still the previous one: do not show it under the new title.
  const shown = data && data.from === range.from ? data : null;
  const days = shown?.days ?? [];
  const byDay = indexByDay(days);
  const selectedDay = byDay.get(selected);
  const title = monthTitle(month);
  const filterCount = [applied.projectId, applied.eventType].filter(Boolean).length;
  const inThisMonth = today >= range.from && today <= range.to;
  const past = inThisMonth ? days.filter((d) => d.date < today) : [];
  const coming = inThisMonth ? days.filter((d) => d.date >= today) : days;

  return (
    <AppShell current="calendar" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        title="Calendario"
        actions={
          orgId ? (
            <button
              type="button"
              className="btn-secondary"
              onClick={() => void downloadIcs()}
              disabled={downloading}
              aria-label={`Descargar ${title} como archivo de calendario .ics`}
            >
              {downloading ? "Descargando" : "Descargar el mes (.ics)"}
            </button>
          ) : undefined
        }
      />

      {error && (
        <AlertBanner tone="danger" role="alert">
          {error}
        </AlertBanner>
      )}

      {/* The dates are this computer's: they are drawn once the session is known, not on the server. */}
      {ready && (
        <div className="stack calendar-body">
          {shown?.documents_truncated && (
            <AlertBanner tone="warn">
              Se revisaron los {formatNumberCL(shown.max_documents)} documentos más recientes. Elige un proyecto para ver
              fechas de documentos más antiguos.
            </AlertBanner>
          )}
          {shown?.text_truncated && (
            <AlertBanner tone="warn">
              Hay más texto del que se alcanza a leer de una vez, así que algunas páginas quedaron sin revisar. Elige un
              proyecto para acotar la búsqueda.
            </AlertBanner>
          )}
          {shown?.events_truncated && (
            <AlertBanner tone="warn">
              Se muestran las primeras {formatNumberCL(shown.max_events)} fechas del mes. Elige un proyecto o un tipo de
              fecha para ver el resto.
            </AlertBanner>
          )}

          <div className="calendar-head">
            <h2 id="calendar-month-title" aria-live="polite">
              {title}
            </h2>
            <div className="toolbar">
              <button type="button" className="btn-secondary btn-sm" onClick={() => goMonth(-1)} aria-label="Mes anterior">
                Anterior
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
                Siguiente
              </button>
            </div>
            <details className="calendar-filter">
              <summary>
                Ver solo un proyecto o un tipo de fecha
                {filterCount > 0 && <Badge tone="accent">{count(filterCount, "filtro puesto", "filtros puestos")}</Badge>}
              </summary>
              <form onSubmit={applyFilters} aria-label="Filtros del calendario">
                <label>
                  Proyecto
                  <select value={draft.projectId} onChange={(e) => setDraft((p) => ({ ...p, projectId: e.target.value }))}>
                    <option value="">Todos los que puedes ver</option>
                    {projects.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Tipo de fecha
                  <select value={draft.eventType} onChange={(e) => setDraft((p) => ({ ...p, eventType: e.target.value }))}>
                    <option value="">Todos</option>
                    {(data?.event_types ?? CALENDAR_TYPE_OPTIONS).map((t) => (
                      <option key={t.code} value={t.code}>
                        {t.label}
                      </option>
                    ))}
                  </select>
                </label>
                <div className="toolbar">
                  <button type="submit" disabled={loading || !orgId}>
                    Filtrar
                  </button>
                  {filterCount > 0 && (
                    <button type="button" className="btn-ghost" onClick={clearFilters} disabled={loading || !orgId}>
                      Quitar filtros
                    </button>
                  )}
                </div>
              </form>
            </details>
          </div>

          <div className="calendar-desk">
            <section aria-labelledby="calendar-month-title">
              <table role="grid" className="calendar-grid" aria-labelledby="calendar-month-title" aria-busy={loading}>
                <thead>
                  <tr>
                    {WEEKDAY_NAMES.map((d) => (
                      <th key={d} scope="col">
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
                        const isSelected = cell.iso === selected;
                        const isToday = cell.iso === today;
                        return (
                          <td key={cell.iso} role="gridcell" aria-selected={isSelected}>
                            <button
                              type="button"
                              ref={(el) => {
                                if (el) cellRefs.current.set(cell.iso, el);
                                else cellRefs.current.delete(cell.iso);
                              }}
                              className={[
                                "calendar-cell",
                                cell.inMonth ? "" : "calendar-other-month",
                                isSelected ? "calendar-selected" : "",
                                isToday ? "calendar-is-today" : "",
                              ]
                                .filter(Boolean)
                                .join(" ")}
                              tabIndex={isSelected ? 0 : -1}
                              aria-label={dayAriaLabel(cell.iso, day?.count ?? 0)}
                              aria-current={isToday ? "date" : undefined}
                              onClick={() => select(cell.iso)}
                              onKeyDown={(e) => onGridKey(e, cell.iso)}
                            >
                              <span className="calendar-number" aria-hidden="true">
                                <span className="printed">{cell.day}</span>
                                {isToday && <small>hoy</small>}
                              </span>
                              {countByType(day).map((c) => (
                                <span key={c.code} aria-hidden="true">
                                  <TypeSlip code={c.code} label={c.count > 1 ? `${c.label} (${c.count})` : c.label} />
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
              <p className="quiet">
                {shown && shown.total > 0
                  ? `${count(shown.total, "fecha", "fechas")} este mes, en ${count(shown.documents_scanned, "documento revisado", "documentos revisados")}. `
                  : ""}
                Con el teclado, las flechas cambian de día, Inicio y Fin van a los extremos de la semana, y RePág y AvPág
                cambian de mes.
              </p>
            </section>

            <section className="calendar-day" aria-labelledby="calendar-day-title" aria-live="polite">
              <h2 id="calendar-day-title">
                {selected === today && "Hoy, "}
                {selected === today ? longDay(selected) : capital(longDay(selected))}
              </h2>
              {loading && !shown ? (
                <p>Buscando las fechas del mes.</p>
              ) : selectedDay ? (
                <ul>
                  {selectedDay.events.map((ev) => (
                    <Event key={ev.id} ev={ev} />
                  ))}
                </ul>
              ) : shown && shown.total > 0 ? (
                <p>Nada para este día. Los días con fechas tienen su tipo escrito.</p>
              ) : shown ? (
                <NothingThisMonth filtered={filterCount > 0} />
              ) : null}
            </section>
          </div>

          {/* The same month on a phone: a list by day, from today on. */}
          <div className="calendar-agenda" aria-busy={loading}>
            {!shown && loading && <p>Buscando las fechas del mes.</p>}
            {shown && shown.total === 0 && <NothingThisMonth filtered={filterCount > 0} />}
            {past.length > 0 && (
              <details>
                <summary>{count(past.length, "día anterior con fechas", "días anteriores con fechas")}</summary>
                <AgendaDays days={past} today={today} />
              </details>
            )}
            {shown && shown.total > 0 && coming.length === 0 && <p>No queda nada en lo que resta del mes.</p>}
            <AgendaDays days={coming} today={today} />
          </div>
        </div>
      )}
    </AppShell>
  );
}

function NothingThisMonth({ filtered }: { filtered: boolean }) {
  return (
    <EmptyState
      title="Este mes no tiene fechas"
      description={
        filtered
          ? "Ningún documento con esos filtros nombra una fecha de este mes. Quita un filtro o mira otro mes."
          : "Ninguno de los documentos que puedes ver nombra una fecha de este mes. Mira otro mes, o sube los contratos y facturas que falten."
      }
      action={
        <Link href="/documents" className="btn btn-secondary">
          Ir a Documentos
        </Link>
      }
    />
  );
}
