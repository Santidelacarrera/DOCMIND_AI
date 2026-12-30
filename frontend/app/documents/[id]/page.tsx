"use client";

import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { FormEvent, ReactNode, Suspense, useCallback, useEffect, useState } from "react";
import AppShell from "../../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../../components/ui";
import { api, apiHref, DEAD_LINK } from "../../../lib/api";
import {
  approvalErrorMessage,
  fieldSavedNotice,
  PENDING_REQUEST_CORRECTION_WARNING,
} from "../../../lib/approvals";
import { planFeatureMessage } from "../../../lib/billing";
import { errorMessage as classificationErrorMessage, sourceLabel } from "../../../lib/classification";
import { EXTRACTION_EXPORT_FORMATS, extractionExportPath } from "../../../lib/exporting";
import ExportButton from "../../../components/ExportButton";
import { formatBytesCL, formatDateTimeCL, translateCategory } from "../../../lib/format";
import { useWorkspace } from "../../../lib/workspace";

type DocDetail = {
  id: string;
  filename: string;
  mime_type: string;
  size_bytes: number;
  pages: number;
  category: string | null;
  category_source?: string | null;
  category_needs_review?: boolean;
  tags: string[];
  tables_detected: number;
  protected: boolean;
  created_at: string;
};

type PreviewPage = {
  page_number: number;
  text: string;
  ocr_used: boolean;
  ocr_confidence: number | null;
};

type FieldItem = {
  id: string;
  name: string;
  value: unknown;
  original_value: unknown;
  confidence: number;
  manually_verified: boolean;
  needs_review: boolean;
  correction_reason: string | null;
  corrected_at: string | null;
  correction_count?: number;
  trust: string;
  evidence: { status: string; document_id: string; page: number | null; snippet: string | null };
};

type FieldHistory = {
  corrections: Array<{
    previous_value: unknown;
    new_value: unknown;
    changed: boolean;
    reason: string;
    corrected_by: string | null;
    corrected_at: string;
  }>;
};

function shownValue(value: unknown): string {
  if (value === null || value === undefined) return "(vacío)";
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}

type DuplicateCandidate = {
  document_id: string;
  filename: string;
  project_name: string | null;
  reasons: string[];
  similarity: number | null;
  shared_keys: Array<{ folio: string; rut: string }>;
  // Key fields both documents have with different values (two invoices of one template).
  different_key_fields?: string[];
};

type DuplicatesPayload = { text_fingerprint: boolean; candidates: DuplicateCandidate[]; truncated: boolean };

const DUPLICATE_REASONS: Record<string, string> = {
  identical: "Archivo idéntico",
  near_identical: "Texto casi idéntico",
  similar: "Texto parecido",
  same_key_fields: "Mismo folio y RUT",
};

const KEY_FIELD_LABELS: Record<string, string> = { folio: "folio", total: "total" };

type ExtractionPayload = {
  run_id: string;
  requires_review: boolean;
  validation_issues: string[];
  review: { status: string; pending_fields: string[]; approved_at: string | null };
  method: { kind: string; text_source: string; confidence_calibrated: boolean };
  model: string | null;
  fields: FieldItem[];
};

type EntityHit = { value: string; page: number; snippet?: string };

type EntitiesPayload = {
  dates?: EntityHit[];
  amounts?: EntityHit[];
  tax_ids?: EntityHit[];
};

type VersionItem = {
  id: string;
  document_id: string;
  version?: number;
  checksum: string;
  created_at: string;
};

type VersionDiffPayload = {
  document_id: string;
  filename: string;
  from_version: number;
  to_version: number;
  stats: { added: number; removed: number; changed: number; truncated: boolean };
  lines: { type: "context" | "add" | "remove" | "hunk"; text: string }[];
};

function highlightMatch(text: string, query: string): ReactNode {
  const clean = query.trim();
  if (!clean) return text;
  const escaped = clean.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const parts = text.split(new RegExp(`(${escaped})`, "gi"));
  return parts.map((part, idx) =>
    part.toLowerCase() === clean.toLowerCase() ? <mark key={idx}>{part}</mark> : part,
  );
}

function DocumentViewerInner() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const docId = params?.id ?? "";
  const initialPage = Number(searchParams.get("page") || "1") || 1;
  const initialSearch = searchParams.get("q") || "";

  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [doc, setDoc] = useState<DocDetail | null>(null);
  const [jobStatus, setJobStatus] = useState<string | null>(null);
  const [pages, setPages] = useState<PreviewPage[]>([]);
  const [extraction, setExtraction] = useState<ExtractionPayload | null>(null);
  const [entities, setEntities] = useState<EntitiesPayload | null>(null);
  const [entitiesError, setEntitiesError] = useState<string | null>(null);
  const [versions, setVersions] = useState<VersionItem[]>([]);
  const [versionDiff, setVersionDiff] = useState<VersionDiffPayload | null>(null);
  const [diffBusy, setDiffBusy] = useState(false);
  const [summaryText, setSummaryText] = useState<string>("");

  const [viewMode, setViewMode] = useState<"text" | "embed">("text");
  const [activePage, setActivePage] = useState(initialPage);
  const [docSearch, setDocSearch] = useState(initialSearch);
  const [rightTab, setRightTab] = useState<"fields" | "entities" | "summary" | "versions" | "duplicates" | "metadata">("fields");
  // Possible duplicates (GET /documents/{id}/duplicates), loaded when the tab opens.
  const [dupes, setDupes] = useState<DuplicatesPayload | null>(null);
  const [dupesError, setDupesError] = useState<string | null>(null);

  async function loadDuplicates() {
    setDupesError(null);
    const res = await api(`/api/v1/documents/${docId}/duplicates?organization_id=${orgId}`);
    if (res.ok) setDupes((await res.json()) as DuplicatesPayload);
    else setDupesError("No se pudieron buscar duplicados.");
  }

  const [edits, setEdits] = useState<Record<string, string>>({});
  // Correction history per field, loaded on demand (GET /extraction-fields/{id}/history).
  const [histories, setHistories] = useState<Record<string, FieldHistory | "loading" | "error">>({});

  async function toggleHistory(fieldId: string) {
    if (histories[fieldId] && histories[fieldId] !== "error") {
      setHistories((prev) => {
        const next = { ...prev };
        delete next[fieldId];
        return next;
      });
      return;
    }
    setHistories((prev) => ({ ...prev, [fieldId]: "loading" }));
    const res = await api(`/api/v1/extraction-fields/${fieldId}/history?organization_id=${orgId}`);
    const body = res.ok ? ((await res.json()) as FieldHistory) : null;
    setHistories((prev) => ({ ...prev, [fieldId]: body ?? "error" }));
  }
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const [metaCategory, setMetaCategory] = useState("");
  // M13: a pending approval request on this document (a changed field value blocks its approval).
  const [pendingRequest, setPendingRequest] = useState(false);
  const [metaTags, setMetaTags] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void api("/api/v1/auth/me").then(async (res) => {
      if (res.ok) {
        const me = (await res.json()) as { email?: string };
        if (me.email) setUserEmail(me.email);
      }
    });
  }, []);

  const loadAll = useCallback(async () => {
    if (!orgId || !docId) return;
    setError(null);
    const [dRes, stRes, pRes, eRes, entRes, vRes, aRes] = await Promise.all([
      api(`/api/v1/documents/${docId}?organization_id=${orgId}`),
      api(`/api/v1/documents/${docId}/status?organization_id=${orgId}`),
      api(`/api/v1/documents/${docId}/preview?organization_id=${orgId}`),
      api(`/api/v1/documents/${docId}/extraction?organization_id=${orgId}`),
      api(`/api/v1/documents/${docId}/entities?organization_id=${orgId}`),
      api(`/api/v1/documents/${docId}/versions?organization_id=${orgId}`),
      api(
        `/api/v1/approvals/requests?organization_id=${encodeURIComponent(orgId)}&document_id=${encodeURIComponent(docId)}&status=pending&limit=1`,
      ),
    ]);

    if (!dRes.ok) {
      setError("No se encontró el documento o no tienes permiso para verlo.");
      return;
    }

    const dData = (await dRes.json()) as DocDetail;
    setDoc(dData);
    setMetaCategory(dData.category ?? "");
    setMetaTags((dData.tags ?? []).join(", "));

    if (stRes.ok) {
      const stData = (await stRes.json()) as { status?: string };
      setJobStatus(stData.status ?? null);
    }

    if (pRes.ok) {
      const pData = (await pRes.json()) as { pages: PreviewPage[] };
      setPages(pData.pages ?? []);
    }
    if (eRes.ok) {
      const exData = (await eRes.json()) as ExtractionPayload;
      setExtraction(exData);
      const nextEdits: Record<string, string> = {};
      for (const f of exData.fields) {
        nextEdits[f.id] = typeof f.value === "string" ? f.value : JSON.stringify(f.value ?? "");
      }
      setEdits(nextEdits);
    }
    if (entRes.ok) {
      const entWrap = (await entRes.json()) as { entities?: EntitiesPayload };
      setEntities(entWrap.entities ?? {});
      setEntitiesError(null);
    } else {
      const body = (await entRes.json().catch(() => ({}))) as { detail?: unknown };
      setEntitiesError(
        planFeatureMessage(body.detail, "las entidades de cada documento") ??
          "No se pudieron cargar las entidades detectadas.",
      );
    }
    if (vRes.ok) {
      setVersions((await vRes.json()) as VersionItem[]);
    }
    if (aRes.ok) {
      const aData = (await aRes.json()) as { total?: number };
      setPendingRequest((aData.total ?? 0) > 0);
    } else {
      setPendingRequest(false);
    }
  }, [orgId, docId]);

  useEffect(() => {
    void Promise.resolve().then(loadAll);
  }, [loadAll]);

  useEffect(() => {
    if (!jobStatus) return;
    const upper = jobStatus.toUpperCase();
    if (upper === "COMPLETED" || upper === "FAILED") return;
    const timer = window.setInterval(() => {
      void loadAll();
    }, 2000);
    return () => window.clearInterval(timer);
  }, [jobStatus, loadAll]);

  async function uploadNewVersion(file: File | undefined) {
    if (!file || !orgId || !docId) return;
    setError(null);
    setNotice(null);
    const fd = new FormData();
    fd.append("file", file);
    const res = await api(`/api/v1/documents/${docId}/versions?organization_id=${orgId}`, {
      method: "POST",
      body: fd,
    });
    if (res.ok) {
      const body = (await res.json().catch(() => ({}))) as { duplicate?: boolean; status?: string };
      if (body.duplicate || body.status === "unchanged") {
        setNotice("Este archivo ya corresponde a la versión actual.");
        return;
      }
    } else {
      const body = (await res.json().catch(() => ({}))) as { detail?: string };
      setError(body.detail || "No se pudo subir la nueva versión.");
      return;
    }
    setNotice("Nueva versión encolada para procesamiento.");
    await loadAll();
  }

  function jumpToCitation(pageNum: number | null, snippet: string | null) {
    if (pageNum && pageNum > 0) setActivePage(pageNum);
    if (snippet) setDocSearch(snippet.slice(0, 48).trim());
    setViewMode("text");
  }

  async function saveField(field: FieldItem) {
    if (!orgId) return;
    setError(null);
    setNotice(null);
    const raw = edits[field.id] ?? "";
    const q = new URLSearchParams({ organization_id: orgId });
    const r = (reasons[field.id] ?? "").trim();
    if (r) q.set("reason", r);

    const res = await api(`/api/v1/extraction-fields/${field.id}?${q.toString()}`, {
      method: "PATCH",
      body: JSON.stringify(raw),
    });
    if (!res.ok) {
      setError(`No se pudo guardar el campo "${field.name}".`);
      return;
    }
    const saved = (await res.json().catch(() => ({}))) as { approval_request_blocked?: string | null };
    setNotice(fieldSavedNotice(field.name, saved.approval_request_blocked));
    await loadAll();
  }

  async function approveReview() {
    if (!orgId || !docId) return;
    setError(null);
    const res = await api(`/api/v1/documents/${docId}/review/approve?organization_id=${orgId}`, {
      method: "POST",
    });
    if (!res.ok) {
      const body = (await res.json().catch(() => ({}))) as { detail?: string; pending_fields?: string[] };
      setError(
        body.pending_fields?.length
          ? `Aún faltan campos por revisar: ${body.pending_fields.join(", ")}`
          : approvalErrorMessage(body.detail, body.detail || "No se pudo aprobar la revisión."),
      );
      return;
    }
    setNotice("Revisión aprobada y registrada en auditoría.");
    await loadAll();
  }

  async function runSummary() {
    if (!orgId || !docId) return;
    const res = await api(`/api/v1/documents/${docId}/summarize?organization_id=${orgId}`, {
      method: "POST",
      body: JSON.stringify({ max_sentences: 5 }),
    });
    if (res.ok) {
      const data = (await res.json()) as { summary?: string };
      setSummaryText(data.summary || "No se generó resumen extractivo.");
    } else {
      const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
      setSummaryText(planFeatureMessage(body.detail, "los resúmenes de documentos") ?? "No se pudo generar el resumen.");
    }
  }

  async function saveMetadata(e: FormEvent) {
    e.preventDefault();
    if (!orgId || !docId) return;
    const tags = metaTags
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    // Send the category only when it changed: under an approval flow a member may still edit the tags.
    const category = metaCategory.trim().toLowerCase();
    const body: { tags: string[]; category?: string } = { tags };
    if (category !== (doc?.category ?? "")) body.category = category;
    const res = await api(`/api/v1/documents/${docId}/metadata?organization_id=${orgId}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
    if (res.ok) {
      setNotice("Metadatos actualizados.");
      await loadAll();
    } else {
      const body = await res.json().catch(() => null);
      setError(classificationErrorMessage(res.status, body, "No se pudieron actualizar los metadatos."));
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

  const downloadUrl = apiHref(`/api/v1/documents/${encodeURIComponent(docId)}/download?organization_id=${encodeURIComponent(orgId)}`);
  const isPdf = doc?.mime_type === "application/pdf";
  const isImage = (doc?.mime_type || "").startsWith("image/");
  const matchingPages = docSearch.trim()
    ? pages.filter((p) => p.text.toLowerCase().includes(docSearch.trim().toLowerCase()))
    : pages;
  const visiblePage = pages.find((p) => p.page_number === activePage) ?? pages[0];

  return (
    <AppShell current="documents" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Visor documental"
        title={doc?.filename ?? "Cargando documento..."}
        description={
          doc
            ? `${translateCategory(doc.category)}${doc.category_source ? ` (${sourceLabel(doc.category_source)})` : ""}${doc.category_needs_review ? " · categoría pendiente de revisión" : ""} · ${doc.pages} página(s) · ${formatBytesCL(doc.size_bytes)} · Subido el ${formatDateTimeCL(doc.created_at)}`
            : undefined
        }
        actions={
          <>
            <Link href="/documents" className="btn btn-secondary">
              Volver a biblioteca
            </Link>
            {orgId && docId && (
              <>
                {downloadUrl !== DEAD_LINK && (
                  <a className="btn btn-secondary" href={downloadUrl} download>
                    Descargar original
                  </a>
                )}
                <ExportButton
                  label="Exportar extracción"
                  formats={EXTRACTION_EXPORT_FORMATS}
                  pathFor={(format) => extractionExportPath(docId, orgId, format)}
                  fallbackName={(format) => `extraccion.${format}`}
                />
              </>
            )}
          </>
        }
      />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}
      {notice && (
        <div style={{ marginBottom: 14 }}>
          <AlertBanner tone="ok">{notice}</AlertBanner>
        </div>
      )}

      <div className="detail-grid">
        <section className="viewer-pane" aria-label="Contenido del documento">
          <div className="pane-bar">
            <div className="toolbar">
              <button
                type="button"
                className={viewMode === "text" ? "btn-sm" : "btn-secondary btn-sm"}
                onClick={() => setViewMode("text")}
              >
                Texto por página
              </button>
              {(isPdf || isImage) && (
                <button
                  type="button"
                  className={viewMode === "embed" ? "btn-sm" : "btn-secondary btn-sm"}
                  onClick={() => setViewMode("embed")}
                >
                  Vista original
                </button>
              )}
            </div>

            <div className="toolbar">
              <button
                type="button"
                className="btn-secondary btn-sm"
                disabled={activePage <= 1}
                onClick={() => setActivePage((p) => Math.max(1, p - 1))}
              >
                Anterior
              </button>
              <span className="tabular" style={{ fontSize: 12.5 }}>
                Pág. {activePage} / {Math.max(1, pages.length)}
              </span>
              <button
                type="button"
                className="btn-secondary btn-sm"
                disabled={activePage >= pages.length}
                onClick={() => setActivePage((p) => Math.min(pages.length, p + 1))}
              >
                Siguiente
              </button>
            </div>
          </div>

          <div style={{ padding: "10px 14px", borderBottom: "1px solid var(--border-subtle)" }}>
            <input
              type="search"
              aria-label="Buscar texto en el documento"
              value={docSearch}
              onChange={(e) => setDocSearch(e.target.value)}
              placeholder="Buscar cláusula, RUT, monto o frase dentro del documento..."
            />
          </div>

          {viewMode === "embed" && isPdf && downloadUrl !== DEAD_LINK && (
            <iframe
              title={`Vista PDF de ${doc?.filename}`}
              src={`${downloadUrl}&inline=true#page=${activePage}`}
            />
          )}

          {viewMode === "embed" && isImage && downloadUrl !== DEAD_LINK && (
            <div className="page-preview">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img className="preview-img" src={`${downloadUrl}&inline=true`} alt={doc?.filename ?? "Documento"} />
            </div>
          )}

          {viewMode === "text" && (
            <div className="page-preview">
              {pages.length === 0 ? (
                <EmptyState
                  title="Sin páginas extraídas aún"
                  description="Ejecuta o espera a que finalice el procesamiento del documento."
                />
              ) : (
                <>
                  {docSearch.trim() && (
                    <p style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
                      Coincidencias encontradas en {matchingPages.length} de {pages.length} página(s).
                    </p>
                  )}
                  {(docSearch.trim() ? matchingPages : visiblePage ? [visiblePage] : pages).map((p) => (
                    <article
                      key={p.page_number}
                      className={`page-card${p.page_number === activePage ? " active-page" : ""}`}
                    >
                      <div className="toolbar" style={{ justifyContent: "space-between" }}>
                        <strong>Página {p.page_number}</strong>
                        <div className="toolbar">
                          {p.ocr_used && <Badge tone="accent">OCR aplicado</Badge>}
                          {p.ocr_confidence !== null && (
                            <Badge>{Math.round(p.ocr_confidence * 100)}% lectura OCR</Badge>
                          )}
                        </div>
                      </div>
                      <pre>{highlightMatch(p.text || "(Página sin texto legible)", docSearch)}</pre>
                    </article>
                  ))}
                </>
              )}
            </div>
          )}
        </section>

        <aside className="inspector-pane" aria-label="Campos extraídos y evidencia">
          <div className="tabs" role="tablist">
            <button
              type="button"
              className={rightTab === "fields" ? "active" : ""}
              onClick={() => setRightTab("fields")}
            >
              Campos ({extraction?.fields.length ?? 0})
            </button>
            <button
              type="button"
              className={rightTab === "entities" ? "active" : ""}
              onClick={() => setRightTab("entities")}
            >
              Entidades
            </button>
            <button
              type="button"
              className={rightTab === "summary" ? "active" : ""}
              onClick={() => {
                setRightTab("summary");
                if (!summaryText) void runSummary();
              }}
            >
              Resumen
            </button>
            <button
              type="button"
              className={rightTab === "versions" ? "active" : ""}
              onClick={() => setRightTab("versions")}
            >
              Versiones ({versions.length})
            </button>
            <button
              type="button"
              className={rightTab === "duplicates" ? "active" : ""}
              onClick={() => {
                setRightTab("duplicates");
                if (!dupes) void loadDuplicates();
              }}
            >
              Duplicados
            </button>
            <button
              type="button"
              className={rightTab === "metadata" ? "active" : ""}
              onClick={() => setRightTab("metadata")}
            >
              Metadatos
            </button>
          </div>

          {rightTab === "fields" && (
            <div>
              {extraction && (
                <div className="pane-bar">
                  <div className="toolbar">
                    <Badge tone={extraction.review.status === "approved" ? "ok" : "warn"}>
                      {extraction.review.status === "approved" ? "Revisión aprobada" : "Pendiente de revisión"}
                    </Badge>
                    {!extraction.method.confidence_calibrated && (
                      <span style={{ fontSize: 11.5, color: "var(--ink-tertiary)" }}>
                        {extraction.method.kind === "rules"
                          ? "Extraído por reglas, sin IA (puntaje orientativo)"
                          : "Puntaje orientativo del modelo (no calibrado)"}
                      </span>
                    )}
                  </div>
                  {extraction.review.status !== "approved" && (
                    <button type="button" className="btn-sm" onClick={() => void approveReview()}>
                      Aprobar revisión
                    </button>
                  )}
                </div>
              )}

              {pendingRequest && extraction && extraction.fields.length > 0 && (
                <div style={{ padding: "8px 16px 0" }}>
                  <AlertBanner tone="warn">{PENDING_REQUEST_CORRECTION_WARNING}</AlertBanner>
                </div>
              )}

              {!extraction || extraction.fields.length === 0 ? (
                <div style={{ padding: 16 }}>
                  <EmptyState
                    title="Sin extracción disponible"
                    description="Cuando finalice la extracción aparecerán aquí los campos con su cita documental."
                  />
                </div>
              ) : (
                extraction.fields.map((field) => (
                  <div
                    key={field.id}
                    className={`field${field.needs_review || field.trust === "review_required" ? " low-confidence" : ""}`}
                  >
                    <div className="toolbar" style={{ justifyContent: "space-between" }}>
                      <strong>{field.name}</strong>
                      <div className="toolbar">
                        <Badge
                          tone={
                            field.trust === "human_reviewed" ||
                            field.trust === "automatic_evidenced" ||
                            field.manually_verified
                              ? "ok"
                              : field.needs_review
                                ? "warn"
                                : "neutral"
                          }
                        >
                          {field.manually_verified
                            ? "Verificado manualmente"
                            : field.needs_review
                              ? "Revisar"
                              : `Orientativo ${Math.round(field.confidence * 100)}%`}
                        </Badge>
                      </div>
                    </div>

                    {field.evidence.snippet ? (
                      <blockquote className="citation-quote">
                        {field.evidence.snippet}
                      </blockquote>
                    ) : (
                      <div style={{ display: "grid", gap: 4 }}>
                        <span style={{ fontSize: 12, color: "var(--ink-secondary)" }}>
                          El valor no pudo ubicarse en el texto del documento.
                        </span>
                        <span
                          role="status"
                          style={{ fontSize: 12, color: "var(--warn)", fontWeight: 500 }}
                        >
                          No encontrado en el texto del documento
                        </span>
                      </div>
                    )}
                    {(field.trust === "automatic_unverified" ||
                      field.trust === "unverified" ||
                      field.trust === "review_required") &&
                      !field.manually_verified && (
                        <span style={{ fontSize: 11.5, color: "var(--ink-tertiary)" }}>
                          No verificado automáticamente
                        </span>
                      )}
                    {field.trust === "automatic_evidenced_ocr" && !field.manually_verified && (
                      <span style={{ fontSize: 11.5, color: "var(--ink-tertiary)" }}>
                        Encontrado en el texto leído por OCR: compáralo con el escaneo
                      </span>
                    )}

                    <div className="toolbar" style={{ justifyContent: "space-between", fontSize: 12 }}>
                      <span style={{ color: "var(--ink-tertiary)" }}>
                        {field.evidence.page ? `Página ${field.evidence.page}` : "Página no especificada"}
                        {field.original_value && field.manually_verified
                          ? ` · Original: ${String(field.original_value)}`
                          : ""}
                      </span>
                      {(field.correction_count ?? 0) > 0 && (
                        <button
                          type="button"
                          className="btn-ghost btn-sm"
                          aria-expanded={Boolean(histories[field.id]) && histories[field.id] !== "error"}
                          onClick={() => void toggleHistory(field.id)}
                        >
                          Historial ({field.correction_count})
                        </button>
                      )}
                      {(field.evidence.page || field.evidence.snippet) && (
                        <button
                          type="button"
                          className="btn-ghost btn-sm"
                          onClick={() => jumpToCitation(field.evidence.page, field.evidence.snippet)}
                        >
                          Ir a evidencia
                        </button>
                      )}
                    </div>
                    {histories[field.id] === "loading" && (
                      <span style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>Cargando historial…</span>
                    )}
                    {histories[field.id] === "error" && (
                      <span role="alert" style={{ fontSize: 12, color: "var(--warn)" }}>
                        No se pudo cargar el historial.
                      </span>
                    )}
                    {typeof histories[field.id] === "object" && (
                      <ol aria-label={`Historial de ${field.name}`} style={{ fontSize: 12, margin: 0, paddingLeft: 18 }}>
                        {(histories[field.id] as FieldHistory).corrections.map((c, i) => (
                          <li key={i}>
                            {formatDateTimeCL(c.corrected_at)} · {c.corrected_by ?? "clave de API"}:{" "}
                            {c.changed
                              ? `${shownValue(c.previous_value)} → ${shownValue(c.new_value)}`
                              : `confirmó ${shownValue(c.new_value)}`}{" "}
                            ({c.reason})
                          </li>
                        ))}
                      </ol>
                    )}

                    <div className="toolbar">
                      <input
                        type="text"
                        aria-label={`Valor de ${field.name}`}
                        value={edits[field.id] ?? ""}
                        onChange={(e) => setEdits((p) => ({ ...p, [field.id]: e.target.value }))}
                        style={{ flex: 1 }}
                      />
                      <input
                        type="text"
                        aria-label={`Motivo corrección ${field.name}`}
                        placeholder="Motivo (opcional)"
                        value={reasons[field.id] ?? ""}
                        onChange={(e) => setReasons((p) => ({ ...p, [field.id]: e.target.value }))}
                        style={{ width: 135 }}
                      />
                      <button
                        type="button"
                        className="btn-secondary btn-sm"
                        onClick={() => void saveField(field)}
                      >
                        Guardar
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>
          )}

          {rightTab === "entities" && (
            <div style={{ padding: 16 }} className="stack">
              {!entities ? (
                <p>{entitiesError ?? "Cargando entidades detectadas..."}</p>
              ) : (
                <>
                  <div>
                    <strong>Identificadores y RUT</strong>
                    <div className="chip-list" style={{ marginTop: 6 }}>
                      {(entities.tax_ids ?? []).length === 0 ? (
                        <span style={{ fontSize: 12.5, color: "var(--ink-tertiary)" }}>Sin coincidencias</span>
                      ) : (
                        (entities.tax_ids ?? []).map((item, idx) => (
                          <button
                            key={`${item.value}-${idx}`}
                            type="button"
                            className="btn-secondary btn-sm"
                            onClick={() => jumpToCitation(item.page, item.value)}
                          >
                            {item.value} (p.{item.page})
                          </button>
                        ))
                      )}
                    </div>
                  </div>
                  <div>
                    <strong>Montos detectados</strong>
                    <div className="chip-list" style={{ marginTop: 6 }}>
                      {(entities.amounts ?? []).map((item, idx) => (
                        <button
                          key={`${item.value}-${idx}`}
                          type="button"
                          className="btn-secondary btn-sm tabular"
                          onClick={() => jumpToCitation(item.page, item.value)}
                        >
                          {item.value} (p.{item.page})
                        </button>
                      ))}
                    </div>
                  </div>
                  <div>
                    <strong>Fechas</strong>
                    <div className="chip-list" style={{ marginTop: 6 }}>
                      {(entities.dates ?? []).map((item, idx) => (
                        <button
                          key={`${item.value}-${idx}`}
                          type="button"
                          className="btn-secondary btn-sm"
                          onClick={() => jumpToCitation(item.page, item.value)}
                        >
                          {item.value} (p.{item.page})
                        </button>
                      ))}
                    </div>
                  </div>
                </>
              )}
            </div>
          )}

          {rightTab === "duplicates" && (
            <div style={{ padding: 16 }} className="stack">
              <p style={{ fontSize: 13, color: "var(--ink-tertiary)" }}>
                Posibles duplicados en los proyectos que puedes ver. Solo se informan: nada se borra ni se fusiona.
              </p>
              {dupesError && <AlertBanner tone="danger">{dupesError}</AlertBanner>}
              {dupes && !dupes.text_fingerprint && (
                <span style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
                  Este documento tiene poco texto: solo se comparan el archivo y el folio con RUT.
                </span>
              )}
              {dupes && dupes.candidates.length === 0 && (
                <EmptyState title="Sin posibles duplicados" description="No se encontraron documentos parecidos." />
              )}
              {dupes && dupes.candidates.length > 0 && (
                <ul className="clean-list">
                  {dupes.candidates.map((c) => (
                    <li key={c.document_id}>
                      <div>
                        <Link href={`/documents/${c.document_id}`}>
                          <strong>{c.filename}</strong>
                        </Link>
                        <span style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
                          {" "}
                          · {c.project_name ?? "Proyecto"}
                          {c.similarity !== null ? ` · similitud ${Math.round(c.similarity * 100)} %` : ""}
                        </span>
                      </div>
                      <div className="toolbar" style={{ gap: 6 }}>
                        {c.reasons.map((r) => (
                          <Badge key={r}>{DUPLICATE_REASONS[r] ?? r}</Badge>
                        ))}
                        {c.shared_keys.map((k) => (
                          <span key={`${k.folio}-${k.rut}`} style={{ fontSize: 12 }}>
                            Folio {k.folio}, RUT {k.rut}
                          </span>
                        ))}
                      </div>
                      {(c.different_key_fields ?? []).length > 0 && (
                        <span style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
                          Distinto {(c.different_key_fields ?? []).map((k) => KEY_FIELD_LABELS[k] ?? k).join(" y ")}
                          {(c.different_key_fields ?? []).includes("folio")
                            ? ": probablemente otro documento de la misma plantilla."
                            : "."}
                        </span>
                      )}
                    </li>
                  ))}
                </ul>
              )}
              {dupes?.truncated && (
                <span style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
                  La organización tiene más documentos de los que se comparan en una consulta.
                </span>
              )}
            </div>
          )}

          {rightTab === "versions" && (
            <div style={{ padding: 16 }} className="stack">
              <p style={{ fontSize: 13, color: "var(--ink-tertiary)" }}>
                Historial inmutable de versiones cargadas con su huella criptográfica SHA-256.
              </p>
              {versions.length === 0 ? (
                <EmptyState title="Sin versiones registradas" description="La versión inicial aparecerá tras guardar el archivo." />
              ) : (
                <ul className="clean-list">
                  {versions.map((v, idx) => (
                    <li key={v.id}>
                      <div>
                        <strong>{idx === 0 ? "Versión vigente" : `Versión previa #${v.version ?? versions.length - idx}`}</strong>
                        <div style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
                          <code>{v.checksum.slice(0, 16)}…</code> · {formatDateTimeCL(v.created_at)}
                        </div>
                      </div>
                      <Badge tone={idx === 0 ? "accent" : "neutral"}>{v.version ? `v${v.version}` : idx === 0 ? "Actual" : "Histórica"}</Badge>
                    </li>
                  ))}
                </ul>
              )}
              {versions.length >= 2 && (
                <div className="stack" style={{ marginTop: 12 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                    <strong style={{ fontSize: 13 }}>Comparar últimas dos versiones</strong>
                    <button
                      type="button"
                      className="btn-secondary btn-sm"
                      disabled={diffBusy}
                      onClick={async () => {
                        if (!orgId) return;
                        setDiffBusy(true);
                        try {
                          const res = await api(`/api/v1/documents/${docId}/versions/diff?organization_id=${orgId}`);
                          if (res.ok) setVersionDiff((await res.json()) as VersionDiffPayload);
                        } finally {
                          setDiffBusy(false);
                        }
                      }}
                    >
                      {diffBusy ? "Comparando..." : "Ver diferencias"}
                    </button>
                  </div>
                  {versionDiff && (
                    <div className="diff-view">
                      <div style={{ display: "flex", gap: 8, marginBottom: 8, fontSize: 12 }}>
                        <Badge tone="neutral">v{versionDiff.from_version} -&gt; v{versionDiff.to_version}</Badge>
                        <Badge tone="ok">+{versionDiff.stats.added}</Badge>
                        <Badge tone="danger">-{versionDiff.stats.removed}</Badge>
                      </div>
                      {versionDiff.lines.length === 0 ? (
                        <p style={{ fontSize: 12.5, color: "var(--ink-tertiary)" }}>
                          Sin diferencias textuales entre v{versionDiff.from_version} y v{versionDiff.to_version}.
                        </p>
                      ) : (
                        <pre style={{ margin: 0, whiteSpace: "pre-wrap", fontSize: 12 }}>
                          {versionDiff.lines.map((line, i) => (
                            <div key={i} className={`diff-line diff-line-${line.type}`}>
                              {line.text}
                            </div>
                          ))}
                        </pre>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          {rightTab === "summary" && (
            <div style={{ padding: 16 }} className="stack">
              <p style={{ fontSize: 13, color: "var(--ink-tertiary)" }}>
                Resumen extractivo generado únicamente con las páginas reales de este documento.
              </p>
              <div className="page-card">
                <pre style={{ marginTop: 0 }}>{summaryText || "Generando resumen..."}</pre>
              </div>
              <button type="button" className="btn-secondary btn-sm" onClick={() => void runSummary()}>
                Regenerar resumen
              </button>
            </div>
          )}

          {rightTab === "metadata" && (
            <div style={{ padding: 16 }} className="stack">
              <form onSubmit={saveMetadata}>
                <label>
                  Categoría
                  <select value={metaCategory} onChange={(e) => setMetaCategory(e.target.value)}>
                    <option value="">Sin categoría</option>
                    <option value="invoice">Factura / DTE</option>
                    <option value="contract">Contrato</option>
                    <option value="policy">Póliza</option>
                    <option value="financial_report">Informe financiero</option>
                    <option value="spreadsheet">Planilla</option>
                    <option value="general">General</option>
                  </select>
                </label>
                <label>
                  Etiquetas (separadas por coma)
                  <input
                    type="text"
                    value={metaTags}
                    onChange={(e) => setMetaTags(e.target.value)}
                    placeholder="ej. proveedor, sii, 2026"
                  />
                </label>
                <button type="submit">Guardar metadatos</button>
              </form>

              <div style={{ borderTop: "1px solid var(--border-subtle)", paddingTop: 14 }}>
                <label>
                  Subir nueva versión del documento
                  <input
                    type="file"
                    onChange={(e) => void uploadNewVersion(e.target.files?.[0])}
                  />
                </label>
              </div>
            </div>
          )}
        </aside>
      </div>
    </AppShell>
  );
}

export default function DocumentDetailPage() {
  return (
    <Suspense fallback={<div style={{ padding: 32 }}>Cargando visor documental...</div>}>
      <DocumentViewerInner />
    </Suspense>
  );
}
