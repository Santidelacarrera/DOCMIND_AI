"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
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
  values: unknown;
};

type CompareResult = {
  field_comparisons?: FieldComparison[];
  divergences?: FieldComparison[];
  conflicts?: ConflictItem[];
  contradictions?: ConflictItem[];
  summary?:
    | string
    | {
        documents_compared?: number;
        fields_compared?: number;
        differences_found?: number;
        conflicts_found?: number;
      };
};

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
    try {
      const res = await api(`/api/v1/documents/compare?organization_id=${orgId}`, {
        method: "POST",
        body: JSON.stringify({ document_ids: selectedIds, topic: topic.trim() }),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: string };
        setError(body.detail || "No se pudo ejecutar la comparación.");
        return;
      }
      setResult((await res.json()) as CompareResult);
    } finally {
      setBusy(false);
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
                      </p>
                    )}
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
                              {div.status && <Badge>{div.status}</Badge>}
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
