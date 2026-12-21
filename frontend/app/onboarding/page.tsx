"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { useWorkspace } from "../../lib/workspace";

type ProjectRow = { id: string; name: string };
type SchemaTemplate = {
  id: string;
  name: string;
  description?: string;
  json_schema: Record<string, unknown>;
};

export default function OnboardingPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [mfaEnabled, setMfaEnabled] = useState(false);

  const [projects, setProjects] = useState<ProjectRow[]>([]);
  const [templates, setTemplates] = useState<SchemaTemplate[]>([]);
  const [docsCount, setDocsCount] = useState(0);

  const [projectName, setProjectName] = useState("Expediente inicial");
  const [selectedProjectId, setSelectedProjectId] = useState("");
  const [selectedTemplateId, setSelectedTemplateId] = useState("dte_cl");
  const [file, setFile] = useState<File | null>(null);

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    void api("/api/v1/auth/me").then(async (res) => {
      if (res.ok) {
        const me = (await res.json()) as { email?: string; mfa_enabled?: boolean };
        if (me.email) setUserEmail(me.email);
        setMfaEnabled(Boolean(me.mfa_enabled));
      }
    });
  }, []);

  const loadWorkspace = useCallback(async () => {
    if (!orgId) return;
    const [projRes, tplRes, docRes] = await Promise.all([
      api(`/api/v1/projects?organization_id=${orgId}`),
      api(`/api/v1/schemas/templates?organization_id=${orgId}`),
      api(`/api/v1/documents?organization_id=${orgId}`),
    ]);
    if (projRes.ok) {
      const list = (await projRes.json()) as ProjectRow[];
      setProjects(list);
      if (list.length > 0 && !selectedProjectId) {
        setSelectedProjectId(list[0].id);
      }
    }
    if (tplRes.ok) {
      setTemplates((await tplRes.json()) as SchemaTemplate[]);
    }
    if (docRes.ok) {
      const list = (await docRes.json()) as unknown[];
      setDocsCount(list.length);
    }
  }, [orgId, selectedProjectId]);

  useEffect(() => {
    void Promise.resolve().then(loadWorkspace);
  }, [loadWorkspace]);

  async function createProject(e: FormEvent) {
    e.preventDefault();
    if (!orgId || !projectName.trim()) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api(
        `/api/v1/projects?organization_id=${orgId}&name=${encodeURIComponent(projectName.trim())}`,
        { method: "POST" },
      );
      if (!res.ok) {
        setError("No se pudo crear el proyecto inicial.");
        return;
      }
      const created = (await res.json()) as ProjectRow;
      setSelectedProjectId(created.id);
      setNotice(`Proyecto "${created.name}" creado correctamente.`);
      await loadWorkspace();
    } finally {
      setBusy(false);
    }
  }

  async function applyTemplate(e: FormEvent) {
    e.preventDefault();
    if (!orgId) return;
    const tpl = templates.find((t) => t.id === selectedTemplateId);
    if (!tpl) {
      setError("Selecciona una plantilla válida.");
      return;
    }
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const q = new URLSearchParams({
        organization_id: orgId,
        name: tpl.name,
      });
      if (selectedProjectId) q.set("project_id", selectedProjectId);
      const res = await api(`/api/v1/schemas?${q.toString()}`, {
        method: "POST",
        body: JSON.stringify(tpl.json_schema),
      });
      if (!res.ok) {
        setError("No se pudo activar la plantilla de esquema.");
        return;
      }
      setNotice(`Esquema "${tpl.name}" creado y asignado al proyecto.`);
    } finally {
      setBusy(false);
    }
  }

  async function uploadFirstDocument(e: FormEvent) {
    e.preventDefault();
    if (!orgId || !selectedProjectId || !file) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const form = new FormData();
      form.append("file", file);
      const res = await api(
        `/api/v1/documents?organization_id=${orgId}&project_id=${selectedProjectId}`,
        {
          method: "POST",
          body: form,
        },
      );
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: string };
        setError(body.detail || "No se pudo cargar el documento.");
        return;
      }
      setNotice("Documento cargado y encolado para procesamiento automático.");
      await loadWorkspace();
    } finally {
      setBusy(false);
    }
  }

  if (ready && !authenticated) {
    return (
      <div className="auth-shell">
        <div className="auth-card">
          <h1>Sesión requerida</h1>
          <p>Inicia sesión para completar la configuración inicial de tu organización.</p>
          <Link href="/login" className="btn">
            Iniciar sesión
          </Link>
        </div>
      </div>
    );
  }

  return (
    <AppShell current="dashboard" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Incorporación guiada"
        title="Puesta en marcha de tu espacio"
        description="Configura tu seguridad, crea un expediente inicial, activa un esquema de extracción y procesa tu primer documento."
        actions={
          <Link href="/dashboard" className="btn btn-secondary">
            Volver al panel
          </Link>
        }
      />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}
      {notice && <AlertBanner tone="ok">{notice}</AlertBanner>}

      <div className="grid-2" style={{ marginTop: 12 }}>
        <section className="panel stack">
          <div className="section-head">
            <h2>1. Organización y verificación en dos pasos</h2>
            <Badge tone={mfaEnabled ? "ok" : "warn"}>
              {mfaEnabled ? "MFA activo" : "Opcional"}
            </Badge>
          </div>
          <p style={{ fontSize: 13 }}>
            Tu espacio opera aislado por organización. Recomendamos activar MFA TOTP en cuentas con permisos de administración.
          </p>
          <div className="toolbar">
            <Link href="/settings" className="btn btn-secondary btn-sm">
              Configurar MFA y organizaciones
            </Link>
            <Link href="/members" className="btn btn-ghost btn-sm">
              Invitar miembros
            </Link>
          </div>
        </section>

        <section className="panel stack">
          <div className="section-head">
            <h2>2. Crear proyecto o expediente</h2>
            <Badge tone={projects.length > 0 ? "ok" : "neutral"}>
              {projects.length} proyecto(s)
            </Badge>
          </div>
          <form onSubmit={createProject} className="stack">
            <label>
              Nombre del proyecto
              <input
                type="text"
                value={projectName}
                onChange={(e) => setProjectName(e.target.value)}
                required
              />
            </label>
            <button type="submit" disabled={busy || !orgId}>
              Crear proyecto
            </button>
          </form>
        </section>

        <section className="panel stack">
          <div className="section-head">
            <h2>3. Activar esquema JSON de extracción</h2>
            <Badge tone="neutral">Plantillas base</Badge>
          </div>
          <form onSubmit={applyTemplate} className="stack">
            <label>
              Plantilla recomendada
              <select
                value={selectedTemplateId}
                onChange={(e) => setSelectedTemplateId(e.target.value)}
              >
                {templates.length === 0 ? (
                  <option value="dte_cl">Factura / DTE Chile (dte_cl)</option>
                ) : (
                  templates.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.name} ({t.id})
                    </option>
                  ))
                )}
              </select>
            </label>
            <button type="submit" className="btn-secondary" disabled={busy || templates.length === 0}>
              Activar esquema en proyecto
            </button>
          </form>
        </section>

        <section className="panel stack">
          <div className="section-head">
            <h2>4. Subir primer documento</h2>
            <Badge tone={docsCount > 0 ? "ok" : "neutral"}>
              {docsCount} documento(s)
            </Badge>
          </div>
          <form onSubmit={uploadFirstDocument} className="stack">
            <label>
              Proyecto destino
              <select
                value={selectedProjectId}
                onChange={(e) => setSelectedProjectId(e.target.value)}
                required
              >
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Archivo (PDF, Word, Excel, PowerPoint, CSV o imagen)
              <input
                type="file"
                onChange={(e) => setFile(e.target.files?.[0] ?? null)}
                required
              />
            </label>
            <div className="toolbar">
              <button type="submit" disabled={busy || !selectedProjectId || !file}>
                Subir y procesar
              </button>
              {docsCount > 0 && (
                <Link href="/assistant" className="btn btn-secondary">
                  Consultar en DocMind Assistant
                </Link>
              )}
            </div>
          </form>
        </section>
      </div>
    </AppShell>
  );
}
