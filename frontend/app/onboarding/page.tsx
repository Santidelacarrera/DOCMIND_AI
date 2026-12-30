"use client";

import Link from "next/link";
import { FormEvent, ReactNode, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import FilePicker from "../../components/FilePicker";
import { PenTick } from "../../components/PenMark";
import { AlertBanner, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { count } from "../../lib/fieldLabels";
import { formatBytesCL, translateFailure } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";
import "./onboarding.css";

type ProjectRow = { id: string; name: string };
type SchemaTemplate = {
  id: string;
  name: string;
  description?: string;
  json_schema: Record<string, unknown>;
};

// The built-in templates, as an office calls them. The API names them in English.
const TEMPLATES: Record<string, { name: string; reads: string }> = {
  dte_cl: {
    name: "Facturas y boletas chilenas",
    reads: "Tipo de documento, folio, fecha, emisor y receptor con su RUT, neto, IVA y total.",
  },
  invoice: {
    name: "Facturas de otros países",
    reads: "Número, fechas, quién emite, quién compra, moneda, subtotal, impuesto y total.",
  },
  contract: {
    name: "Contratos",
    reads: "Título, inicio y término, la otra parte, monto, forma de pago, aviso de término y ley que lo rige.",
  },
  policy: {
    name: "Pólizas de seguro",
    reads: "Número, aseguradora, asegurado, vigencia, cobertura, deducible y prima.",
  },
  receipt: {
    name: "Comprobantes de gasto",
    reads: "Número, fecha, comercio, medio de pago, moneda y total.",
  },
};

export default function OnboardingPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [mfaEnabled, setMfaEnabled] = useState(false);

  const [projects, setProjects] = useState<ProjectRow[]>([]);
  const [templates, setTemplates] = useState<SchemaTemplate[]>([]);
  const [docsCount, setDocsCount] = useState(0);
  const [loaded, setLoaded] = useState(false);
  const [templateSet, setTemplateSet] = useState<string | null>(null);

  const [projectName, setProjectName] = useState("");
  const [selectedProjectId, setSelectedProjectId] = useState("");
  const [selectedTemplateId, setSelectedTemplateId] = useState("dte_cl");
  const [file, setFile] = useState<File | null>(null);

  const [busy, setBusy] = useState(false);
  // What happened, shown inside the step it belongs to.
  const [error, setError] = useState<{ step: number; text: string } | null>(null);
  const [notice, setNotice] = useState<{ step: number; text: string } | null>(null);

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
    setLoaded(true);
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
        setError({ step: 1, text: "No se pudo crear el proyecto. Prueba de nuevo en un momento." });
        return;
      }
      const created = (await res.json()) as ProjectRow;
      setSelectedProjectId(created.id);
      setProjectName("");
      setNotice({ step: 1, text: `Proyecto "${created.name}" creado.` });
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
      setError({ step: 2, text: "Elige qué papeles te llegan." });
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
        setError({ step: 2, text: "No se pudo guardar. Prueba de nuevo en un momento." });
        return;
      }
      setTemplateSet(TEMPLATES[tpl.id]?.name ?? tpl.name);
      setNotice({ step: 2, text: "Anotado. Después lo puedes cambiar en Datos a extraer." });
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
        setError({
          step: 3,
          text:
            body.detail === "DUPLICATE_DOCUMENT"
              ? "Ese documento ya está subido."
              : body.detail
                ? translateFailure(body.detail)
                : "No se pudo subir. Prueba de nuevo en un momento.",
        });
        return;
      }
      setFile(null);
      setNotice({ step: 3, text: "Subido. Ya se está leyendo." });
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
          <p>Inicia sesión para seguir con tus primeros pasos.</p>
          <Link href="/login" className="btn">
            Iniciar sesión
          </Link>
        </div>
      </div>
    );
  }

  const says = (step: number) => (
    <>
      {error?.step === step && <AlertBanner tone="danger" role="alert">{error.text}</AlertBanner>}
      {notice?.step === step && <AlertBanner tone="ok">{notice.text}</AlertBanner>}
    </>
  );
  const chosen = templates.find((t) => t.id === selectedTemplateId);
  const project = projects.find((p) => p.id === selectedProjectId);

  const projectForm = (
    <form onSubmit={createProject}>
      <label>
        Nombre del proyecto
        <input
          type="text"
          value={projectName}
          onChange={(e) => setProjectName(e.target.value)}
          placeholder="Ferretería El Roble"
          required
        />
      </label>
      <button type="submit" disabled={busy || !orgId}>
        Crear proyecto
      </button>
    </form>
  );

  const uploadForm = (
    <form onSubmit={uploadFirstDocument}>
      {projects.length > 1 && (
        <label>
          Guardar en
          <select value={selectedProjectId} onChange={(e) => setSelectedProjectId(e.target.value)} required>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </label>
      )}
      <FilePicker
        label="Archivo"
        button={file ? "Cambiar archivo" : "Elegir archivo"}
        onPick={(files) => setFile(files?.[0] ?? null)}
      >
        {file ? (
          <span className="onboarding-file">
            <span className="printed">{file.name}</span>, {formatBytesCL(file.size)}
          </span>
        ) : (
          <span>PDF, Word, Excel, PowerPoint, CSV o una foto</span>
        )}
      </FilePicker>
      <button type="submit" disabled={busy || !selectedProjectId || !file}>
        {busy ? "Un momento" : "Subir documento"}
      </button>
    </form>
  );

  const hasProject = projects.length > 0;
  const hasDocuments = docsCount > 0;
  // The step to do now is the open one; with a document inside there is nothing left to ask for.
  const now = !loaded || hasDocuments ? 0 : !hasProject ? 1 : !templateSet ? 2 : 3;

  const steps: Array<{ title: string; done: boolean; body: ReactNode }> = [
    {
      title: !hasProject
        ? "Abre un proyecto"
        : projects.length === 1
          ? `Ya tienes el proyecto ${projects[0].name}`
          : `Ya tienes ${count(projects.length, "proyecto", "proyectos")}`,
      done: hasProject,
      body: (
        <>
          {!hasProject && <p>Uno por cliente, por causa o por mes, como lo ordenes tú.</p>}
          {projectForm}
        </>
      ),
    },
    {
      title: templateSet ? `Buscamos los datos de ${templateSet.toLowerCase()}` : "Dinos qué papeles te llegan",
      done: Boolean(templateSet),
      body: (
        <form onSubmit={applyTemplate}>
          <label>
            {project ? `Lo que más llega en ${project.name}` : "Lo que más llega"}
            <select value={selectedTemplateId} onChange={(e) => setSelectedTemplateId(e.target.value)}>
              {templates.length === 0 ? (
                <option value="dte_cl">{TEMPLATES.dte_cl.name}</option>
              ) : (
                templates.map((t) => (
                  <option key={t.id} value={t.id}>
                    {TEMPLATES[t.id]?.name ?? t.name}
                  </option>
                ))
              )}
            </select>
          </label>
          {chosen && TEMPLATES[chosen.id] && <p className="quiet">{TEMPLATES[chosen.id].reads}</p>}
          <button type="submit" disabled={busy || templates.length === 0}>
            Buscar estos datos
          </button>
        </form>
      ),
    },
    {
      title: hasDocuments ? `Ya hay ${count(docsCount, "documento", "documentos")}` : "Sube un documento que conozcas",
      done: hasDocuments,
      body: loaded && !hasProject ? <p>Primero abre un proyecto.</p> : uploadForm,
    },
  ];

  return (
    <AppShell current="dashboard" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader title="Primeros pasos" />

      <div className="onboarding">
        <div>
          <ol className="onboarding-steps">
            {steps.map((step, i) => (
              <li key={i}>
                <span className="onboarding-mark">{step.done ? <PenTick seed={`paso-${i + 1}`} draw /> : i + 1}</span>
                <div>
                  <details open={now === i + 1}>
                    <summary>
                      <h2>{step.title}</h2>
                    </summary>
                    <div className="onboarding-body">{step.body}</div>
                  </details>
                  {says(i + 1)}
                </div>
              </li>
            ))}
          </ol>
          {hasDocuments && (
            <div className="toolbar onboarding-next">
              <Link href="/documents" className="btn">
                Ver lo que leímos
              </Link>
              <Link href="/assistant" className="btn btn-secondary">
                Preguntar algo
              </Link>
            </div>
          )}
        </div>

        <aside className="onboarding-later">
          <h2>Después</h2>
          <p>
            <Link href="/members" className="back-link">
              Invita a quien trabaja contigo
            </Link>
          </p>
          {!mfaEnabled && (
            <p>
              <Link href="/settings" className="back-link">
                Activa la verificación en dos pasos
              </Link>{" "}
              (recomendado)
            </p>
          )}
          <p>
            <Link href="/dashboard" className="back-link">
              Ir al inicio
            </Link>
          </p>
        </aside>
      </div>
    </AppShell>
  );
}
