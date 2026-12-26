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
  remainingLabel,
  remainingTone,
  roleLabel,
  ruleLabel,
  type Source,
  sourceHref,
} from "../../lib/legal";
import { useWorkspace } from "../../lib/workspace";

type Project = { id: string; name: string };

const MUTED = { color: "var(--ink-muted)", fontSize: "0.85em" } as const;

async function errorText(res: Response, fallback: string): Promise<string> {
  const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
  if (res.status === 404) return "El expediente no existe o no tienes acceso a él.";
  if (res.status === 403) return "No tienes permiso para esta consulta en la organización.";
  return typeof body.detail === "string" ? body.detail : fallback;
}

function SourceLink({ source }: { source: Source }) {
  return (
    <span>
      <Link href={sourceHref(source)} style={{ color: "var(--accent)" }}>
        {source.filename}, p. {source.page}
      </Link>{" "}
      <q title={source.context}>{source.snippet}</q>
    </span>
  );
}

function Sources({ sources }: { sources: Source[] }) {
  return (
    <ul className="stack" style={{ margin: 0, paddingLeft: 18 }}>
      {sources.slice(0, 5).map((s, i) => (
        <li key={`${s.document_id}-${s.page}-${i}`}>
          <SourceLink source={s} />
        </li>
      ))}
      {sources.length > 5 && <li>… y {sources.length - 5} citas más</li>}
    </ul>
  );
}

export default function LegalPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState("");
  const [caseData, setCaseData] = useState<CaseData | null>(null);
  const [deadlines, setDeadlines] = useState<DeadlineList | null>(null);
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [busy, setBusy] = useState(false);
  const [downloading, setDownloading] = useState<"csv" | "xlsx" | null>(null);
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
        setError(await errorText(res, "No se pudieron cargar los expedientes."));
        return;
      }
      const list = (await res.json()) as Project[];
      setProjects(list);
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
      setError("No se pudo conectar con el servidor.");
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
        setError(await errorText(res, `No se pudo exportar ${format.toUpperCase()}.`));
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
      setError(`No se pudo descargar ${format.toUpperCase()}.`);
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

  const identifiers = caseData ? (["rol", "rit", "ruc"] as const) : [];

  return (
    <AppShell current="legal" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Jurídico Chile"
        title="Expediente y plazos procesales"
        description="ROL, RIT y RUC, tribunal, partes, materia y plazos detectados en los documentos del expediente. Cada dato cita su documento y página. No es asesoría legal: verifica todo en el expediente."
        actions={
          <button type="button" className="btn-secondary" onClick={() => void load()} disabled={busy || !projectId}>
            {busy ? "Analizando…" : "Actualizar"}
          </button>
        }
      />

      {error && <AlertBanner tone="danger">{error}</AlertBanner>}

      <section className="panel stack">
        <label>
          Expediente (proyecto)
          <select value={projectId} onChange={(e) => setProjectId(e.target.value)} aria-label="Expediente">
            {projects.length === 0 && <option value="">Sin expedientes visibles</option>}
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </label>
      </section>

      {caseData && (
        <section className="panel stack" aria-label="Ficha del expediente">
          <h2>Ficha del expediente</h2>
          <AlertBanner tone="warn">{caseData.disclaimer}</AlertBanner>
          <p>
            {caseData.documents_analyzed} documentos analizados
            {caseData.documents_truncated && " (hay más documentos de los que se analizan por consulta)"}
            {caseData.text_truncated && " · parte del texto quedó fuera del límite por consulta"}
          </p>
          {caseData.conflicts.map((c) => (
            <AlertBanner key={c.kind} tone="danger">
              <strong>{c.message}</strong>
              <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
                {c.values.map((v) => (
                  <li key={v.normalized}>
                    <code>{v.normalized}</code>: <SourceLink source={v.sources[0]} />
                  </li>
                ))}
              </ul>
            </AlertBanner>
          ))}
          <div className="table-wrap">
            <table>
              <tbody>
                {identifiers.map((kind) => {
                  const value = caseData.identifiers[kind];
                  return (
                    <tr key={kind}>
                      <th scope="row">{kind.toUpperCase()}</th>
                      <td>{value ? <code>{value.normalized}</code> : "No encontrado"}</td>
                      <td>{value ? <Sources sources={value.sources} /> : "—"}</td>
                    </tr>
                  );
                })}
                <tr>
                  <th scope="row">Tribunal</th>
                  <td>{caseData.courts[0]?.name ?? "No encontrado"}</td>
                  <td>{caseData.courts[0] ? <Sources sources={caseData.courts[0].sources} /> : "—"}</td>
                </tr>
                {caseData.subjects.map((s) => (
                  <tr key={`${s.kind}-${s.value}`}>
                    <th scope="row">{s.kind === "materia" ? "Materia" : "Procedimiento"}</th>
                    <td>{s.value}</td>
                    <td>
                      <Sources sources={s.sources} />
                    </td>
                  </tr>
                ))}
                {caseData.parties.map((p) => (
                  <tr key={`${p.role}-${p.name}`}>
                    <th scope="row">{roleLabel(p.role)}</th>
                    <td>{p.name}</td>
                    <td>
                      <Sources sources={p.sources} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {caseData.courts.length > 1 && (
            <p>
              Otros tribunales mencionados: {caseData.courts.slice(1).map((c) => c.name).join(" · ")}
            </p>
          )}
        </section>
      )}

      <section className="panel stack" aria-label="Plazos procesales">
        <h2>Plazos procesales</h2>
        <form className="toolbar" onSubmit={applyFilters}>
          <label>
            Vencen desde
            <input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
          </label>
          <label>
            hasta
            <input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} />
          </label>
          <button type="submit" disabled={busy || !projectId}>
            Filtrar
          </button>
          <button
            type="button"
            className="btn-secondary"
            disabled={!projectId || downloading !== null}
            onClick={() => void download("csv")}
          >
            {downloading === "csv" ? "Exportando…" : "Exportar CSV"}
          </button>
          <button
            type="button"
            className="btn-secondary"
            disabled={!projectId || downloading !== null}
            onClick={() => void download("xlsx")}
          >
            {downloading === "xlsx" ? "Exportando…" : "Exportar Excel"}
          </button>
        </form>
        {deadlines && deadlines.items.length === 0 ? (
          <EmptyState
            title="Sin plazos detectados"
            description="No se encontraron frases de plazo (por ejemplo «dentro de quinto día» o «traslado por 6 días») en los documentos del expediente."
          />
        ) : (
          deadlines && (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Vencimiento</th>
                    <th>Días restantes</th>
                    <th>Plazo</th>
                    <th>Cómputo</th>
                    <th>Fecha base</th>
                    <th>Fuente</th>
                  </tr>
                </thead>
                <tbody>
                  {deadlines.items.map((d: Deadline, i) => (
                    <tr key={`${d.document_id}-${d.page}-${i}`}>
                      <td>{d.due_date ? formatDateCL(d.due_date) : "—"}</td>
                      <td>
                        <Badge tone={remainingTone(d)}>{remainingLabel(d)}</Badge>
                        {d.reason && <div style={MUTED}>{d.reason}</div>}
                      </td>
                      <td>
                        <q>{d.phrase}</q>
                      </td>
                      <td>{ruleLabel(d.rule)}</td>
                      <td>
                        {d.base_date ? formatDateCL(d.base_date) : "—"}
                        {d.base_kind && (
                          <div style={MUTED}>{d.base_kind === "notificacion" ? "notificación" : "resolución"}</div>
                        )}
                        {d.warnings.map((w) => (
                          <div key={w} style={MUTED}>
                            {w}
                          </div>
                        ))}
                      </td>
                      <td>
                        <SourceLink source={{ ...d, origin: "page_text" }} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        )}
        {deadlines && <p style={MUTED}>{deadlines.disclaimer} Días restantes calculados al {formatDateCL(deadlines.as_of)}.</p>}
      </section>
    </AppShell>
  );
}
