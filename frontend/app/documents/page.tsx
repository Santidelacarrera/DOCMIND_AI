"use client";

import Link from "next/link";
import { DragEvent, FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import AppShell from "../../components/AppShell";
import ExportButton from "../../components/ExportButton";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import {
  formatBytesCL,
  formatDateTimeCL,
  formatNumberCL,
  translateCategory,
  translateStatus,
} from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";
import { documentFilterParams, documentsExportPath, LIST_EXPORT_FORMATS, type DocumentFilters } from "../../lib/exporting";

type Project = { id: string; name: string; description: string | null };

type DocItem = {
  id: string;
  filename: string;
  mime_type: string;
  size_bytes: number;
  pages: number;
  category: string | null;
  tags: string[];
  tables_detected: number;
  status: string | null;
  failure_code: string | null;
  created_at: string;
  deleted_at?: string | null;
  project_id: string;
};

type SchemaItem = {
  id: string;
  name: string;
  active_version?: number;
  versions: Array<{ id: string; version: number }>;
};

type QueueUpload = {
  name: string;
  size: number;
  state: "pending" | "uploading" | "done" | "duplicate" | "error";
  detail?: string;
};

function statusTone(status: string | null): "ok" | "warn" | "danger" | "neutral" {
  const s = (status || "").toUpperCase();
  if (s === "COMPLETED") return "ok";
  if (s === "FAILED" || s === "CANCELLED") return "danger";
  if (["QUEUED", "PROCESSING", "OCR_PROCESSING", "EXTRACTING", "VALIDATING"].includes(s)) return "warn";
  return "neutral";
}

// Messages for the 422 codes of the extracted-value filters.
const FILTER_ERRORS: Record<string, string> = {
  RUT_INVALID: "El RUT no es válido (revisa el dígito verificador).",
  AMOUNT_RANGE_INVALID: "El monto desde no puede ser mayor que el monto hasta.",
  DATE_RANGE_INVALID: "La fecha desde no puede ser posterior a la fecha hasta.",
};
const FILTER_FALLBACK = "Revisa los filtros de búsqueda.";
const FILTER_MESSAGES = [...Object.values(FILTER_ERRORS), FILTER_FALLBACK];

export default function DocumentsPage() {
  const { orgs, orgId, role, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [projects, setProjects] = useState<Project[]>([]);
  const [schemas, setSchemas] = useState<SchemaItem[]>([]);
  const [docs, setDocs] = useState<DocItem[]>([]);
  const [projectId, setProjectId] = useState("");
  const [newProjectName, setNewProjectName] = useState("");
  const [schemaVersionId, setSchemaVersionId] = useState("");

  const [filterText, setFilterText] = useState("");
  const [filterStatus, setFilterStatus] = useState("");
  const [filterCategory, setFilterCategory] = useState("");
  const [filterProject, setFilterProject] = useState("");
  const [includeDeleted, setIncludeDeleted] = useState(false);
  // Filters on the values of each document's latest extraction (GET /documents, app/field_index.py).
  const [filterRut, setFilterRut] = useState("");
  const [filterFolio, setFilterFolio] = useState("");
  const [filterAmountMin, setFilterAmountMin] = useState("");
  const [filterAmountMax, setFilterAmountMax] = useState("");
  const [filterDateFrom, setFilterDateFrom] = useState("");
  const [filterDateTo, setFilterDateTo] = useState("");

  const [files, setFiles] = useState<File[]>([]);
  const [queueStatus, setQueueStatus] = useState<QueueUpload[]>([]);
  const [dragActive, setDragActive] = useState(false);
  const [busyUpload, setBusyUpload] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    void api("/api/v1/auth/me").then(async (res) => {
      if (res.ok) {
        const me = (await res.json()) as { email?: string };
        if (me.email) setUserEmail(me.email);
      }
    });
  }, []);

  // The filters on screen, shared by the list and its export (the export never includes the trash).
  const activeFilters = useMemo<DocumentFilters>(
    () => ({
      q: filterText,
      status: filterStatus,
      category: filterCategory,
      projectId: filterProject,
      rut: filterRut,
      folio: filterFolio,
      amountMin: filterAmountMin,
      amountMax: filterAmountMax,
      dateFrom: filterDateFrom,
      dateTo: filterDateTo,
    }),
    [
      filterText,
      filterStatus,
      filterCategory,
      filterProject,
      filterRut,
      filterFolio,
      filterAmountMin,
      filterAmountMax,
      filterDateFrom,
      filterDateTo,
    ],
  );

  const loadData = useCallback(async () => {
    if (!orgId) return;
    const params = documentFilterParams(orgId, activeFilters);
    if (includeDeleted) params.set("include_deleted", "true");

    const [projRes, docsRes, schemaRes] = await Promise.all([
      api(`/api/v1/projects?organization_id=${orgId}`),
      api(`/api/v1/documents?${params.toString()}`),
      api(`/api/v1/schemas?organization_id=${orgId}`),
    ]);

    if (projRes.ok) {
      const list = (await projRes.json()) as Project[];
      setProjects(list);
      if (list.length > 0) {
        setProjectId((prev) => (prev && list.some((p) => p.id === prev) ? prev : list[0].id));
      } else {
        setProjectId("");
      }
    }
    if (docsRes.ok) {
      setDocs((await docsRes.json()) as DocItem[]);
      setError((prev) => (prev && FILTER_MESSAGES.includes(prev) ? null : prev));
    } else if (docsRes.status === 422) {
      const detail = ((await docsRes.json().catch(() => ({}))) as { detail?: unknown }).detail;
      setError(FILTER_ERRORS[String(detail)] ?? FILTER_FALLBACK);
    }
    if (schemaRes.ok) {
      const rawSchemas = (await schemaRes.json()) as Array<{ id: string; name: string }>;
      const withVersions = await Promise.all(
        rawSchemas.map(async (s) => {
          const vRes = await api(`/api/v1/schemas/${s.id}/versions?organization_id=${orgId}`);
          const versions = vRes.ok
            ? ((await vRes.json()) as Array<{ id: string; version: number }>)
            : [];
          return { ...s, versions };
        }),
      );
      setSchemas(withVersions);
    }
  }, [orgId, activeFilters, includeDeleted]);

  useEffect(() => {
    void Promise.resolve().then(loadData);
  }, [loadData]);

  async function createProject(e: FormEvent) {
    e.preventDefault();
    if (!orgId || !newProjectName.trim()) return;
    setError(null);
    const res = await api(
      `/api/v1/projects?organization_id=${orgId}&name=${encodeURIComponent(newProjectName.trim())}`,
      { method: "POST" },
    );
    if (!res.ok) {
      setError("No se pudo crear el proyecto.");
      return;
    }
    const created = (await res.json()) as Project;
    setNewProjectName("");
    setNotice(`Proyecto "${created.name}" creado.`);
    await loadData();
    setProjectId(created.id);
  }

  function appendFiles(incoming: FileList | null) {
    if (!incoming || incoming.length === 0) return;
    const list = Array.from(incoming);
    setFiles((prev) => [...prev, ...list]);
    setQueueStatus((prev) => [
      ...prev,
      ...list.map((f) => ({ name: f.name, size: f.size, state: "pending" as const })),
    ]);
  }

  function handleDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setDragActive(false);
    appendFiles(e.dataTransfer.files);
  }

  async function uploadQueue(e: FormEvent) {
    e.preventDefault();
    if (!orgId || !projectId || files.length === 0) return;
    setError(null);
    setNotice(null);
    setBusyUpload(true);

    let okCount = 0;
    let dupCount = 0;
    const statuses: QueueUpload[] = files.map((f) => ({
      name: f.name,
      size: f.size,
      state: "pending",
    }));
    setQueueStatus([...statuses]);

    try {
      for (let i = 0; i < files.length; i++) {
        const f = files[i];
        statuses[i] = { ...statuses[i], state: "uploading" };
        setQueueStatus([...statuses]);

        const fd = new FormData();
        fd.append("file", f);
        const query = new URLSearchParams({
          organization_id: orgId,
          project_id: projectId,
        });
        if (schemaVersionId) query.set("schema_version_id", schemaVersionId);

        const res = await api(`/api/v1/documents?${query.toString()}`, {
          method: "POST",
          body: fd,
        });

        if (res.status === 200 || res.status === 202) {
          const data = (await res.json().catch(() => ({}))) as { duplicate?: boolean; document_id?: string };
          if (data.duplicate) {
            dupCount += 1;
            statuses[i] = { ...statuses[i], state: "duplicate", detail: "Ya existe en el proyecto" };
          } else {
            okCount += 1;
            statuses[i] = { ...statuses[i], state: "done", detail: "En cola de procesamiento" };
          }
        } else {
          const err = (await res.json().catch(() => ({}))) as { detail?: string };
          statuses[i] = {
            ...statuses[i],
            state: "error",
            detail: err.detail || `Error HTTP ${res.status}`,
          };
        }
        setQueueStatus([...statuses]);
      }

      setNotice(
        `Carga finalizada: ${okCount} archivo(s) ingresados${dupCount ? `, ${dupCount} duplicado(s) omitidos` : ""}.`,
      );
      setFiles([]);
      await loadData();
    } finally {
      setBusyUpload(false);
    }
  }

  async function processDoc(id: string) {
    if (!orgId) return;
    const res = await api(`/api/v1/documents/${id}/process?organization_id=${orgId}`, { method: "POST" });
    if (res.ok) {
      setNotice("Reprocesamiento encolado.");
      await loadData();
    } else {
      setError("No se pudo iniciar el reprocesamiento.");
    }
  }

  async function deleteDoc(id: string, filename: string) {
    if (!orgId) return;
    const res = await api(`/api/v1/documents/${id}?organization_id=${orgId}`, { method: "DELETE" });
    if (res.ok) {
      setNotice(`Documento "${filename}" eliminado.`);
      await loadData();
    } else {
      const body = (await res.json().catch(() => ({}))) as { detail?: string };
      setError(body.detail || "No se pudo eliminar el documento.");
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

  const projectMap = new Map(projects.map((p) => [p.id, p.name]));

  return (
    <AppShell current="documents" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Biblioteca documental"
        title="Documentos y expedientes"
        description="Carga uno o múltiples archivos con detección automática de duplicados por huella SHA-256, clasificación y extracción estructurada."
        actions={
          <button type="button" className="btn-secondary" onClick={() => void loadData()}>
            Actualizar lista
          </button>
        }
      />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}
      {notice && (
        <div style={{ marginBottom: 14 }}>
          <AlertBanner tone="ok">{notice}</AlertBanner>
        </div>
      )}

      <div className="stack">
        <div className="grid-2">
          <section className="panel stack">
            <div className="section-head">
              <h2>1. Proyecto de destino</h2>
              <Link href="/projects" style={{ color: "var(--accent)", fontSize: 12.5 }}>
                Permisos por proyecto
              </Link>
            </div>
            <form onSubmit={createProject}>
              <label>
                Crear nuevo proyecto o expediente
                <div className="toolbar">
                  <input
                    type="text"
                    value={newProjectName}
                    onChange={(e) => setNewProjectName(e.target.value)}
                    placeholder="Ej. Auditoría Tributaria 2026"
                    style={{ flex: 1 }}
                  />
                  <button type="submit" disabled={!newProjectName.trim()}>
                    Crear proyecto
                  </button>
                </div>
              </label>
            </form>

            <label htmlFor="upload-project-select">
              Proyecto seleccionado para carga
              <select
                id="upload-project-select"
                aria-label="Proyecto"
                value={projectId}
                onChange={(e) => setProjectId(e.target.value)}
              >
                {projects.length === 0 ? (
                  <option value="">Crea un proyecto primero</option>
                ) : (
                  projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))
                )}
              </select>
            </label>

            <label htmlFor="upload-schema-select">
              Esquema JSON de extracción (opcional)
              <select
                id="upload-schema-select"
                value={schemaVersionId}
                onChange={(e) => setSchemaVersionId(e.target.value)}
              >
                <option value="">Detección automática según documento</option>
                {schemas.flatMap((s) =>
                  s.versions.map((v) => (
                    <option key={v.id} value={v.id}>
                      {s.name} (v{v.version})
                    </option>
                  )),
                )}
              </select>
            </label>
          </section>

          <section className="panel stack">
            <div className="section-head">
              <h2>2. Carga múltiple de archivos</h2>
              <Badge>{files.length} en cola</Badge>
            </div>
            <form onSubmit={uploadQueue}>
              <div
                className={`dropzone${dragActive ? " active" : ""}`}
                onDragOver={(e) => {
                  e.preventDefault();
                  setDragActive(true);
                }}
                onDragLeave={() => setDragActive(false)}
                onDrop={handleDrop}
              >
                <p style={{ marginBottom: 10, fontSize: 13 }}>
                  Arrastra PDF, Word, Excel, PowerPoint, XML DTE (SII) o imágenes aquí, o selecciona archivos manualmente.
                </p>
                <input
                  type="file"
                  aria-label="Seleccionar archivos"
                  multiple
                  onChange={(e) => appendFiles(e.target.files)}
                />
              </div>

              {queueStatus.length > 0 && (
                <ul className="clean-list" style={{ fontSize: 12.5 }}>
                  {queueStatus.map((q, idx) => (
                    <li key={`${q.name}-${idx}`}>
                      <span>
                        <strong>{q.name}</strong> ({formatBytesCL(q.size)})
                        {q.detail ? ` — ${q.detail}` : ""}
                      </span>
                      <Badge
                        tone={
                          q.state === "done"
                            ? "ok"
                            : q.state === "error"
                              ? "danger"
                              : q.state === "duplicate" || q.state === "uploading"
                                ? "warn"
                                : "neutral"
                        }
                      >
                        {q.state === "pending"
                          ? "Listo"
                          : q.state === "uploading"
                            ? "Subiendo"
                            : q.state === "done"
                              ? "Subido"
                              : q.state === "duplicate"
                                ? "Duplicado"
                                : "Error"}
                      </Badge>
                    </li>
                  ))}
                </ul>
              )}

              <div className="toolbar">
                <button type="submit" disabled={busyUpload || files.length === 0 || !projectId}>
                  {busyUpload ? "Subiendo archivos..." : "Subir y procesar"}
                </button>
                {files.length > 0 && (
                  <button
                    type="button"
                    className="btn-secondary"
                    onClick={() => {
                      setFiles([]);
                      setQueueStatus([]);
                    }}
                  >
                    Limpiar cola
                  </button>
                )}
              </div>
            </form>
          </section>
        </div>

        <section className="panel stack">
          <div className="section-head">
            <h2>Documentos de la organización</h2>
            <span style={{ fontSize: 12.5, color: "var(--ink-tertiary)" }}>
              {formatNumberCL(docs.length)} documento(s) visibles
            </span>
          </div>

          <div className="grid-3">
            <label>
              Buscar por nombre o contenido
              <input
                type="search"
                value={filterText}
                onChange={(e) => setFilterText(e.target.value)}
                placeholder="Ej. factura, contrato, RUT..."
              />
            </label>
            <label>
              Estado
              <select value={filterStatus} onChange={(e) => setFilterStatus(e.target.value)}>
                <option value="">Todos los estados</option>
                <option value="COMPLETED">Completado</option>
                <option value="QUEUED">En cola</option>
                <option value="PROCESSING">Procesando</option>
                <option value="FAILED">Con error</option>
              </select>
            </label>
            <label>
              Proyecto
              <select value={filterProject} onChange={(e) => setFilterProject(e.target.value)}>
                <option value="">Todos los proyectos</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <fieldset className="grid-3" aria-label="Filtros por datos extraídos">
            <label>
              RUT
              <input
                value={filterRut}
                onChange={(e) => setFilterRut(e.target.value)}
                placeholder="Ej. 76.086.428-5"
                maxLength={20}
              />
            </label>
            <label>
              Folio o número
              <input
                value={filterFolio}
                onChange={(e) => setFilterFolio(e.target.value)}
                placeholder="Ej. 12345"
                maxLength={64}
              />
            </label>
            <label>
              Monto desde
              <input
                type="number"
                inputMode="decimal"
                value={filterAmountMin}
                onChange={(e) => setFilterAmountMin(e.target.value)}
              />
            </label>
            <label>
              Monto hasta
              <input
                type="number"
                inputMode="decimal"
                value={filterAmountMax}
                onChange={(e) => setFilterAmountMax(e.target.value)}
              />
            </label>
            <label>
              Fecha desde
              <input type="date" value={filterDateFrom} onChange={(e) => setFilterDateFrom(e.target.value)} />
            </label>
            <label>
              Fecha hasta
              <input type="date" value={filterDateTo} onChange={(e) => setFilterDateTo(e.target.value)} />
            </label>
          </fieldset>

          <div className="toolbar">
            <label style={{ minWidth: 220 }}>
              Categoría documental
              <select value={filterCategory} onChange={(e) => setFilterCategory(e.target.value)}>
                <option value="">Todas las categorías</option>
                <option value="invoice">Factura / DTE</option>
                <option value="contract">Contrato</option>
                <option value="policy">Póliza</option>
                <option value="financial_report">Informe financiero</option>
                <option value="spreadsheet">Planilla</option>
                <option value="general">General</option>
              </select>
            </label>
            {["owner", "admin"].includes((role || "").toLowerCase()) && (
              <label className="inline-check" style={{ marginTop: 18 }}>
                <input
                  type="checkbox"
                  checked={includeDeleted}
                  onChange={(e) => setIncludeDeleted(e.target.checked)}
                />
                <span>Ver papelera (eliminados)</span>
              </label>
            )}
            {orgId && (
              <ExportButton
                label="Exportar con estos filtros"
                formats={LIST_EXPORT_FORMATS}
                pathFor={(format) => documentsExportPath(orgId, activeFilters, format)}
                fallbackName={(format) => `documentos.${format}`}
              />
            )}
          </div>

          {docs.length === 0 ? (
            <EmptyState
              title="No hay documentos que coincidan con el filtro"
              description="Sube nuevos documentos arriba o ajusta los criterios de búsqueda."
            />
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Nombre</th>
                    <th>Proyecto</th>
                    <th>Categoría</th>
                    <th>Estado</th>
                    <th>Páginas</th>
                    <th>Tamaño</th>
                    <th>Fecha</th>
                    <th>Acciones</th>
                  </tr>
                </thead>
                <tbody>
                  {docs.map((d) => (
                    <tr key={d.id}>
                      <td>
                        <Link
                          href={`/documents/${d.id}`}
                          style={{ color: "var(--accent)", fontWeight: 500 }}
                        >
                          {d.filename}
                        </Link>
                        {d.tags.length > 0 && (
                          <div style={{ marginTop: 4, display: "flex", gap: 4, flexWrap: "wrap" }}>
                            {d.tags.map((t) => (
                              <span key={t} className="badge">
                                {t}
                              </span>
                            ))}
                          </div>
                        )}
                      </td>
                      <td>{projectMap.get(d.project_id) ?? "—"}</td>
                      <td>{translateCategory(d.category)}</td>
                      <td>
                        <Badge tone={statusTone(d.status)}>{translateStatus(d.status)}</Badge>
                        {d.failure_code && (
                          <div style={{ fontSize: 11, color: "var(--danger)", marginTop: 2 }}>
                            {d.failure_code}
                          </div>
                        )}
                      </td>
                      <td className="tabular">{formatNumberCL(d.pages)}</td>
                      <td className="tabular">{formatBytesCL(d.size_bytes)}</td>
                      <td>{formatDateTimeCL(d.created_at)}</td>
                      <td>
                        <div className="toolbar">
                          {d.deleted_at ? (
                            <button
                              type="button"
                              className="btn-secondary btn-sm"
                              onClick={() =>
                                void api(
                                  `/api/v1/documents/${d.id}/restore?organization_id=${orgId}`,
                                  { method: "POST" },
                                ).then(async (res) => {
                                  if (res.ok) {
                                    setNotice(`Documento "${d.filename}" restaurado.`);
                                    await loadData();
                                  } else {
                                    setError("No se pudo restaurar el documento.");
                                  }
                                })
                              }
                            >
                              Restaurar
                            </button>
                          ) : (
                            <>
                              <Link href={`/documents/${d.id}`} className="btn btn-secondary btn-sm">
                                Abrir
                              </Link>
                              <button
                                type="button"
                                className="btn-secondary btn-sm"
                                onClick={() => void processDoc(d.id)}
                              >
                                Reprocesar
                              </button>
                              <button
                                type="button"
                                className="btn-ghost btn-sm"
                                aria-label={`Eliminar ${d.filename}`}
                                style={{ color: "var(--danger)" }}
                                onClick={() => void deleteDoc(d.id, d.filename)}
                              >
                                Eliminar
                              </button>
                            </>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    </AppShell>
  );
}
