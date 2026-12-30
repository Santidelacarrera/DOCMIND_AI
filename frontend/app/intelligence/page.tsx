"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { planFeatureMessage } from "../../lib/billing";
import {
  type ClauseComparison,
  type ClauseItem,
  type ClauseReport,
  type DiffOp,
  EXPORT_FORMATS,
  type ExportFormat,
  exportFilename,
  exportPath,
  pageLabel,
  SEVERITY_LABEL,
  SEVERITY_ORDER,
  type SeverityFilter,
  type SeveritySummary,
  severityTone,
  splitDiff,
  STATUS_LABEL,
  visibleClauses,
} from "../../lib/compare";
import { useWorkspace } from "../../lib/workspace";

type DocRow = { id: string; filename: string; category: string | null; status: string | null };
type Project = { id: string; name: string };

type ConflictSource = { document?: string; page?: number; text?: string };
type ConflictItem = {
  kind?: string;
  topic?: string;
  description?: string;
  sources?: ConflictSource[];
};
type FieldComparison = {
  field: string;
  status?: string;
  severity?: "alta" | "media" | "baja" | null;
  values: unknown;
};

type CompareResult = {
  field_comparisons?: FieldComparison[];
  divergences?: FieldComparison[];
  conflicts?: ConflictItem[];
  contradictions?: ConflictItem[];
  clause_comparison?: ClauseReport;
  severity_summary?: SeveritySummary;
  summary?:
    | string
    | {
        documents_compared?: number;
        fields_compared?: number;
        differences_found?: number;
        conflicts_found?: number;
        clause_differences_found?: number;
        high_severity_found?: number;
      };
};

const diffBox = {
  margin: "4px 0 0",
  fontSize: 13,
  lineHeight: 1.5,
  whiteSpace: "pre-wrap" as const,
  overflowWrap: "anywhere" as const,
  background: "var(--surface-subtle)",
  borderRadius: 6,
  padding: "8px 10px",
};

function DiffText({ ops, side }: { ops: DiffOp[]; side: "before" | "after" }) {
  const parts = side === "before" ? splitDiff(ops).before : splitDiff(ops).after;
  return (
    <p style={diffBox}>
      {parts.map((op, idx) => {
        if (op.op === "delete") {
          return (
            <del key={idx} style={{ background: "var(--danger-bg)", color: "var(--danger)" }}>
              {op.text}{" "}
            </del>
          );
        }
        if (op.op === "insert") {
          return (
            <ins key={idx} style={{ background: "var(--ok-bg)", color: "var(--ok)", textDecoration: "underline" }}>
              {op.text}{" "}
            </ins>
          );
        }
        return <span key={idx}>{op.text} </span>;
      })}
    </p>
  );
}

function ClauseCard({ item, comparison }: { item: ClauseItem; comparison: ClauseComparison }) {
  const modified = item.status === "modificada" && item.word_diff.length > 0;
  return (
    <li style={{ display: "block", padding: "12px 0", borderTop: "1px solid var(--border-subtle)" }}>
      <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
        {item.severity && (
          <Badge tone={severityTone(item.severity)}>Severidad {SEVERITY_LABEL[item.severity].toLowerCase()}</Badge>
        )}
        <Badge tone="accent">{STATUS_LABEL[item.status]}</Badge>
        <strong style={{ fontSize: 14 }}>{item.label}</strong>
      </div>
      {item.reasons.length > 0 && (
        <ul style={{ margin: "6px 0 0 18px", fontSize: 13 }}>
          {item.reasons.map((reason, idx) => (
            <li key={idx}>{reason}</li>
          ))}
        </ul>
      )}
      <div className="grid-2" style={{ marginTop: 8 }}>
        <div>
          <span style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
            {comparison.base_filename} · {pageLabel(item.base)}
          </span>
          {item.base ? (
            modified ? (
              <DiffText ops={item.word_diff} side="before" />
            ) : (
              <p style={diffBox}>{item.base.text}</p>
            )
          ) : (
            <p style={{ ...diffBox, color: "var(--ink-tertiary)" }}>No existe en el documento base.</p>
          )}
        </div>
        <div>
          <span style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
            {comparison.filename} · {pageLabel(item.compared)}
          </span>
          {item.compared ? (
            modified ? (
              <DiffText ops={item.word_diff} side="after" />
            ) : (
              <p style={diffBox}>{item.compared.text}</p>
            )
          ) : (
            <p style={{ ...diffBox, color: "var(--ink-tertiary)" }}>No existe en el documento comparado.</p>
          )}
        </div>
      </div>
      {(item.base?.text_truncated || item.compared?.text_truncated) && (
        <p style={{ fontSize: 12, color: "var(--ink-tertiary)", marginTop: 4 }}>
          Texto recortado por largo; el informe DOCX/PDF indica la página completa.
        </p>
      )}
    </li>
  );
}

export default function IntelligencePage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [docs, setDocs] = useState<DocRow[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [summaryProjectId, setSummaryProjectId] = useState("");
  const [projectSummary, setProjectSummary] = useState("");
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [topic, setTopic] = useState("");
  const [result, setResult] = useState<CompareResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [compared, setCompared] = useState<{ ids: string[]; topic: string } | null>(null);
  const [severityFilter, setSeverityFilter] = useState<SeverityFilter>("todas");
  const [downloading, setDownloading] = useState<ExportFormat | null>(null);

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
    const [dRes, pRes] = await Promise.all([
      api(`/api/v1/documents?organization_id=${orgId}`),
      api(`/api/v1/projects?organization_id=${orgId}`),
    ]);
    if (dRes.ok) setDocs((await dRes.json()) as DocRow[]);
    if (pRes.ok) {
      const pList = (await pRes.json()) as Project[];
      setProjects(pList);
      if (pList.length > 0) {
        setSummaryProjectId((prev) => (prev && pList.some((p) => p.id === prev) ? prev : pList[0].id));
      }
    }
  }, [orgId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  function toggleDoc(id: string) {
    setSelectedIds((prev) => {
      if (prev.includes(id)) return prev.filter((item) => item !== id);
      if (prev.length >= 5) return prev;
      return [...prev, id];
    });
  }

  async function runCompare(e: FormEvent) {
    e.preventDefault();
    if (!orgId || selectedIds.length < 2) return;
    setError(null);
    setBusy(true);
    const ids = [...selectedIds];
    const trimmedTopic = topic.trim();
    try {
      const res = await api(`/api/v1/documents/compare?organization_id=${orgId}`, {
        method: "POST",
        body: JSON.stringify({ document_ids: ids, topic: trimmedTopic }),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: string };
        setError(
          planFeatureMessage(body.detail, "la comparación de documentos") ??
            (body.detail || "No se pudo ejecutar la comparación."),
        );
        return;
      }
      setResult((await res.json()) as CompareResult);
      setCompared({ ids, topic: trimmedTopic });
    } finally {
      setBusy(false);
    }
  }

  // Downloads the report of the comparison on screen (same documents and topic) from the real endpoint.
  async function downloadReport(format: ExportFormat) {
    if (!orgId || !compared) return;
    setError(null);
    setDownloading(format);
    try {
      const res = await api(exportPath(orgId, format), {
        method: "POST",
        body: JSON.stringify({ document_ids: compared.ids, topic: compared.topic }),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: string };
        setError(
          planFeatureMessage(body.detail, "la comparación de documentos") ??
            (body.detail || `No se pudo generar el informe ${format.toUpperCase()}.`),
        );
        return;
      }
      const url = URL.createObjectURL(await res.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = exportFilename(format);
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch {
      setError(`No se pudo descargar el informe ${format.toUpperCase()}.`);
    } finally {
      setDownloading(null);
    }
  }

  async function summarizeProject() {
    if (!orgId || !summaryProjectId) return;
    setError(null);
    const res = await api(
      `/api/v1/projects/${summaryProjectId}/summarize?organization_id=${orgId}`,
      { method: "POST", body: JSON.stringify({ max_sentences: 6 }) },
    );
    if (!res.ok) {
      setError("No se pudo generar el resumen del proyecto.");
      return;
    }
    const data = (await res.json()) as { summary?: string; documents_included?: number };
    const prefix =
      typeof data.documents_included === "number"
        ? `Basado en ${data.documents_included} documento(s):\n`
        : "";
    setProjectSummary(data.summary ? `${prefix}${data.summary}` : "Sin contenido procesado suficiente.");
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

  return (
    <AppShell current="intelligence" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Inteligencia documental"
        title="Comparación y detección de contradicciones"
        description="Selecciona entre 2 y 5 documentos para contrastar montos, fechas de vigencia, cláusulas divergentes y diferencias de entidades."
      />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}

      <div className="stack">
        <div className="grid-2">
          <section className="panel stack">
            <div className="section-head">
              <h2>Seleccionar documentos (2 a 5)</h2>
              <Badge tone="accent">{selectedIds.length} seleccionados</Badge>
            </div>

            {docs.length < 2 ? (
              <EmptyState
                title="Se necesitan al menos 2 documentos"
                description="Carga dos o más documentos procesados en la biblioteca para compararlos."
                action={
                  <Link href="/documents" className="btn btn-secondary">
                    Ir a documentos
                  </Link>
                }
              />
            ) : (
              <form onSubmit={runCompare}>
                <div style={{ maxHeight: 320, overflowY: "auto", display: "grid", gap: 6 }}>
                  {docs.map((d) => (
                    <label key={d.id} className="inline-check">
                      <input
                        type="checkbox"
                        checked={selectedIds.includes(d.id)}
                        onChange={() => toggleDoc(d.id)}
                      />
                      <span>{d.filename}</span>
                    </label>
                  ))}
                </div>

                <label>
                  Foco o cláusula a contrastar (opcional)
                  <input
                    type="text"
                    value={topic}
                    onChange={(e) => setTopic(e.target.value)}
                    placeholder="Ej. plazo de pago, multa por atraso, vigencia"
                  />
                </label>

                <button type="submit" disabled={busy || selectedIds.length < 2}>
                  {busy ? "Comparando..." : "Comparar seleccionados"}
                </button>
              </form>
            )}
          </section>

          <section className="panel stack">
            <h2>Resultado de comparación ({selectedIds.length} documentos)</h2>
            {!result ? (
              <EmptyState
                title="Sin comparación ejecutada"
                description="Marca al menos dos documentos y presiona Comparar seleccionados."
              />
            ) : (
              <div className="stack">
                {result.summary && (
                  <div className="page-card">
                    <strong>Síntesis comparativa</strong>
                    {typeof result.summary === "string" ? (
                      <pre>{result.summary}</pre>
                    ) : (
                      <p style={{ marginTop: 6, fontSize: 13 }}>
                        Documentos comparados: {result.summary.documents_compared ?? 0} · Campos comparados:{" "}
                        {result.summary.fields_compared ?? 0} · Diferencias: {result.summary.differences_found ?? 0} ·
                        Conflictos: {result.summary.conflicts_found ?? 0}
                        {typeof result.summary.clause_differences_found === "number" &&
                          ` · Diferencias por cláusula: ${result.summary.clause_differences_found}`}
                      </p>
                    )}
                    {result.severity_summary && (
                      <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 8 }}>
                        {SEVERITY_ORDER.map((sev) => (
                          <Badge key={sev} tone={severityTone(sev)}>
                            {SEVERITY_LABEL[sev]}: {result.severity_summary?.[sev] ?? 0}
                          </Badge>
                        ))}
                      </div>
                    )}
                    <div className="toolbar" style={{ marginTop: 10 }}>
                      {EXPORT_FORMATS.map(({ format, label }) => (
                        <button
                          key={format}
                          type="button"
                          className="btn-secondary"
                          disabled={downloading !== null || !compared}
                          onClick={() => void downloadReport(format)}
                        >
                          {downloading === format ? "Generando..." : label}
                        </button>
                      ))}
                    </div>
                  </div>
                )}

                <div>
                  <h3 style={{ fontSize: 14, marginBottom: 8 }}>Contradicciones detectadas</h3>
                  {(() => {
                    const conflictList = result.conflicts ?? result.contradictions ?? [];
                    if (conflictList.length === 0) {
                      return (
                        <p style={{ fontSize: 13, color: "var(--ink-tertiary)" }}>
                          No se detectaron contradicciones textuales o numéricas directas.
                        </p>
                      );
                    }
                    return (
                      <ul className="clean-list">
                        {conflictList.map((c, idx) => (
                          <li key={idx}>
                            <span>
                              <strong>{c.topic || c.kind || "Discrepancia"}</strong>:{" "}
                              {c.description ||
                                (c.sources && c.sources.length >= 2
                                  ? `${c.sources[0].document ?? "Doc 1"} (p.${c.sources[0].page ?? 1}) vs ${c.sources[1].document ?? "Doc 2"} (p.${c.sources[1].page ?? 1})`
                                  : JSON.stringify(c.sources ?? []))}
                            </span>
                            <Badge tone="warn">Contradicción</Badge>
                          </li>
                        ))}
                      </ul>
                    );
                  })()}
                </div>

                <div>
                  <h3 style={{ fontSize: 14, marginBottom: 8 }}>Diferencias por campo extraído</h3>
                  {(() => {
                    const compList = result.field_comparisons ?? result.divergences ?? [];
                    if (compList.length === 0) {
                      return (
                        <p style={{ fontSize: 13, color: "var(--ink-tertiary)" }}>
                          Sin divergencias entre campos extraídos comparables.
                        </p>
                      );
                    }
                    return (
                      <ul className="clean-list">
                        {compList.map((div, idx) => (
                          <li key={idx}>
                            <div>
                              <strong>{div.field}</strong>{" "}
                              {div.status && <Badge>{div.status}</Badge>}{" "}
                              {div.severity && (
                                <Badge tone={severityTone(div.severity)}>{SEVERITY_LABEL[div.severity]}</Badge>
                              )}
                              <div style={{ fontSize: 12, color: "var(--ink-tertiary)", marginTop: 2 }}>
                                {Array.isArray(div.values)
                                  ? div.values
                                      .map((v: { filename?: string; value?: unknown }) =>
                                        `${v.filename ?? "doc"}: ${v.value ?? "—"}`,
                                      )
                                      .join(" · ")
                                  : JSON.stringify(div.values)}
                              </div>
                            </div>
                          </li>
                        ))}
                      </ul>
                    );
                  })()}
                </div>
              </div>
            )}
          </section>
        </div>

        {result?.clause_comparison && result.clause_comparison.comparisons.length > 0 && (
          <section className="panel stack" aria-labelledby="clause-diff-title">
            <div className="section-head">
              <h2 id="clause-diff-title">Diferencias por cláusula</h2>
              <select
                aria-label="Filtrar por severidad"
                value={severityFilter}
                onChange={(e) => setSeverityFilter(e.target.value as SeverityFilter)}
                style={{ maxWidth: 220 }}
              >
                <option value="todas">Todas las severidades</option>
                {SEVERITY_ORDER.map((sev) => (
                  <option key={sev} value={sev}>
                    Severidad {SEVERITY_LABEL[sev].toLowerCase()}
                  </option>
                ))}
              </select>
            </div>
            {result.clause_comparison.comparisons.map((comparison) => {
              const items = visibleClauses(comparison.clauses, severityFilter);
              return (
                <div key={comparison.document_id} className="stack">
                  <h3 style={{ fontSize: 14 }}>
                    {comparison.base_filename} (base) frente a {comparison.filename}
                  </h3>
                  <p style={{ fontSize: 13, color: "var(--ink-tertiary)" }}>
                    Iguales: {comparison.summary.by_status.igual} · Modificadas:{" "}
                    {comparison.summary.by_status.modificada} · Agregadas: {comparison.summary.by_status.agregada} ·
                    Eliminadas: {comparison.summary.by_status.eliminada}
                  </p>
                  {comparison.alignment?.truncated && (
                    <p role="status" style={{ fontSize: 13, color: "var(--ink-tertiary)" }}>
                      {comparison.alignment.note ??
                        "Los documentos son demasiado extensos para alinear todas sus cláusulas en una consulta."}
                    </p>
                  )}
                  {items.length === 0 ? (
                    <p style={{ fontSize: 13, color: "var(--ink-tertiary)" }}>
                      Sin diferencias por cláusula para este filtro.
                    </p>
                  ) : (
                    <ul style={{ listStyle: "none", margin: 0, padding: 0 }}>
                      {items.map((item, idx) => (
                        <ClauseCard key={idx} item={item} comparison={comparison} />
                      ))}
                    </ul>
                  )}
                </div>
              );
            })}
          </section>
        )}

        <section className="panel stack">
          <div className="section-head">
            <h2>Resumen consolidado por proyecto</h2>
          </div>
          <div className="toolbar">
            <select
              aria-label="Proyecto a resumir"
              value={summaryProjectId}
              onChange={(e) => setSummaryProjectId(e.target.value)}
              style={{ maxWidth: 340 }}
            >
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
            <button type="button" onClick={() => void summarizeProject()} disabled={!summaryProjectId}>
              Resumir proyecto
            </button>
          </div>
          {projectSummary && (
            <div className="page-card">
              <pre style={{ marginTop: 0 }}>{projectSummary}</pre>
            </div>
          )}
        </section>
      </div>
    </AppShell>
  );
}
