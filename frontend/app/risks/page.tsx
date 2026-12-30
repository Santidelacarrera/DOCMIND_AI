"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { count } from "../../lib/fieldLabels";
import { translateStatus } from "../../lib/format";
import {
  SEVERITY_LABELS,
  SEVERITY_ORDER,
  groupBySeverity,
  loadCriteria,
  riskErrorMessage,
  riskPath,
  saveCriteria,
  splitAtMatch,
  type RiskCatalog,
  type RiskFinding,
  type RiskReport,
  type RiskSeverity,
} from "../../lib/risks";
import { useWorkspace } from "../../lib/workspace";
import "./risks.css";

type DocRow = { id: string; filename: string; category: string | null; status: string | null };

const GROUP_TITLE: Record<RiskSeverity, string> = {
  alta: "Para mirar primero",
  media: "Conviene leerlas",
  baja: "Por si acaso",
};

const isContract = (d: DocRow) => d.category === "contract";

function optionLabel(d: DocRow): string {
  return (d.status || "").toUpperCase() === "COMPLETED"
    ? d.filename
    : `${d.filename} (${translateStatus(d.status).toLowerCase()})`;
}

/** The clause as it is written, on its sheet, and next to it what to think about. */
function Finding({ finding, documentId }: { finding: RiskFinding; documentId: string }) {
  // A contradiction is two whole clauses: there is no single phrase to highlight.
  const single = finding.evidence.length === 1;
  return (
    <li className="risks-finding">
      <div className="risks-quotes">
        {finding.evidence.map((ev) => {
          const { before, hit, after } = single
            ? splitAtMatch(ev, finding.match)
            : { before: ev.text, hit: "", after: "" };
          return (
            <blockquote key={`${ev.page}-${ev.start}`} className="risks-sheet">
              <p>
                {before}
                {hit && <mark>{hit}</mark>}
                {after}
              </p>
              <Link href={`/documents/${encodeURIComponent(documentId)}?page=${ev.page}`} className="back-link">
                Ver en la página {ev.page}
              </Link>
            </blockquote>
          );
        })}
      </div>
      <div className="risks-note">
        <h4>{finding.category_label}</h4>
        <p>
          <strong>{finding.severity_reason}.</strong> {finding.explanation}
        </p>
        <p>Recomendación: {finding.recommendation}</p>
      </div>
    </li>
  );
}

export default function RisksPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [docs, setDocs] = useState<DocRow[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [catalog, setCatalog] = useState<RiskCatalog | null>(null);
  const [documentId, setDocumentId] = useState("");
  const [categories, setCategories] = useState<string[]>([]);
  const [minSeverity, setMinSeverity] = useState<RiskSeverity>("baja");
  const [report, setReport] = useState<RiskReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [downloading, setDownloading] = useState("");
  const [error, setError] = useState<string | null>(null);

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
    setReport(null);
    const [dRes, cRes] = await Promise.all([
      api(`/api/v1/documents?organization_id=${encodeURIComponent(orgId)}`),
      api(`/api/v1/contract-risks/categories?organization_id=${encodeURIComponent(orgId)}`),
    ]);
    if (dRes.ok) {
      const list = (await dRes.json()) as DocRow[];
      setDocs(list);
      setDocumentId((prev) => (prev && list.some((d) => d.id === prev) ? prev : ((list.find(isContract) ?? list[0])?.id ?? "")));
    } else {
      setError("No se pudieron cargar tus documentos. Recarga la página.");
    }
    setLoaded(true);
    if (cRes.ok) {
      const data = (await cRes.json()) as RiskCatalog;
      setCatalog(data);
      const all = data.categories.map((c) => c.id);
      const saved = loadCriteria(orgId, all);
      setCategories(saved?.categories ?? all);
      setMinSeverity(saved?.minSeverity ?? "baja");
    } else {
      setError("No se pudo cargar la lista de cláusulas que se buscan. Recarga la página.");
    }
  }, [orgId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  const allCategories = catalog?.categories.map((c) => c.id) ?? [];

  function toggleCategory(id: string) {
    setCategories((prev) => (prev.includes(id) ? prev.filter((c) => c !== id) : [...prev, id]));
  }

  async function runAnalysis(e: FormEvent) {
    e.preventDefault();
    if (!orgId || !documentId || categories.length === 0) return;
    setError(null);
    setBusy(true);
    const criteria = { categories, minSeverity };
    try {
      const res = await api(riskPath(documentId, orgId, criteria, allCategories));
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
        setReport(null);
        setError(riskErrorMessage(body.detail));
        return;
      }
      saveCriteria(orgId, criteria);
      setReport((await res.json()) as RiskReport);
    } catch {
      setError("No hay conexión con DocuMind. Revisa tu internet y prueba de nuevo.");
    } finally {
      setBusy(false);
    }
  }

  async function download(format: "csv" | "xlsx") {
    if (!orgId || !report) return;
    setError(null);
    setDownloading(format);
    try {
      const criteria = { categories: report.criteria.categories, minSeverity: report.criteria.min_severity };
      const res = await api(riskPath(report.document_id, orgId, criteria, allCategories, format));
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
        setError(riskErrorMessage(body.detail));
        return;
      }
      const url = URL.createObjectURL(await res.blob());
      const a = document.createElement("a");
      a.href = url;
      a.download = `riesgos-contractuales.${format}`;
      a.click();
      URL.revokeObjectURL(url);
    } catch {
      setError("No se pudo descargar el archivo. Prueba de nuevo en un momento.");
    } finally {
      setDownloading("");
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

  const groups = report ? groupBySeverity(report.findings) : null;
  const contracts = docs.filter(isContract);
  const others = docs.filter((d) => !isContract(d));
  const option = (d: DocRow) => (
    <option key={d.id} value={d.id}>
      {optionLabel(d)}
    </option>
  );

  return (
    <AppShell current="risks" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        title="Riesgos"
        description="Busca en un contrato las cláusulas que conviene leer dos veces: multas, renovación automática, garantías, exclusividad, arbitraje y otras."
      />

      {error && (
        <AlertBanner tone="danger" role="alert">
          {error}
        </AlertBanner>
      )}

      <div className="stack">
        {!loaded ? (
          <p role="status">Buscando tus documentos.</p>
        ) : docs.length === 0 ? (
          <EmptyState
            title="Todavía no hay contratos que revisar"
            description="Sube uno en Documentos. Cuando se termine de leer, aparece aquí para elegirlo."
            action={
              <Link href="/documents" className="btn">
                Subir un contrato
              </Link>
            }
          />
        ) : (
          <form onSubmit={runAnalysis} className="risks-form">
            <div className="risks-pick">
              <label>
                Contrato
                <select value={documentId} onChange={(e) => setDocumentId(e.target.value)}>
                  {contracts.length > 0 && others.length > 0 ? (
                    <>
                      <optgroup label="Contratos">{contracts.map(option)}</optgroup>
                      <optgroup label="Otros documentos">{others.map(option)}</optgroup>
                    </>
                  ) : (
                    docs.map(option)
                  )}
                </select>
              </label>
              <button type="submit" disabled={busy || !documentId || categories.length === 0 || !catalog}>
                {busy ? "Leyendo el contrato" : "Buscar riesgos"}
              </button>
            </div>
            {catalog && (
              <details className="more-filters">
                <summary>
                  Qué cláusulas buscar
                  <span className="risks-scope">
                    {categories.length === allCategories.length ? "Todas" : `${categories.length} de ${allCategories.length}`}
                    {minSeverity === "alta" ? ", solo de severidad alta" : minSeverity === "media" ? ", desde severidad media" : ""}
                  </span>
                </summary>
                <fieldset>
                  <legend className="sr-only">Cláusulas que se buscan</legend>
                  <div className="toolbar">
                    <button type="button" className="btn-secondary btn-sm" onClick={() => setCategories(allCategories)}>
                      Marcar todas
                    </button>
                    <button type="button" className="btn-ghost btn-sm" onClick={() => setCategories([])}>
                      Quitar todas
                    </button>
                  </div>
                  <div className="risks-categories">
                    {catalog.categories.map((c) => (
                      <label key={c.id} className="inline-check">
                        <input type="checkbox" checked={categories.includes(c.id)} onChange={() => toggleCategory(c.id)} />
                        <span>{c.label}</span>
                      </label>
                    ))}
                  </div>
                </fieldset>
                <label className="risks-severity">
                  Severidad mínima
                  <select value={minSeverity} onChange={(e) => setMinSeverity(e.target.value as RiskSeverity)}>
                    <option value="baja">Baja: muestra todo</option>
                    <option value="media">Media o alta</option>
                    <option value="alta">Solo alta</option>
                  </select>
                </label>
              </details>
            )}
            {categories.length === 0 && catalog && <p role="status">Marca al menos una cláusula para buscar.</p>}
          </form>
        )}

        <AlertBanner>
          {catalog?.disclaimer ?? "Análisis orientativo; no reemplaza revisión legal"}. Que una cláusula no aparezca aquí no
          significa que el contrato no tenga ese riesgo.
        </AlertBanner>

        {report && groups && (
          <section className="stack risks-result" aria-labelledby="risks-title">
            <div className="section-head">
              <div>
                <h2 id="risks-title">
                  {report.summary.total === 0
                    ? "Ninguna cláusula para mirar"
                    : count(report.summary.total, "cláusula para mirar", "cláusulas para mirar")}
                </h2>
                <p>
                  <Link href={`/documents/${encodeURIComponent(report.document_id)}`}>{report.filename}</Link>,{" "}
                  {count(report.summary.pages_analyzed, "página leída", "páginas leídas")}
                </p>
              </div>
              <div className="toolbar">
                {(["xlsx", "csv"] as const).map((format) => (
                  <button
                    key={format}
                    type="button"
                    className="btn-secondary"
                    disabled={downloading !== ""}
                    onClick={() => void download(format)}
                  >
                    {downloading === format ? "Descargando" : format === "xlsx" ? "Descargar Excel" : "Descargar CSV"}
                  </button>
                ))}
              </div>
            </div>
            {report.summary.truncated && (
              <AlertBanner tone="warn">
                Este documento tiene más cláusulas de las que caben aquí. Marca menos tipos, o solo las de severidad alta,
                para ver el resto.
              </AlertBanner>
            )}
            {report.summary.total === 0 && (
              <p>
                No encontramos cláusulas de riesgo con lo que pediste. Eso no garantiza que el contrato no tenga riesgos.
              </p>
            )}
            {SEVERITY_ORDER.filter((s) => groups[s].length > 0).map((severity) => (
              <section key={severity} className="panel stack" aria-labelledby={`risks-${severity}`}>
                <div className="risks-group">
                  <h3 id={`risks-${severity}`}>{GROUP_TITLE[severity]}</h3>
                  {severity === "alta" ? (
                    <Badge tone="warn">Severidad alta: {groups.alta.length}</Badge>
                  ) : (
                    <span className="quiet">
                      Severidad {SEVERITY_LABELS[severity].toLowerCase()}: {groups[severity].length}
                    </span>
                  )}
                </div>
                <ul className="risks-list">
                  {groups[severity].map((f) => (
                    <Finding key={f.id} finding={f} documentId={report.document_id} />
                  ))}
                </ul>
              </section>
            ))}
          </section>
        )}
      </div>
    </AppShell>
  );
}
