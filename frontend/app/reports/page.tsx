"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { reportErrorMessage, reportFilename } from "../../lib/reports";
import { useWorkspace } from "../../lib/workspace";

type SectionInfo = { id: string; title: string; description: string };
type TemplateInfo = {
  id: string;
  name: string;
  description: string;
  disclaimer: string;
  sections: SectionInfo[];
};
type Project = { id: string; name: string };
type DocRow = { id: string; filename: string; project_id: string; status: string | null };

type Column = { key: string; label: string };
type Block =
  | { type: "paragraph"; text: string }
  | { type: "table"; columns: Column[]; items: Record<string, unknown>[]; total_items: number; truncated: boolean };
type ReportSection = { id: string; title: string; empty: boolean; blocks: Block[] };
type ReportJson = {
  title: string;
  template_name: string;
  notes: string;
  cutoff_date: string;
  generated_at: string;
  disclaimer: string;
  scope: { kind: string; project_name: string | null; documents: number; truncated: boolean; limit: number };
  sections: ReportSection[];
};

type Format = "pdf" | "docx" | "json";
const MAX_DOCUMENTS = 50;

function todayIso(): string {
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

function cellText(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return JSON.stringify(value);
}

function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export default function ReportsPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [templates, setTemplates] = useState<TemplateInfo[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [docs, setDocs] = useState<DocRow[]>([]);
  const [templateId, setTemplateId] = useState("ejecutivo");
  const [sections, setSections] = useState<string[]>([]);
  const [scopeKind, setScopeKind] = useState<"project" | "documents">("project");
  const [projectId, setProjectId] = useState("");
  const [selectedDocs, setSelectedDocs] = useState<string[]>([]);
  const [title, setTitle] = useState("");
  const [notes, setNotes] = useState("");
  const [cutoff, setCutoff] = useState(todayIso);
  const [format, setFormat] = useState<Format>("pdf");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [preview, setPreview] = useState<ReportJson | null>(null);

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
    const [tRes, pRes, dRes] = await Promise.all([
      api(`/api/v1/reports/templates?organization_id=${orgId}`),
      api(`/api/v1/projects?organization_id=${orgId}`),
      api(`/api/v1/documents?organization_id=${orgId}`),
    ]);
    if (!tRes.ok) {
      setError("No se pudieron cargar las plantillas de informe.");
      return;
    }
    const tList = (await tRes.json()) as TemplateInfo[];
    setTemplates(tList);
    setSections((prev) => (prev.length ? prev : (tList[0]?.sections ?? []).map((s) => s.id)));
    if (pRes.ok) {
      const pList = (await pRes.json()) as Project[];
      setProjects(pList);
      setProjectId((prev) => (prev && pList.some((p) => p.id === prev) ? prev : (pList[0]?.id ?? "")));
    }
    if (dRes.ok) setDocs((await dRes.json()) as DocRow[]);
  }, [orgId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  const template = useMemo(() => templates.find((t) => t.id === templateId), [templates, templateId]);

  function pickTemplate(id: string) {
    setTemplateId(id);
    const next = templates.find((t) => t.id === id);
    setSections((next?.sections ?? []).map((s) => s.id));
    setPreview(null);
  }

  function toggleSection(id: string) {
    setSections((prev) => (prev.includes(id) ? prev.filter((s) => s !== id) : [...prev, id]));
  }

  function toggleDoc(id: string) {
    setSelectedDocs((prev) => {
      if (prev.includes(id)) return prev.filter((d) => d !== id);
      if (prev.length >= MAX_DOCUMENTS) return prev;
      return [...prev, id];
    });
  }

  const scopeReady = scopeKind === "project" ? Boolean(projectId) : selectedDocs.length > 0;
  const canSubmit = Boolean(orgId && template && sections.length > 0 && scopeReady && !busy);

  async function generate(e: FormEvent) {
    e.preventDefault();
    if (!canSubmit || !template) return;
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const body = {
        template: template.id,
        sections,
        title: title.trim(),
        notes,
        cutoff_date: cutoff || undefined,
        format,
        ...(scopeKind === "project" ? { project_id: projectId } : { document_ids: selectedDocs }),
      };
      const res = await api(`/api/v1/reports?organization_id=${orgId}`, {
        method: "POST",
        body: JSON.stringify(body),
      });
      if (!res.ok) {
        const data = (await res.json().catch(() => ({}))) as { detail?: unknown };
        setError(reportErrorMessage(res.status, data.detail));
        return;
      }
      if (format === "json") {
        const data = (await res.json()) as ReportJson;
        setPreview(data);
        saveBlob(
          new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }),
          `informe-${template.id}-${data.cutoff_date}.json`,
        );
        setNotice("Informe generado: vista previa abajo y archivo JSON descargado.");
        return;
      }
      const blob = await res.blob();
      const filename = reportFilename(res.headers.get("Content-Disposition"), `informe-${template.id}.${format}`);
      saveBlob(blob, filename);
      setNotice(`Informe descargado: ${filename}`);
    } catch {
      setError("No se pudo conectar con el servidor para generar el informe.");
    } finally {
      setBusy(false);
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

  const projectName = (id: string) => projects.find((p) => p.id === id)?.name ?? "";

  return (
    <AppShell current="reports" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Informes"
        title="Informes con respaldo documental"
        description="Genera informes en PDF, Word o JSON armados solo con datos de tus documentos: cada fila cita su documento, página y fragmento, o el campo extraído con su verificación."
      />

      {error && (
        <AlertBanner tone="danger" role="alert">
          {error}
        </AlertBanner>
      )}
      {notice && <AlertBanner tone="ok">{notice}</AlertBanner>}

      <form className="stack" onSubmit={generate}>
        <div className="grid-2">
          <section className="panel stack">
            <h2>Plantilla y secciones</h2>
            <label>
              Plantilla
              <select value={templateId} onChange={(e) => pickTemplate(e.target.value)} aria-label="Plantilla">
                {templates.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))}
              </select>
            </label>
            {template && <p style={{ fontSize: 13, color: "var(--ink-tertiary)" }}>{template.description}</p>}
            <fieldset style={{ border: "none", padding: 0, display: "grid", gap: 6 }}>
              <legend style={{ fontSize: 13, fontWeight: 600, marginBottom: 4 }}>Secciones incluidas</legend>
              {(template?.sections ?? []).map((s) => (
                <label key={s.id} className="inline-check" title={s.description}>
                  <input type="checkbox" checked={sections.includes(s.id)} onChange={() => toggleSection(s.id)} />
                  <span>{s.title}</span>
                </label>
              ))}
            </fieldset>
            {sections.length === 0 && (
              <p style={{ fontSize: 13, color: "var(--ink-tertiary)" }}>Marca al menos una sección.</p>
            )}
          </section>

          <section className="panel stack">
            <h2>Alcance</h2>
            <div className="toolbar">
              <label className="inline-check">
                <input
                  type="radio"
                  name="scope"
                  checked={scopeKind === "project"}
                  onChange={() => setScopeKind("project")}
                />
                <span>Un proyecto completo</span>
              </label>
              <label className="inline-check">
                <input
                  type="radio"
                  name="scope"
                  checked={scopeKind === "documents"}
                  onChange={() => setScopeKind("documents")}
                />
                <span>Documentos elegidos (hasta {MAX_DOCUMENTS})</span>
              </label>
            </div>
            {scopeKind === "project" ? (
              projects.length === 0 ? (
                <EmptyState
                  title="Sin proyectos visibles"
                  description="Crea un proyecto o pide acceso a uno para generar informes."
                  action={
                    <Link href="/projects" className="btn btn-secondary">
                      Ir a proyectos
                    </Link>
                  }
                />
              ) : (
                <label>
                  Proyecto
                  <select value={projectId} onChange={(e) => setProjectId(e.target.value)} aria-label="Proyecto">
                    {projects.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                </label>
              )
            ) : docs.length === 0 ? (
              <EmptyState
                title="Sin documentos"
                description="Carga documentos en la biblioteca para incluirlos en un informe."
                action={
                  <Link href="/documents" className="btn btn-secondary">
                    Ir a documentos
                  </Link>
                }
              />
            ) : (
              <>
                <Badge tone="accent">{selectedDocs.length} seleccionados</Badge>
                <div style={{ maxHeight: 260, overflowY: "auto", display: "grid", gap: 6 }}>
                  {docs.map((d) => (
                    <label key={d.id} className="inline-check">
                      <input type="checkbox" checked={selectedDocs.includes(d.id)} onChange={() => toggleDoc(d.id)} />
                      <span>
                        {d.filename}
                        {projectName(d.project_id) && (
                          <span style={{ color: "var(--ink-tertiary)" }}> · {projectName(d.project_id)}</span>
                        )}
                      </span>
                    </label>
                  ))}
                </div>
              </>
            )}
          </section>
        </div>

        <section className="panel stack">
          <h2>Presentación</h2>
          <div className="grid-2">
            <label>
              Título (opcional)
              <input
                type="text"
                value={title}
                maxLength={160}
                onChange={(e) => setTitle(e.target.value)}
                placeholder={template ? `Informe ${template.name.toLowerCase()}` : "Título del informe"}
              />
            </label>
            <label>
              Fecha de corte
              <input type="date" value={cutoff} onChange={(e) => setCutoff(e.target.value)} />
            </label>
          </div>
          <label>
            Notas (opcional; se muestran como texto tuyo, separado de los datos de los documentos)
            <textarea value={notes} maxLength={4000} rows={3} onChange={(e) => setNotes(e.target.value)} />
          </label>
          <div className="toolbar">
            <label>
              Formato
              <select value={format} onChange={(e) => setFormat(e.target.value as Format)} aria-label="Formato">
                <option value="pdf">PDF</option>
                <option value="docx">Word (DOCX)</option>
                <option value="json">JSON con vista previa</option>
              </select>
            </label>
            <button type="submit" disabled={!canSubmit}>
              {busy ? "Generando..." : "Generar informe"}
            </button>
          </div>
          {template && <p style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>{template.disclaimer}</p>}
        </section>
      </form>

      {preview && (
        <section className="panel stack" aria-label="Vista previa del informe">
          <div className="section-head">
            <h2>{preview.title}</h2>
            <Badge>{preview.template_name}</Badge>
          </div>
          <p style={{ fontSize: 13, color: "var(--ink-tertiary)" }}>
            {preview.scope.kind === "project" ? `Proyecto ${preview.scope.project_name ?? ""}` : "Documentos elegidos"} ·{" "}
            {preview.scope.documents} documento(s) · corte {preview.cutoff_date}
            {preview.scope.truncated && ` · se incluyen los ${preview.scope.limit} más recientes`}
          </p>
          {preview.notes && (
            <div className="page-card">
              <strong>Notas del usuario</strong>
              <pre style={{ whiteSpace: "pre-wrap" }}>{preview.notes}</pre>
            </div>
          )}
          {preview.sections.map((section) => (
            <div key={section.id} className="stack">
              <h3 style={{ fontSize: 15 }}>
                {section.title} {section.empty && <Badge tone="warn">Sin datos</Badge>}
              </h3>
              {section.blocks.map((block, idx) =>
                block.type === "paragraph" ? (
                  <p key={idx} style={{ fontSize: 13 }}>
                    {block.text}
                  </p>
                ) : (
                  <div key={idx} className="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          {block.columns.map((c) => (
                            <th key={c.key}>{c.label}</th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {block.items.map((item, rowIdx) => (
                          <tr key={rowIdx}>
                            {block.columns.map((c) => (
                              <td key={c.key}>{cellText(item[c.key])}</td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ),
              )}
            </div>
          ))}
        </section>
      )}
    </AppShell>
  );
}
