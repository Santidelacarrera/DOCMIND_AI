"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { translateStatus } from "../../lib/format";
import {
  SEVERITY_LABELS,
  SEVERITY_ORDER,
  groupBySeverity,
  loadCriteria,
  riskErrorMessage,
  riskPath,
  saveCriteria,
  type RiskCatalog,
  type RiskReport,
  type RiskSeverity,
} from "../../lib/risks";
import { useWorkspace } from "../../lib/workspace";

type DocRow = { id: string; filename: string; category: string | null; status: string | null };

const SEVERITY_TONE: Record<RiskSeverity, "danger" | "warn" | "neutral"> = {
  alta: "danger",
  media: "warn",
  baja: "neutral",
};

export default function RisksPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [docs, setDocs] = useState<DocRow[]>([]);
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
      setDocumentId((prev) => (prev && list.some((d) => d.id === prev) ? prev : (list[0]?.id ?? "")));
    } else {
      setError("No se pudo cargar la lista de documentos.");
    }
    if (cRes.ok) {
      const data = (await cRes.json()) as RiskCatalog;
      setCatalog(data);
      const all = data.categories.map((c) => c.id);
      const saved = loadCriteria(orgId, all);
      setCategories(saved?.categories ?? all);
      setMinSeverity(saved?.minSeverity ?? "baja");
    } else {
      setError("No se pudieron cargar las categorías de riesgo.");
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
      setError("No se pudo conectar con el servidor.");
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
      setError("No se pudo descargar la exportación.");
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

  return (
    <AppShell current="risks" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Inteligencia documental"
        title="Riesgos contractuales"
        description="Detecta cláusulas de riesgo (multas, renovación automática, garantías, exclusividad, arbitraje y más) con la cita literal y la página donde aparecen."
      />

      <AlertBanner tone="warn">
        {catalog?.disclaimer ?? "Análisis orientativo; no reemplaza revisión legal"}
      </AlertBanner>

      {error && (
        <AlertBanner tone="danger" role="alert">
          {error}
        </AlertBanner>
      )}

      <div className="grid-2">
        <section className="panel stack">
          <h2>Criterios del análisis</h2>
          {docs.length === 0 ? (
            <EmptyState
              title="Sin documentos"
              description="Carga un contrato en la biblioteca y espera a que se procese para analizarlo."
              action={
                <Link href="/documents" className="btn btn-secondary">
                  Ir a documentos
                </Link>
              }
            />
          ) : (
            <form onSubmit={runAnalysis} className="stack">
              <label>
                Documento
                <select value={documentId} onChange={(e) => setDocumentId(e.target.value)}>
                  {docs.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.filename} · {translateStatus(d.status)}
                    </option>
                  ))}
                </select>
              </label>

              <fieldset style={{ border: 0, padding: 0, margin: 0 }}>
                <legend style={{ fontWeight: 600, marginBottom: 6 }}>Categorías a evaluar</legend>
                <div className="toolbar" style={{ marginBottom: 6 }}>
                  <button type="button" className="btn-secondary btn-sm" onClick={() => setCategories(allCategories)}>
                    Todas
                  </button>
                  <button type="button" className="btn-secondary btn-sm" onClick={() => setCategories([])}>
                    Ninguna
                  </button>
                </div>
                <div style={{ display: "grid", gap: 6 }}>
                  {(catalog?.categories ?? []).map((c) => (
                    <label key={c.id} className="inline-check">
                      <input
                        type="checkbox"
                        checked={categories.includes(c.id)}
                        onChange={() => toggleCategory(c.id)}
                      />
                      <span>{c.label}</span>
                    </label>
                  ))}
                </div>
              </fieldset>

              <label>
                Severidad mínima
                <select value={minSeverity} onChange={(e) => setMinSeverity(e.target.value as RiskSeverity)}>
                  <option value="baja">Baja (mostrar todo)</option>
                  <option value="media">Media o alta</option>
                  <option value="alta">Solo alta</option>
                </select>
              </label>

              <button type="submit" disabled={busy || !documentId || categories.length === 0 || !catalog}>
                {busy ? "Analizando..." : "Analizar riesgos"}
              </button>
              {categories.length === 0 && (
                <p style={{ fontSize: 13, color: "var(--ink-tertiary)" }}>Elige al menos una categoría.</p>
              )}
            </form>
          )}
        </section>

        <section className="panel stack">
          <div className="section-head">
            <h2>Hallazgos</h2>
            {report && (
              <div className="toolbar">
                <button
                  type="button"
                  className="btn-secondary btn-sm"
                  disabled={downloading !== ""}
                  onClick={() => void download("csv")}
                >
                  {downloading === "csv" ? "Descargando..." : "Exportar CSV"}
                </button>
                <button
                  type="button"
                  className="btn-secondary btn-sm"
                  disabled={downloading !== ""}
                  onClick={() => void download("xlsx")}
                >
                  {downloading === "xlsx" ? "Descargando..." : "Exportar Excel"}
                </button>
              </div>
            )}
          </div>

          {!report || !groups ? (
            <EmptyState
              title="Sin análisis ejecutado"
              description="Elige un documento procesado y presiona Analizar riesgos."
            />
          ) : (
            <div className="stack">
              <p style={{ fontSize: 13 }}>
                <Link href={`/documents/${encodeURIComponent(report.document_id)}`}>{report.filename}</Link> ·{" "}
                {report.summary.total} hallazgo(s) en {report.summary.pages_analyzed} página(s) · Alta:{" "}
                {report.summary.by_severity.alta} · Media: {report.summary.by_severity.media} · Baja:{" "}
                {report.summary.by_severity.baja}
              </p>
              {report.summary.truncated && (
                <AlertBanner tone="warn">
                  Se muestran solo los primeros hallazgos; el documento tiene más.
                </AlertBanner>
              )}
              {report.summary.total === 0 && (
                <p style={{ fontSize: 13, color: "var(--ink-tertiary)" }}>
                  No se encontraron cláusulas de riesgo con los criterios elegidos. Esto no garantiza que el
                  contrato no tenga riesgos.
                </p>
              )}
              {SEVERITY_ORDER.filter((s) => groups[s].length > 0).map((severity) => (
                <div key={severity} className="stack">
                  <h3 style={{ fontSize: 14 }}>
                    Severidad {SEVERITY_LABELS[severity].toLowerCase()} ({groups[severity].length})
                  </h3>
                  <ul className="clean-list">
                    {groups[severity].map((f) => (
                      <li key={f.id}>
                        <div className="stack" style={{ gap: 4 }}>
                          <div>
                            <Badge tone={SEVERITY_TONE[severity]}>{SEVERITY_LABELS[severity]}</Badge>{" "}
                            <strong>{f.category_label}</strong> · {f.severity_reason}
                          </div>
                          {f.evidence.map((ev) => (
                            <blockquote
                              key={`${ev.page}-${ev.start}`}
                              style={{ margin: 0, paddingLeft: 10, borderLeft: "3px solid var(--line, #ccc)", fontSize: 13 }}
                            >
                              “{ev.text}”{" "}
                              <Link
                                href={`/documents/${encodeURIComponent(report.document_id)}?page=${ev.page}`}
                              >
                                (página {ev.page})
                              </Link>
                            </blockquote>
                          ))}
                          <div style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
                            {f.explanation} <em>Recomendación:</em> {f.recommendation}
                          </div>
                        </div>
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>
    </AppShell>
  );
}
