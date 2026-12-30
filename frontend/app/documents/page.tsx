"use client";

import Link from "next/link";
import { DragEvent, FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import AppShell from "../../components/AppShell";
import ExportButton from "../../components/ExportButton";
import FilePicker from "../../components/FilePicker";
import PaperIcon from "../../components/PaperIcon";
import RowMenu from "../../components/RowMenu";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import {
  formatBytesCL,
  formatDateCL,
  translateCategory,
  translateFailure,
  translateStatus,
} from "../../lib/format";
import { count } from "../../lib/fieldLabels";
import { useWorkspace } from "../../lib/workspace";
import { documentFilterParams, documentsExportPath, LIST_EXPORT_FORMATS, type DocumentFilters } from "../../lib/exporting";

// Excel first: it is what people take away.
const LIST_FORMATS = [...LIST_EXPORT_FORMATS].sort((a, b) => Number(b.format === "xlsx") - Number(a.format === "xlsx"));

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

const UPLOAD_STATE: Record<QueueUpload["state"], { label: string; tone: "ok" | "warn" | "danger" | "neutral" }> = {
  pending: { label: "Listo para subir", tone: "neutral" },
  uploading: { label: "Subiendo", tone: "neutral" },
  done: { label: "Subido", tone: "ok" },
  duplicate: { label: "Ya estaba", tone: "warn" },
  error: { label: "No se subió", tone: "danger" },
};

function statusTone(status: string | null): "ok" | "warn" | "danger" | "neutral" {
  const s = (status || "").toUpperCase();
  if (s === "COMPLETED") return "ok";
  if (s === "FAILED" || s === "CANCELLED") return "danger";
  return "neutral"; // still being read: nothing to look at yet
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

  const [loaded, setLoaded] = useState(false);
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

  // The quick search opens a project as /documents?project_id=...
  useEffect(() => {
    void Promise.resolve().then(() => {
      const wanted = new URLSearchParams(window.location.search).get("project_id");
      if (wanted) setFilterProject(wanted);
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

    setLoaded(true);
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

  function handleDrop(e: DragEvent<HTMLElement>) {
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
            statuses[i] = { ...statuses[i], state: "duplicate", detail: "ya existe en el proyecto" };
          } else {
            okCount += 1;
            statuses[i] = { ...statuses[i], state: "done", detail: "se está leyendo" };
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
        okCount === files.length
          ? `${count(okCount, "archivo subido", "archivos subidos")}. Ya se ${okCount === 1 ? "está" : "están"} leyendo.`
          : [
              count(okCount, "archivo subido", "archivos subidos"),
              dupCount ? `${dupCount} ya ${dupCount === 1 ? "estaba" : "estaban"} en el proyecto` : "",
              files.length - okCount - dupCount ? `${files.length - okCount - dupCount} con error` : "",
            ]
              .filter(Boolean)
              .join(", ") + ".",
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
      setNotice("El documento se está leyendo de nuevo.");
      await loadData();
    } else {
      setError("No se pudo volver a leer el documento. Prueba de nuevo en un momento.");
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

  async function restoreDoc(id: string, filename: string) {
    const res = await api(`/api/v1/documents/${id}/restore?organization_id=${orgId}`, { method: "POST" });
    if (res.ok) {
      setNotice(`Documento "${filename}" restaurado.`);
      await loadData();
    } else {
      setError("No se pudo restaurar el documento.");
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
  const isAdmin = ["owner", "admin"].includes((role || "").toLowerCase());
  const extraFilters = [
    filterRut,
    filterFolio,
    filterAmountMin,
    filterAmountMax,
    filterDateFrom,
    filterDateTo,
    includeDeleted ? "1" : "",
  ].filter(Boolean).length;
  const noProjects = loaded && projects.length === 0;
  const filtersOn = extraFilters + [filterProject, filterCategory, filterStatus].filter(Boolean).length;
  const filtering = extraFilters > 0 || Boolean(filterText || filterStatus || filterCategory || filterProject);

  return (
    <AppShell current="documents" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader title="Documentos" />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}
      {notice && <AlertBanner tone="ok">{notice}</AlertBanner>}

      <div className="stack">
        <section className="upload" aria-label="Subir documentos">
          <form
            onSubmit={uploadQueue}
            className={dragActive ? "upload-form active" : "upload-form"}
            onDragOver={(e) => {
              e.preventDefault();
              setDragActive(true);
            }}
            onDragLeave={() => setDragActive(false)}
            onDrop={handleDrop}
          >
            <FilePicker label="Seleccionar archivos" button="Elegir archivos" multiple onPick={appendFiles}>
              <strong>Suelta aquí facturas, contratos o fotos</strong>
              <span>PDF, Word, Excel, PowerPoint, imágenes o XML del SII</span>
            </FilePicker>

            {queueStatus.length > 0 && (
              <ul className="clean-list upload-queue">
                {queueStatus.map((q, idx) => (
                  <li key={`${q.name}-${idx}`}>
                    <span>
                      {q.name} <span className="quiet">{formatBytesCL(q.size)}</span>
                      {q.detail ? `, ${q.detail}` : ""}
                    </span>
                    <Badge tone={UPLOAD_STATE[q.state].tone}>{UPLOAD_STATE[q.state].label}</Badge>
                  </li>
                ))}
              </ul>
            )}

            {/* Where to keep it is asked once there is something to keep. */}
            <div className="upload-options" hidden={files.length === 0}>
              <label htmlFor="upload-project-select">
                Guardar en
                <select id="upload-project-select" value={projectId} onChange={(e) => setProjectId(e.target.value)}>
                  {projects.length === 0 ? (
                    <option value="">Primero crea un proyecto</option>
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
                Datos a sacar
                <select
                  id="upload-schema-select"
                  value={schemaVersionId}
                  onChange={(e) => setSchemaVersionId(e.target.value)}
                >
                  <option value="">{schemas.length > 0 ? "La lista más nueva" : "Los habituales"}</option>
                  {schemas.flatMap((s) =>
                    s.versions.map((v) => (
                      <option key={v.id} value={v.id}>
                        {s.name} (versión {v.version})
                      </option>
                    )),
                  )}
                </select>
              </label>
              <div className="toolbar">
                <button type="submit" disabled={busyUpload || files.length === 0 || !projectId}>
                  {busyUpload ? "Subiendo" : "Subir"}
                </button>
                {files.length > 0 && !busyUpload && (
                  <button
                    type="button"
                    className="btn-ghost"
                    onClick={() => {
                      setFiles([]);
                      setQueueStatus([]);
                    }}
                  >
                    Quitar todos
                  </button>
                )}
              </div>
            </div>
          </form>

          {/* Open while there is nowhere to put a document. */}
          <details
            className="new-project"
            key={noProjects ? "first" : "more"}
            open={noProjects}
            hidden={!noProjects && files.length === 0}
          >
            <summary>Crear un proyecto</summary>
            <form onSubmit={createProject}>
              <label htmlFor="new-project-name">Nombre del cliente, la causa o el mes</label>
              <div className="toolbar">
                <input
                  id="new-project-name"
                  type="text"
                  value={newProjectName}
                  onChange={(e) => setNewProjectName(e.target.value)}
                  placeholder="Ferretería El Roble"
                />
                <button type="submit" className="btn-secondary" disabled={!newProjectName.trim()}>
                  Crear proyecto
                </button>
              </div>
            </form>
          </details>
        </section>

        <section className="stack" aria-label="Lista de documentos">
          <div className="doc-search">
            <input
              type="search"
              aria-label="Buscar"
              value={filterText}
              onChange={(e) => setFilterText(e.target.value)}
              placeholder="Buscar por nombre o contenido"
            />
          </div>

          <details className="more-filters">
            <summary>
              Filtrar
              {filtersOn > 0 && <Badge tone="accent">{count(filtersOn, "filtro puesto", "filtros puestos")}</Badge>}
            </summary>
            <fieldset className="grid-3" aria-label="Filtros de la lista">
              <label>
                Proyecto
                <select value={filterProject} onChange={(e) => setFilterProject(e.target.value)}>
                  <option value="">Todos</option>
                  {projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Tipo
                <select value={filterCategory} onChange={(e) => setFilterCategory(e.target.value)}>
                  <option value="">Todos</option>
                  <option value="invoice">Factura</option>
                  <option value="contract">Contrato</option>
                  <option value="policy">Póliza</option>
                  <option value="financial_report">Informe financiero</option>
                  <option value="spreadsheet">Planilla</option>
                  <option value="general">General</option>
                </select>
              </label>
              <label>
                Estado
                <select value={filterStatus} onChange={(e) => setFilterStatus(e.target.value)}>
                  <option value="">Todos</option>
                  <option value="COMPLETED">Listo</option>
                  <option value="QUEUED">En cola</option>
                  <option value="PROCESSING">Leyendo</option>
                  <option value="FAILED">Con error</option>
                </select>
              </label>
              <label>
                RUT
                <input value={filterRut} onChange={(e) => setFilterRut(e.target.value)} maxLength={20} />
              </label>
              <label>
                Folio
                <input value={filterFolio} onChange={(e) => setFilterFolio(e.target.value)} maxLength={64} />
              </label>
              <div className="range">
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
                  hasta
                  <input
                    type="number"
                    inputMode="decimal"
                    aria-label="Monto hasta"
                    value={filterAmountMax}
                    onChange={(e) => setFilterAmountMax(e.target.value)}
                  />
                </label>
              </div>
              <div className="range">
                <label>
                  Fecha desde
                  <input type="date" value={filterDateFrom} onChange={(e) => setFilterDateFrom(e.target.value)} />
                </label>
                <label>
                  hasta
                  <input
                    type="date"
                    aria-label="Fecha hasta"
                    value={filterDateTo}
                    onChange={(e) => setFilterDateTo(e.target.value)}
                  />
                </label>
              </div>
              {isAdmin && (
                <label className="inline-check">
                  <input
                    type="checkbox"
                    checked={includeDeleted}
                    onChange={(e) => setIncludeDeleted(e.target.checked)}
                  />
                  Mostrar también los eliminados
                </label>
              )}
            </fieldset>
          </details>

          <div className="section-head">
            <h2>{loaded ? count(docs.length, "documento", "documentos") : "Buscando los documentos"}</h2>
            <div className="toolbar">
              <button type="button" className="btn-ghost" onClick={() => void loadData()}>
                Actualizar
              </button>
              {orgId && docs.length > 0 && (
                <ExportButton
                  label="Formato de la lista"
                  formats={LIST_FORMATS}
                  pathFor={(format) => documentsExportPath(orgId, activeFilters, format)}
                  fallbackName={(format) => `documentos.${format}`}
                />
              )}
            </div>
          </div>

          {loaded && docs.length === 0 && (
            <EmptyState
              title={filtering ? "Ningún documento calza con esa búsqueda" : "Aquí van a estar tus documentos"}
              description={
                filtering
                  ? "Quita algún filtro o prueba con otra palabra."
                  : "Sube el primero arriba."
              }
            />
          )}
          {docs.length > 0 && (
            <ul className="doc-list">
              {docs.map((d) => (
                <li key={d.id}>
                  <PaperIcon category={d.category} />
                  <div className="doc-name">
                    <Link href={`/documents/${d.id}`}>{d.filename}</Link>
                    <span className="quiet">
                      {[
                        translateCategory(d.category),
                        d.pages > 0 ? count(d.pages, "página", "páginas") : "",
                        ...d.tags,
                      ]
                        .filter(Boolean)
                        .join(", ")}
                    </span>
                    {d.failure_code && <span className="doc-failure">{translateFailure(d.failure_code)}</span>}
                  </div>
                  <span className="doc-project">{projectMap.get(d.project_id) ?? "Sin proyecto"}</span>
                  <span className="doc-date">{formatDateCL(d.created_at)}</span>
                  <span className="doc-status">
                    {d.deleted_at ? (
                      <Badge>Eliminado</Badge>
                    ) : statusTone(d.status) === "ok" ? (
                      <span className="sr-only">{translateStatus(d.status)}</span>
                    ) : (
                      <Badge tone={statusTone(d.status)}>{translateStatus(d.status)}</Badge>
                    )}
                  </span>
                  <div className="doc-actions">
                    {d.deleted_at ? (
                      <button type="button" className="btn-ghost btn-sm" onClick={() => void restoreDoc(d.id, d.filename)}>
                        Restaurar
                      </button>
                    ) : (
                      <RowMenu label={`Opciones de ${d.filename}`}>
                        <button
                          type="button"
                          className="btn-ghost btn-sm"
                          aria-label={`Leer de nuevo ${d.filename}`}
                          onClick={() => void processDoc(d.id)}
                        >
                          Leer de nuevo
                        </button>
                        <button
                          type="button"
                          className="btn-ghost btn-sm danger"
                          aria-label={`Eliminar ${d.filename}`}
                          onClick={() => void deleteDoc(d.id, d.filename)}
                        >
                          Eliminar
                        </button>
                      </RowMenu>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </AppShell>
  );
}
