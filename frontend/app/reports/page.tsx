"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { count, fieldLabel, toShown } from "../../lib/fieldLabels";
import { reportErrorMessage, reportFilename } from "../../lib/reports";
import { useWorkspace } from "../../lib/workspace";
import "./reports.css";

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

/** The same as the API's descriptions, in plain words. A template or a part that is not here shows the API's. */
const TEMPLATE_HINTS: Record<string, string> = {
  ejecutivo: "Qué documentos hay, de qué tipo son, cuáles no se pudieron leer y los datos principales de cada uno.",
  vencimientos: "Fechas de vencimiento, de pago y de término, ordenadas según la fecha de corte.",
  financiero: "Los montos de cada documento y el total por moneda.",
  auditoria: "Qué se leyó de cada documento, con cuánta seguridad, qué corrigió una persona y qué falta revisar.",
};
const SECTION_HINTS: Record<string, string> = {
  alcance: "La lista de los que entran en el informe",
  categorias: "Cuántos hay de cada tipo",
  procesamiento: "Cuáles se leyeron y cuáles fallaron",
  campos_clave: "Los principales, si alguien los revisó y de dónde salieron",
  proximos: "Contados desde la fecha de corte: a 30, 60 y 90 días",
  vencidos: "Lo que ya pasó",
  posteriores: "Lo que viene más adelante",
  no_interpretadas: "Datos que deberían ser una fecha y no se entienden como tal",
  montos: "Con su moneda, si alguien lo revisó y de dónde salió",
  totales: "Lo revisado se suma aparte",
  resumen: "De dónde salieron los datos y cuáles se revisaron",
  campos: "Todos, con su seguridad de lectura",
  correcciones: "Lo que una persona corrigió o confirmó",
  pendientes: "Lo que todavía nadie ha mirado",
};

type Format = "pdf" | "docx" | "json";
const MAX_DOCUMENTS = 50;

function todayIso(): string {
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

function cellText(key: string, value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "string") return key === "campo" ? fieldLabel(value) : toShown(value);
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
      setError("No se pudieron cargar los tipos de informe. Vuelve a abrir la página en un momento.");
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
        setNotice("Informe listo: está más abajo, y el archivo JSON quedó en tus descargas.");
        return;
      }
      const blob = await res.blob();
      const filename = reportFilename(res.headers.get("Content-Disposition"), `informe-${template.id}.${format}`);
      saveBlob(blob, filename);
      setNotice(`Informe listo en tus descargas: ${filename}`);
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

  const chosenSections = (template?.sections ?? []).filter((s) => sections.includes(s.id));
  const defaultTitle = template ? `Informe ${template.name.toLowerCase()}` : "Título del informe";

  return (
    <AppShell current="reports" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        title="Informes"
        description="Cada fila dice de qué documento salió y, si se sabe, en qué página está."
      />

      {error && (
        <AlertBanner tone="danger" role="alert">
          {error}
        </AlertBanner>
      )}
      {notice && <AlertBanner tone="ok">{notice}</AlertBanner>}

      <form className="reports-form" onSubmit={generate}>
        <div className="reports-choices">
          <fieldset>
            <legend>Qué informe necesitas</legend>
            {templates.length === 0 && !error && <p className="quiet">Buscando los tipos de informe.</p>}
            {templates.map((t) => (
              <label key={t.id} className="reports-option">
                <input type="radio" name="template" checked={templateId === t.id} onChange={() => pickTemplate(t.id)} />
                <span>
                  <strong>{t.name}</strong>
                  {TEMPLATE_HINTS[t.id] ?? t.description}
                </span>
              </label>
            ))}
          </fieldset>

          <fieldset>
            <legend>Con qué documentos</legend>
            <div className="reports-scope">
              <label className="inline-check">
                <input
                  type="radio"
                  name="scope"
                  checked={scopeKind === "project"}
                  onChange={() => setScopeKind("project")}
                />
                Un proyecto completo
              </label>
              <label className="inline-check">
                <input
                  type="radio"
                  name="scope"
                  checked={scopeKind === "documents"}
                  onChange={() => setScopeKind("documents")}
                />
                Los que yo elija, hasta {MAX_DOCUMENTS}
              </label>
            </div>
            {scopeKind === "project" ? (
              projects.length === 0 ? (
                <EmptyState
                  title="No tienes proyectos a la vista"
                  description="Crea uno, o pide que te den acceso, y vuelve a hacer el informe."
                  action={
                    <Link href="/projects" className="btn btn-secondary">
                      Ir a Proyectos
                    </Link>
                  }
                />
              ) : (
                <label className="reports-project">
                  <span className="sr-only">Proyecto</span>
                  <select value={projectId} onChange={(e) => setProjectId(e.target.value)}>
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
                title="Todavía no hay documentos"
                description="Sube los que quieras incluir y vuelve a hacer el informe."
                action={
                  <Link href="/documents" className="btn btn-secondary">
                    Ir a Documentos
                  </Link>
                }
              />
            ) : (
              <>
                <p aria-live="polite">{count(selectedDocs.length, "documento elegido", "documentos elegidos")}</p>
                <div className="reports-docs" role="group" aria-label="Documentos">
                  {docs.map((d) => (
                    <label key={d.id} className="inline-check">
                      <input
                        type="checkbox"
                        checked={selectedDocs.includes(d.id)}
                        disabled={!selectedDocs.includes(d.id) && selectedDocs.length >= MAX_DOCUMENTS}
                        onChange={() => toggleDoc(d.id)}
                      />
                      <span>
                        {d.filename} <span className="quiet">{projectName(d.project_id)}</span>
                      </span>
                    </label>
                  ))}
                </div>
              </>
            )}
          </fieldset>

          <fieldset>
            <legend>Qué partes incluir</legend>
            <div className="reports-parts">
              {(template?.sections ?? []).map((s) => (
                <label key={s.id} className="reports-option">
                  <input type="checkbox" checked={sections.includes(s.id)} onChange={() => toggleSection(s.id)} />
                  <span>
                    <strong>{s.title}</strong>
                    {SECTION_HINTS[s.id] ?? s.description}
                  </span>
                </label>
              ))}
            </div>
            {template && sections.length === 0 && <p>Marca al menos una parte.</p>}
          </fieldset>

          <fieldset>
            <legend>Título, fecha y notas</legend>
            <div className="reports-details">
              <label>
                Título (opcional)
                <input
                  type="text"
                  value={title}
                  maxLength={160}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder={defaultTitle}
                />
              </label>
              <label>
                Fecha de corte
                <input type="date" value={cutoff} onChange={(e) => setCutoff(e.target.value)} />
              </label>
              <label className="reports-notes">
                Notas tuyas (opcional). Van aparte, para que no se confundan con lo que dicen los documentos.
                <textarea value={notes} maxLength={4000} rows={3} onChange={(e) => setNotes(e.target.value)} />
              </label>
            </div>
          </fieldset>
        </div>

        <aside className="reports-side" aria-label="Tu informe">
          <div className="reports-sheet">
            <h2>{title.trim() || defaultTitle}</h2>
            <p>
              {scopeKind === "project"
                ? projectName(projectId) || "Falta elegir un proyecto"
                : selectedDocs.length > 0
                  ? count(selectedDocs.length, "documento", "documentos")
                  : "Falta elegir los documentos"}
              {cutoff && (
                <>
                  , al <span className="printed">{toShown(cutoff)}</span>
                </>
              )}
            </p>
            {notes.trim() && <p className="reports-sheet-notes">{notes}</p>}
            {chosenSections.length > 0 ? (
              <ol>
                {chosenSections.map((s) => (
                  <li key={s.id}>{s.title}</li>
                ))}
              </ol>
            ) : (
              <p>Sin partes elegidas</p>
            )}
            {template && <p className="reports-disclaimer">{template.disclaimer}</p>}
          </div>
          <div className="reports-get">
            <label>
              Formato
              <select value={format} onChange={(e) => setFormat(e.target.value as Format)}>
                <option value="pdf">PDF</option>
                <option value="docx">Word (DOCX)</option>
                <option value="json">Verlo aquí (JSON)</option>
              </select>
            </label>
            <button type="submit" disabled={!canSubmit}>
              {busy ? "Haciendo el informe" : "Hacer informe"}
            </button>
          </div>
        </aside>
      </form>

      {preview && (
        <section className="panel stack reports-preview" aria-label="Vista previa del informe">
          <div>
            <h2>{preview.title}</h2>
            <p className="quiet">
              {preview.template_name},{" "}
              {preview.scope.kind === "project" ? `proyecto ${preview.scope.project_name ?? ""}` : "documentos elegidos"},{" "}
              {count(preview.scope.documents, "documento", "documentos")}, al {toShown(preview.cutoff_date)}.
              {preview.scope.truncated && ` Hay más documentos: se incluyen los ${preview.scope.limit} más recientes.`}
            </p>
          </div>
          {preview.notes && (
            <div className="card">
              <h3>Tus notas</h3>
              <p className="reports-sheet-notes">{preview.notes}</p>
            </div>
          )}
          {preview.sections.map((section) => (
            <div key={section.id} className="stack">
              <h3>{section.title}</h3>
              {section.blocks.map((block, idx) =>
                block.type === "paragraph" ? (
                  <p key={idx}>{block.text}</p>
                ) : (
                  <div key={idx} className="table-wrap" tabIndex={0} role="region" aria-label={`Tabla: ${section.title}`}>
                    <table>
                      <thead>
                        <tr>
                          {block.columns.map((c) => (
                            <th key={c.key} scope="col">
                              {c.label}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {block.items.map((item, rowIdx) => (
                          <tr key={rowIdx}>
                            {block.columns.map((c) => (
                              <td key={c.key} className="printed">
                                {cellText(c.key, item[c.key])}
                              </td>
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
          <p className="quiet">{preview.disclaimer}</p>
        </section>
      )}
    </AppShell>
  );
}
