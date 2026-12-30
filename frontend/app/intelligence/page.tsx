"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import AppShell from "../../components/AppShell";
import PaperIcon from "../../components/PaperIcon";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import {
  type ClauseComparison,
  type ClauseItem,
  type ClauseReport,
  clauseReasons,
  type ClauseSide,
  compareErrorMessage,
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
  wordsApart,
} from "../../lib/compare";
import { count, fieldLabel, toShown } from "../../lib/fieldLabels";
import { translateStatus } from "../../lib/format";
import { contradictionKindLabel } from "../../lib/multidoc";
import { useWorkspace } from "../../lib/workspace";
import "./intelligence.css";

type DocRow = { id: string; filename: string; category: string | null; status: string | null };
type Project = { id: string; name: string };

type ConflictSource = { document_id?: string; document?: string; page?: number; text?: string };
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

const MAX_DOCS = 5;
const FORMAT_NAME: Record<ExportFormat, string> = { docx: "Word", pdf: "PDF" };
const AND = new Intl.ListFormat("es-CL", { type: "conjunction" });

const pageHref = (documentId: string, page: number) => `/documents/${encodeURIComponent(documentId)}?page=${page}`;

function shownValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "";
  return typeof value === "object" ? JSON.stringify(value) : toShown(String(value));
}

function valuesOf(values: unknown): Array<{ document_id?: string; filename?: string; value?: unknown }> {
  return Array.isArray(values) ? values : [];
}

/** One document's side of a clause, on its own sheet; the words the other one does not have are highlighted. */
function ClauseSheet({
  item,
  side,
  documentId,
  filename,
  which,
}: {
  item: ClauseItem;
  side: ClauseSide | null;
  documentId: string;
  filename: string;
  which: "before" | "after";
}) {
  const modified = item.status === "modificada" && item.word_diff.length > 0;
  return (
    <div className="intelligence-sheet">
      <div className="intelligence-sheet-head">
        <span>
          <span className="printed">{filename}</span>
          {which === "before" && ", la base"}
        </span>
        {side && (
          <Link href={pageHref(documentId, side.page)} className="back-link">
            {pageLabel(side)}
          </Link>
        )}
      </div>
      {side ? (
        <p className="intelligence-text">
          {modified
            ? splitDiff(item.word_diff)[which].map((op, idx) => {
                const Word = op.op === "delete" ? "del" : op.op === "insert" ? "ins" : "span";
                return (
                  <span key={idx}>
                    <Word>{op.text}</Word>{" "}
                  </span>
                );
              })
            : side.text}
        </p>
      ) : (
        <p>
          <mark>Esta cláusula no está en este documento.</mark>
        </p>
      )}
      {side?.text_truncated && (
        <p className="quiet">El texto sigue: aquí se muestra solo la primera parte. Ábrelo en su página para leerlo entero.</p>
      )}
    </div>
  );
}

function ClausePair({ item, comparison, nested }: { item: ClauseItem; comparison: ClauseComparison; nested: boolean }) {
  const Title = nested ? "h5" : "h4";
  const reasons = clauseReasons(item);
  const severity = item.severity ? SEVERITY_LABEL[item.severity].toLowerCase() : "";
  const highlighted = severityTone(item.severity) === "warn";
  return (
    <li>
      <div className="intelligence-clause-head">
        <Title>{item.label}</Title>
        {highlighted && <Badge tone="warn">Severidad {severity}</Badge>}
        <span className="quiet">
          {STATUS_LABEL[item.status]}
          {severity && !highlighted ? `, severidad ${severity}` : ""}
        </span>
      </div>
      {reasons.map((reason, idx) => (
        <p key={idx}>{reason}</p>
      ))}
      <div className="intelligence-pair">
        <ClauseSheet
          item={item}
          side={item.base}
          documentId={comparison.base_document_id}
          filename={comparison.base_filename}
          which="before"
        />
        <ClauseSheet
          item={item}
          side={item.compared}
          documentId={comparison.document_id}
          filename={comparison.filename}
          which="after"
        />
      </div>
    </li>
  );
}

/** The fields that do not match, one column per document; the ones that do, folded below. */
function FieldDifferences({ fields }: { fields: FieldComparison[] }) {
  const same = fields.filter((f) => f.status === "identical");
  const different = fields.filter((f) => f.status !== "identical");
  const columns = valuesOf(different[0]?.values);
  return (
    <>
      {different.length === 0 ? (
        <p>
          {same.length > 0
            ? "Los datos que sacamos de cada documento coinciden."
            : "Todavía no hay datos sacados de estos documentos para comparar."}
        </p>
      ) : (
        <div className="table-wrap intelligence-fields" role="region" aria-label="Datos que no coinciden" tabIndex={0}>
          <table role="table">
            <thead role="rowgroup">
              <tr role="row">
                <th role="columnheader" scope="col">
                  Dato
                </th>
                {columns.map((v, idx) => (
                  <th key={v.document_id ?? idx} role="columnheader" scope="col">
                    {v.filename ?? `Documento ${idx + 1}`}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody role="rowgroup">
              {different.map((f) => (
                <tr key={f.field} role="row">
                  <th role="rowheader" scope="row">
                    {fieldLabel(f.field)}
                    {f.severity && <div className="quiet">Severidad {SEVERITY_LABEL[f.severity].toLowerCase()}</div>}
                  </th>
                  {valuesOf(f.values).map((v, idx) => {
                    const text = shownValue(v.value);
                    return (
                      <td key={v.document_id ?? idx} role="cell" className="printed">
                        <span className="intelligence-cell-doc" aria-hidden="true">
                          {v.filename}
                        </span>
                        {!text ? (
                          <span className="quiet">No aparece</span>
                        ) : f.status === "different" ? (
                          <mark>{text}</mark>
                        ) : (
                          text
                        )}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {same.length > 0 && different.length > 0 && (
        <details className="more-filters">
          <summary>{same.length === 1 ? "Ver el dato que coincide" : `Ver los ${same.length} datos que coinciden`}</summary>
          <ul className="clean-list intelligence-folded">
            {same.map((f) => (
              <li key={f.field}>
                <span>{fieldLabel(f.field)}</span>
                <span className="printed">
                  {valuesOf(f.values).map((v) => shownValue(v.value)).find(Boolean) ?? "No aparece en ninguno"}
                </span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </>
  );
}

function Contradiction({ item }: { item: ConflictItem }) {
  const known = item.kind === "value_mismatch" || item.kind === "negation";
  const title = item.topic || (known ? contradictionKindLabel(item.kind as string) : item.kind) || "No dicen lo mismo";
  return (
    <li>
      <div className="intelligence-clause-head">
        <h4>{title}</h4>
      </div>
      {item.description && <p>{item.description}</p>}
      {item.sources && item.sources.length > 0 && (
        <div className="intelligence-pair">
          {item.sources.map((source, idx) => (
            <div key={idx} className="intelligence-sheet">
              <div className="intelligence-sheet-head">
                <span className="printed">{source.document ?? `Documento ${idx + 1}`}</span>
                {source.document_id ? (
                  <Link href={pageHref(source.document_id, source.page ?? 1)} className="back-link">
                    Página {source.page ?? 1}
                  </Link>
                ) : (
                  <span>Página {source.page ?? 1}</span>
                )}
              </div>
              {source.text && (
                <p className="intelligence-text">
                  {wordsApart(source.text, item.sources?.[idx === 0 ? 1 : 0]?.text ?? source.text).map((run, n) => (
                    <span key={n}>{run.other ? <mark>{run.text}</mark> : run.text} </span>
                  ))}
                </p>
              )}
            </div>
          ))}
        </div>
      )}
    </li>
  );
}

export default function IntelligencePage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [docs, setDocs] = useState<DocRow[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [docFilter, setDocFilter] = useState("");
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
  const resultTitle = useRef<HTMLHeadingElement>(null);

  // The form folds once there is something to read: take the reader to it.
  useEffect(() => {
    if (compared) resultTitle.current?.focus();
  }, [compared]);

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
    else setError("No se pudieron cargar tus documentos. Recarga la página.");
    setLoaded(true);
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
      if (prev.length >= MAX_DOCS) return prev;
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
        const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
        setError(compareErrorMessage(body.detail, "No se pudieron comparar los documentos."));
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
        const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
        setError(compareErrorMessage(body.detail, `No se pudo preparar el informe en ${FORMAT_NAME[format]}.`));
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
      setError(`No se pudo descargar el informe en ${FORMAT_NAME[format]}.`);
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
      setError("No se pudo resumir el proyecto. Prueba de nuevo en un momento.");
      return;
    }
    const data = (await res.json()) as { summary?: string; documents_included?: number };
    const prefix =
      typeof data.documents_included === "number"
        ? `Según ${count(data.documents_included, "documento", "documentos")}:\n\n`
        : "";
    setProjectSummary(data.summary ? `${prefix}${data.summary}` : "Los documentos de este proyecto todavía no tienen texto suficiente para resumir.");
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

  const folded = (text: string) => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  // What is ticked stays in sight even if the search no longer matches it.
  const listed = docs.filter((d) => selectedIds.includes(d.id) || folded(d.filename).includes(folded(docFilter.trim())));

  const form = (
    <form onSubmit={runCompare} className="intelligence-form">
      <fieldset>
        <legend>¿Qué documentos comparamos?</legend>
        <p>
          Marca de 2 a {MAX_DOCS}. El primero que marques es la base: los demás se comparan contra ese.
        </p>
        {docs.length > 8 && (
          <input
            type="search"
            aria-label="Buscar un documento"
            placeholder="Buscar por nombre"
            value={docFilter}
            onChange={(e) => setDocFilter(e.target.value)}
          />
        )}
        <ul className="clean-list intelligence-docs">
          {listed.map((d) => {
            const checked = selectedIds.includes(d.id);
            return (
              <li key={d.id}>
                <label className="inline-check">
                  <input
                    type="checkbox"
                    checked={checked}
                    disabled={!checked && selectedIds.length >= MAX_DOCS}
                    onChange={() => toggleDoc(d.id)}
                  />
                  <PaperIcon category={d.category} />
                  <span>
                    {d.filename}
                    {(d.status || "").toUpperCase() !== "COMPLETED" && (
                      <span className="quiet"> {translateStatus(d.status).toLowerCase()}</span>
                    )}
                    {selectedIds[0] === d.id && <span className="intelligence-base">Base</span>}
                  </span>
                </label>
              </li>
            );
          })}
        </ul>
        {listed.length === 0 && <p className="quiet">Ningún documento se llama así.</p>}
        {selectedIds.length >= MAX_DOCS && <p className="quiet">Ya marcaste {MAX_DOCS}, que es el máximo.</p>}
      </fieldset>
      <div className="intelligence-go">
        <label>
          Tema que te interesa (opcional)
          <input
            type="text"
            value={topic}
            maxLength={200}
            onChange={(e) => setTopic(e.target.value)}
            placeholder="Plazo de pago, multa por atraso, vigencia"
          />
        </label>
        <button type="submit" disabled={busy || selectedIds.length < 2}>
          {busy ? "Comparando" : "Comparar"}
        </button>
      </div>
    </form>
  );

  const comparisons = result?.clause_comparison?.comparisons ?? [];
  const conflicts = result?.conflicts ?? result?.contradictions ?? [];
  const fields = result?.field_comparisons ?? result?.divergences ?? [];
  const clauseDifferences = comparisons.reduce(
    (total, c) => total + c.summary.by_status.modificada + c.summary.by_status.agregada + c.summary.by_status.eliminada,
    0,
  );
  const fieldDifferences = fields.filter((f) => f.status !== "identical").length;
  const found = [
    clauseDifferences ? count(clauseDifferences, "cláusula distinta", "cláusulas distintas") : "",
    fieldDifferences ? count(fieldDifferences, "dato que no coincide", "datos que no coinciden") : "",
    conflicts.length ? count(conflicts.length, "posible contradicción", "posibles contradicciones") : "",
  ].filter(Boolean);
  const severity = result?.severity_summary;
  const rules = result?.clause_comparison?.severity_rules;

  return (
    <AppShell current="intelligence" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader title="Comparar" />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}

      <div className="stack">
        {!loaded ? (
          <p role="status">Buscando tus documentos.</p>
        ) : docs.length < 2 ? (
          <EmptyState
            title="Para comparar hacen falta dos documentos"
            description="Sube el contrato y su versión anterior, o dos ofertas parecidas. Cuando se lean, vuelve aquí y márcalos."
            action={
              <Link href="/documents" className="btn">
                Subir documentos
              </Link>
            }
          />
        ) : result && compared ? (
          <details className="more-filters intelligence-again" key={`${compared.ids.join()} ${compared.topic}`}>
            <summary>Comparar otros documentos</summary>
            {form}
          </details>
        ) : (
          form
        )}

        {result && (
          <section className="stack" aria-labelledby="result-title">
            <div className="section-head">
              <h2 id="result-title" ref={resultTitle} tabIndex={-1} className="intelligence-result">
                {count(compared?.ids.length ?? 0, "documento comparado", "documentos comparados")}
              </h2>
              <div className="toolbar">
                {EXPORT_FORMATS.map(({ format, label }) => (
                  <button
                    key={format}
                    type="button"
                    className="btn-secondary"
                    disabled={downloading !== null || !compared}
                    onClick={() => void downloadReport(format)}
                  >
                    {downloading === format ? "Preparando" : label}
                  </button>
                ))}
              </div>
            </div>
            {typeof result.summary === "string" ? (
              <p className="intelligence-lead">{result.summary}</p>
            ) : (
              <p className="intelligence-lead">
                {found.length > 0 ? `Encontramos ${AND.format(found)}.` : "No encontramos diferencias."}
                {severity &&
                  found.length > 0 &&
                  ` Por severidad: ${SEVERITY_ORDER.map((s) => `${severity[s] ?? 0} ${SEVERITY_LABEL[s].toLowerCase()}`).join(", ")}.`}
              </p>
            )}
            {rules && (
              <details className="more-filters">
                <summary>Cómo se decide la severidad</summary>
                <ul className="clean-list intelligence-folded">
                  {SEVERITY_ORDER.map((s) => (
                    <li key={s}>
                      <span>
                        <strong>{SEVERITY_LABEL[s]}.</strong> {rules[s]}
                      </span>
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </section>
        )}

        {comparisons.length > 0 && (
          <section className="panel stack" aria-labelledby="clause-diff-title">
            <div className="section-head">
              <h3 id="clause-diff-title" className="intelligence-title">Diferencias por cláusula</h3>
              <select
                className="intelligence-filter"
                aria-label="Filtrar por severidad"
                value={severityFilter}
                onChange={(e) => setSeverityFilter(e.target.value as SeverityFilter)}
              >
                <option value="todas">Todas</option>
                {SEVERITY_ORDER.map((sev) => (
                  <option key={sev} value={sev}>
                    Solo severidad {SEVERITY_LABEL[sev].toLowerCase()}
                  </option>
                ))}
              </select>
            </div>
            {comparisons.map((comparison) => {
              const items = visibleClauses(comparison.clauses, severityFilter);
              const by = comparison.summary.by_status;
              const total = by.igual + by.modificada + by.agregada + by.eliminada;
              return (
                <div key={comparison.document_id} className="stack">
                  {comparisons.length > 1 && (
                    <h4>
                      {comparison.filename} frente a {comparison.base_filename}
                    </h4>
                  )}
                  <p>
                    {total === 0
                      ? "Estos documentos no tienen texto leído para comparar."
                      : `${AND.format(
                          [
                            by.modificada ? count(by.modificada, "modificada", "modificadas") : "",
                            by.agregada ? count(by.agregada, "agregada", "agregadas") : "",
                            by.eliminada ? count(by.eliminada, "eliminada", "eliminadas") : "",
                            count(by.igual, "igual", "iguales"),
                          ].filter(Boolean),
                        )}.`}
                  </p>
                  {comparison.alignment?.truncated && (
                    <AlertBanner tone="warn">
                      {comparison.alignment.note ??
                        "Los documentos son demasiado extensos para alinear todas sus cláusulas en una consulta."}
                    </AlertBanner>
                  )}
                  {items.length === 0 ? (
                    total > 0 && (
                      <p>
                        {severityFilter === "todas"
                          ? "No hay diferencias entre las cláusulas."
                          : "No hay cláusulas con esa severidad."}
                      </p>
                    )
                  ) : (
                    <ul className="intelligence-clauses">
                      {items.map((item, idx) => (
                        <ClausePair key={idx} item={item} comparison={comparison} nested={comparisons.length > 1} />
                      ))}
                    </ul>
                  )}
                </div>
              );
            })}
          </section>
        )}

        {result && (
          <section className="panel stack" aria-labelledby="conflicts-title">
            <h3 id="conflicts-title" className="intelligence-title">Frases que se contradicen</h3>
            {conflicts.length === 0 ? (
              <p>No encontramos frases con fechas o cifras distintas, ni una que afirme lo que otra niega.</p>
            ) : (
              <>
                <p>Se buscan por fechas, cifras y negaciones, no por el sentido: lee las dos antes de darlas por contradictorias.</p>
                <ul className="intelligence-clauses">
                  {conflicts.map((c, idx) => (
                    <Contradiction key={idx} item={c} />
                  ))}
                </ul>
              </>
            )}
          </section>
        )}

        {result && (
          <section className="panel stack" aria-labelledby="fields-title">
            <h3 id="fields-title" className="intelligence-title">{fieldDifferences > 0 ? "Datos que no coinciden" : "Datos de cada documento"}</h3>
            <FieldDifferences fields={fields} />
          </section>
        )}

        {projects.length > 0 && (
          <details className="panel more-filters">
            <summary>Resumir un proyecto completo</summary>
            <div className="intelligence-summary-form">
              <label>
                Proyecto
                <select
                  aria-label="Proyecto a resumir"
                  value={summaryProjectId}
                  onChange={(e) => setSummaryProjectId(e.target.value)}
                >
                  {projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </label>
              <button
                type="button"
                className="btn-secondary"
                onClick={() => void summarizeProject()}
                disabled={!summaryProjectId}
              >
                Resumir proyecto
              </button>
            </div>
            {projectSummary && <pre className="intelligence-summary">{projectSummary}</pre>}
          </details>
        )}
      </div>
    </AppShell>
  );
}
