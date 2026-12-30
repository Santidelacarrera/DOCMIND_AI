"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { formatDateCL } from "../../lib/format";
import {
  type CaseData,
  casePath,
  type Deadline,
  type DeadlineList,
  deadlinesPath,
  groupDeadlines,
  remainingLabel,
  remainingTone,
  roleLabel,
  ruleLabel,
  type Source,
  sourceHref,
} from "../../lib/legal";
import { useWorkspace } from "../../lib/workspace";
import "./legal.css";

type Project = { id: string; name: string };

const AND = new Intl.ListFormat("es-CL", { type: "conjunction" });
const NO_CONNECTION = "No hay conexión con DocuMind. Revisa tu internet y prueba de nuevo.";

async function errorText(res: Response, fallback: string): Promise<string> {
  const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
  if (res.status === 404) return "Ese expediente ya no existe o no tienes acceso a él.";
  if (res.status === 403) return "No tienes permiso para ver expedientes de esta organización.";
  return typeof body.detail === "string" ? `${fallback} (${body.detail})` : fallback;
}

function SourceLink({ source, quoted = false }: { source: Source; quoted?: boolean }) {
  return (
    <span className="legal-source">
      <Link href={sourceHref(source)}>
        {source.filename}, página {source.page}
      </Link>
      {quoted && <q title={source.context}>{source.snippet}</q>}
    </span>
  );
}

type FactProps = { name: string; value: string; sources: Source[]; quoted: boolean; printed?: boolean };

/** What the case file says and the first place that says it; with the quotes open, every place and its words. */
function Fact({ name, value, sources, quoted, printed = false }: FactProps) {
  return (
    <div className="legal-fact">
      <dt>{name}</dt>
      <dd className={printed ? "legal-value printed" : "legal-value"}>{value}</dd>
      <dd className="legal-sources">
        {(quoted ? sources : sources.slice(0, 1)).map((s, i) => (
          <SourceLink key={`${s.document_id}-${s.page}-${i}`} source={s} quoted={quoted} />
        ))}
      </dd>
    </div>
  );
}

/** When, what and where it says so; how the days were counted opens from the phrase itself. */
function DeadlineRow({ item }: { item: Deadline }) {
  const tone = remainingTone(item);
  // Without a date, the reason below says more than the label.
  const label = item.reason ? "" : remainingLabel(item);
  return (
    <li className="legal-deadline">
      <div className="legal-when">
        {item.due_date && <strong className="tabular">{formatDateCL(item.due_date)}</strong>}
        {label && <span>{tone === "neutral" ? label : <Badge tone={tone}>{label}</Badge>}</span>}
      </div>
      <div className="legal-what">
        <details>
          <summary>
            <q className="legal-phrase">{item.phrase}</q>
          </summary>
          <p>
            {ruleLabel(item.rule)}
            {item.base_date && (
              <>
                , contados desde el <span className="tabular">{formatDateCL(item.base_date)}</span>
                {item.base_kind && (item.base_kind === "notificacion" ? ", fecha de la notificación" : ", fecha de la resolución")}
              </>
            )}
            .
          </p>
          <p>
            <q title={item.context}>{item.snippet}</q>
          </p>
        </details>
        {item.reason && <p>{item.reason}</p>}
        {item.warnings.map((w) => (
          <p key={w}>
            <mark>Ojo:</mark> {w}
          </p>
        ))}
      </div>
      <SourceLink source={{ ...item, origin: "page_text" }} />
    </li>
  );
}

export default function LegalPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [projects, setProjects] = useState<Project[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [projectId, setProjectId] = useState("");
  const [caseData, setCaseData] = useState<CaseData | null>(null);
  const [deadlines, setDeadlines] = useState<DeadlineList | null>(null);
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [busy, setBusy] = useState(false);
  const [downloading, setDownloading] = useState<"csv" | "xlsx" | null>(null);
  const [quoted, setQuoted] = useState(false);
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
      if (!res.ok) {
        setError(await errorText(res, "No se pudieron cargar los expedientes. Recarga la página."));
        return;
      }
      const list = (await res.json()) as Project[];
      setProjects(list);
      setLoaded(true);
      setProjectId((current) => (current && list.some((p) => p.id === current) ? current : (list[0]?.id ?? "")));
    });
  }, [orgId]);

  const load = useCallback(async () => {
    if (!orgId || !projectId) {
      setCaseData(null);
      setDeadlines(null);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const [caseRes, deadlineRes] = await Promise.all([
        api(casePath(orgId, projectId)),
        api(deadlinesPath(orgId, { projectId, dateFrom, dateTo })),
      ]);
      if (!caseRes.ok) {
        setCaseData(null);
        setError(await errorText(caseRes, "No se pudo leer el expediente."));
      } else {
        setCaseData((await caseRes.json()) as CaseData);
      }
      if (!deadlineRes.ok) {
        setDeadlines(null);
        setError(await errorText(deadlineRes, "No se pudieron calcular los plazos."));
      } else {
        setDeadlines((await deadlineRes.json()) as DeadlineList);
      }
    } catch {
      setError(NO_CONNECTION);
    } finally {
      setBusy(false);
    }
  }, [orgId, projectId, dateFrom, dateTo]);

  useEffect(() => {
    void Promise.resolve().then(load);
    // Filters apply with the button; the project change reloads by itself.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orgId, projectId]);

  function applyFilters(e: FormEvent) {
    e.preventDefault();
    void load();
  }

  async function download(format: "csv" | "xlsx") {
    if (!orgId || !projectId) return;
    setDownloading(format);
    setError(null);
    try {
      const res = await api(deadlinesPath(orgId, { projectId, dateFrom, dateTo, format }));
      if (!res.ok) {
        setError(await errorText(res, "No se pudieron descargar los plazos."));
        return;
      }
      const url = URL.createObjectURL(await res.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = `plazos.${format}`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch {
      setError(NO_CONNECTION);
    } finally {
      setDownloading(null);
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

  const kinds = ["rol", "rit", "ruc"] as const;
  const missing = caseData ? kinds.filter((k) => !caseData.identifiers[k]).map((k) => k.toUpperCase()) : [];
  const [court, ...otherCourts] = caseData?.courts ?? [];
  const hasFacts = Boolean(
    caseData && (missing.length < kinds.length || court || caseData.subjects.length || caseData.parties.length),
  );
  const groups = deadlines ? groupDeadlines(deadlines.items) : null;
  const partial = Boolean(deadlines && (deadlines.documents_truncated || deadlines.text_truncated || deadlines.items_truncated));

  return (
    <AppShell current="legal" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader title="Jurídico" />

      {error && (
        <AlertBanner tone="danger" role="alert">
          {error}
        </AlertBanner>
      )}

      {loaded && projects.length === 0 ? (
        <EmptyState
          title="Todavía no hay expedientes"
          description="Crea un proyecto por causa y sube ahí sus documentos."
          action={
            <Link href="/projects" className="btn">
              Crear un proyecto
            </Link>
          }
        />
      ) : (
        <div className="stack">
          <div className="legal-pick">
            <label>
              Expediente
              <select value={projectId} onChange={(e) => setProjectId(e.target.value)}>
                {projects.length === 0 && <option value="">{error ? "No se pudieron cargar" : "Buscando tus expedientes"}</option>}
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
            <button type="button" className="btn-secondary" onClick={() => void load()} disabled={busy || !projectId}>
              {busy ? "Leyendo" : "Leer de nuevo"}
            </button>
          </div>

          {/* The API's own disclaimer, once and in our words: it covers the deadlines and the case below. */}
          <AlertBanner>
            Leído automáticamente. No es asesoría legal: verifica cada dato y cada plazo en el expediente y con un abogado.
          </AlertBanner>

          {busy && !caseData && !deadlines && <p role="status">Leyendo los documentos del expediente.</p>}

          {deadlines && groups && (
            <section className="stack" aria-labelledby="deadlines-title">
              <div className="section-head">
                <h2 id="deadlines-title">
                  Plazos <span className="quiet">al {formatDateCL(deadlines.as_of)}</span>
                </h2>
                <div className="toolbar">
                  {(["xlsx", "csv"] as const).map((format) => (
                    <button
                      key={format}
                      type="button"
                      className={format === "xlsx" ? "btn-secondary" : "btn-ghost"}
                      aria-label={format === "xlsx" ? "Descargar Excel" : "Descargar CSV"}
                      disabled={!projectId || downloading !== null}
                      onClick={() => void download(format)}
                    >
                      {downloading === format ? "Descargando" : format === "xlsx" ? "Descargar Excel" : "CSV"}
                    </button>
                  ))}
                </div>
              </div>

              <details className="more-filters">
                <summary>Filtrar por vencimiento</summary>
                <form className="legal-dates" onSubmit={applyFilters}>
                  <label>
                    Desde
                    <input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
                  </label>
                  <label>
                    Hasta
                    <input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} />
                  </label>
                  <button type="submit" className="btn-secondary" disabled={busy || !projectId}>
                    Filtrar
                  </button>
                </form>
              </details>

              {partial && (
                <AlertBanner tone="warn">
                  El expediente no se leyó completo: pueden faltar plazos.
                </AlertBanner>
              )}

              {deadlines.items.length === 0 ? (
                <EmptyState
                  title="No encontramos plazos"
                  description={
                    dateFrom || dateTo ? "Prueba sin el filtro de fechas." : "Buscamos frases como «dentro de quinto día»."
                  }
                />
              ) : (
                (
                  [
                    ["Por vencer", groups.coming],
                    ["Ya vencieron", groups.past],
                    ["Sin fecha de vencimiento", groups.undated],
                  ] as const
                ).map(
                  ([title, items]) =>
                    items.length > 0 && (
                      <div key={title} className="legal-group">
                        <h3>{title}</h3>
                        <ul className="legal-deadlines">
                          {items.map((d, i) => (
                            <DeadlineRow key={`${d.document_id}-${d.page}-${i}`} item={d} />
                          ))}
                        </ul>
                      </div>
                    ),
                )
              )}
            </section>
          )}

          {caseData && (
            <section className="panel stack" aria-labelledby="case-title">
              <div className="section-head">
                <h2 id="case-title">La causa</h2>
                {hasFacts && (
                  <button type="button" className="btn-ghost" onClick={() => setQuoted(!quoted)}>
                    {quoted ? "Ocultar las citas" : "Ver las citas"}
                  </button>
                )}
              </div>
              {(caseData.documents_truncated || caseData.text_truncated) && (
                <AlertBanner tone="warn">
                  El expediente no se leyó completo: pueden faltar datos.
                </AlertBanner>
              )}
              {caseData.conflicts.map((c) => (
                <div key={c.kind} className="legal-conflict" role="status">
                  <strong>{c.message}</strong>
                  <ul>
                    {c.values.map((v) => (
                      <li key={v.normalized}>
                        <span className="printed">{v.normalized}</span>
                        <SourceLink source={v.sources[0]} quoted={quoted} />
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
              <dl className="legal-facts">
                {kinds.map((kind) => {
                  const found = caseData.identifiers[kind];
                  return (
                    found && (
                      <Fact
                        key={kind}
                        name={kind.toUpperCase()}
                        value={found.normalized}
                        sources={found.sources}
                        quoted={quoted}
                        printed
                      />
                    )
                  );
                })}
                {court && <Fact name="Tribunal" value={court.name} sources={court.sources} quoted={quoted} />}
                {caseData.subjects.map((s) => (
                  <Fact
                    key={`${s.kind}-${s.value}`}
                    name={s.kind === "materia" ? "Materia" : "Procedimiento"}
                    value={s.value}
                    sources={s.sources}
                    quoted={quoted}
                  />
                ))}
                {caseData.parties.map((p) => (
                  <Fact
                    key={`${p.role}-${p.name}`}
                    name={roleLabel(p.role)}
                    value={p.name}
                    sources={p.sources}
                    quoted={quoted}
                  />
                ))}
              </dl>
              {missing.length + (court ? 0 : 1) > 0 && (
                <p className="quiet">
                  No aparece{missing.length + (court ? 0 : 1) > 1 ? "n" : ""}:{" "}
                  {AND.format([...missing, ...(court ? [] : ["tribunal"])])}.
                </p>
              )}
              {otherCourts.length > 0 && <p className="quiet">También se nombra a {AND.format(otherCourts.map((c) => c.name))}.</p>}
            </section>
          )}
        </div>
      )}
    </AppShell>
  );
}
