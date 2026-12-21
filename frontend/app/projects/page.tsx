"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { useWorkspace } from "../../lib/workspace";

type Project = { id: string; name: string; description: string | null };
type Member = { user_id: string; email: string; role: string };
type ProjectAccess = { user_id: string; email: string; access: string };

export default function ProjectsPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [projects, setProjects] = useState<Project[]>([]);
  const [orgMembers, setOrgMembers] = useState<Member[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState("");
  const [projectAccess, setProjectAccess] = useState<ProjectAccess[]>([]);
  const [summaryOut, setSummaryOut] = useState<string | null>(null);

  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [grantUserId, setGrantUserId] = useState("");
  const [grantAccess, setGrantAccess] = useState<"read" | "write">("read");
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

  const load = useCallback(async () => {
    if (!orgId) return;
    const [pRes, mRes] = await Promise.all([
      api(`/api/v1/projects?organization_id=${orgId}`),
      api(`/api/v1/members?organization_id=${orgId}`),
    ]);
    if (pRes.ok) {
      const list = (await pRes.json()) as Project[];
      setProjects(list);
      if (list.length > 0) {
        setSelectedProjectId((prev) => (prev && list.some((p) => p.id === prev) ? prev : list[0].id));
      } else {
        setSelectedProjectId("");
      }
    }
    if (mRes.ok) {
      const members = (await mRes.json()) as Member[];
      setOrgMembers(members);
      if (members.length > 0 && !grantUserId) setGrantUserId(members[0].user_id);
    }
  }, [orgId, grantUserId]);

  const loadAccess = useCallback(async () => {
    if (!orgId || !selectedProjectId) {
      setProjectAccess([]);
      return;
    }
    const res = await api(`/api/v1/projects/${selectedProjectId}/members?organization_id=${orgId}`);
    if (res.ok) {
      setProjectAccess((await res.json()) as ProjectAccess[]);
    }
  }, [orgId, selectedProjectId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  useEffect(() => {
    void Promise.resolve().then(loadAccess);
  }, [loadAccess]);

  async function createProject(e: FormEvent) {
    e.preventDefault();
    if (!orgId || !name.trim()) return;
    setError(null);
    setNotice(null);
    const params = new URLSearchParams({
      organization_id: orgId,
      name: name.trim(),
    });
    if (description.trim()) params.set("description", description.trim());
    const res = await api(`/api/v1/projects?${params.toString()}`, { method: "POST" });
    if (!res.ok) {
      setError("No se pudo crear el proyecto.");
      return;
    }
    setName("");
    setDescription("");
    setNotice("Proyecto creado correctamente.");
    await load();
  }

  async function saveMemberAccess(e: FormEvent) {
    e.preventDefault();
    if (!orgId || !selectedProjectId || !grantUserId) return;
    setError(null);
    const res = await api(
      `/api/v1/projects/${selectedProjectId}/members?organization_id=${orgId}`,
      {
        method: "PUT",
        body: JSON.stringify({ user_id: grantUserId, access: grantAccess }),
      },
    );
    if (!res.ok) {
      setError("No se pudo actualizar el permiso del proyecto.");
      return;
    }
    setNotice("Permiso por proyecto guardado.");
    await loadAccess();
  }

  async function revokeAccess(userId: string) {
    if (!orgId || !selectedProjectId) return;
    const res = await api(
      `/api/v1/projects/${selectedProjectId}/members/${userId}?organization_id=${orgId}`,
      { method: "DELETE" },
    );
    if (res.ok) {
      setNotice("Permiso específico revocado.");
      await loadAccess();
    }
  }

  async function summarizeSelected() {
    if (!orgId || !selectedProjectId) return;
    setError(null);
    const res = await api(
      `/api/v1/projects/${selectedProjectId}/summarize?organization_id=${orgId}`,
      { method: "POST", body: JSON.stringify({ max_sentences: 6 }) },
    );
    if (!res.ok) {
      setError("No se pudo generar el resumen del expediente.");
      return;
    }
    const data = (await res.json()) as { summary?: string };
    setSummaryOut(data.summary || "Sin contenido procesado suficiente.");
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
    <AppShell current="projects" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Estructura de expedientes"
        title="Proyectos y permisos granulares"
        description="Agrupa documentos por cliente, contrato o causa, controla qué miembros acceden a cada expediente y obtén resúmenes consolidados."
      />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}
      {notice && (
        <div style={{ marginBottom: 14 }}>
          <AlertBanner tone="ok">{notice}</AlertBanner>
        </div>
      )}

      <div className="grid-2">
        <section className="panel stack">
          <h2>Crear proyecto o expediente</h2>
          <form onSubmit={createProject}>
            <label>
              Nombre del proyecto
              <input
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Ej. Due Diligence Cliente Norte"
                required
              />
            </label>
            <label>
              Descripción (opcional)
              <input
                type="text"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="Alcance contractual o carpeta tributaria"
              />
            </label>
            <button type="submit">Crear proyecto</button>
          </form>

          <div className="section-head" style={{ marginTop: 8 }}>
            <h2>Proyectos activos</h2>
            <Badge>{projects.length}</Badge>
          </div>
          {projects.length === 0 ? (
            <EmptyState
              title="Sin proyectos registrados"
              description="Crea el primer proyecto para organizar documentos y permisos."
            />
          ) : (
            <ul className="clean-list">
              {projects.map((p) => (
                <li key={p.id}>
                  <div>
                    <button
                      type="button"
                      className="btn-ghost btn-sm"
                      style={{
                        fontWeight: selectedProjectId === p.id ? 700 : 500,
                        color: selectedProjectId === p.id ? "var(--accent)" : "var(--ink-primary)",
                        padding: 0,
                        minHeight: "auto",
                      }}
                      onClick={() => {
                        setSelectedProjectId(p.id);
                        setSummaryOut(null);
                      }}
                    >
                      {p.name}
                    </button>
                    {p.description && (
                      <div style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>{p.description}</div>
                    )}
                  </div>
                  <Link href="/documents" className="btn btn-secondary btn-sm">
                    Documentos
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="panel stack">
          <div className="section-head">
            <h2>Permisos y resumen del proyecto</h2>
            {selectedProjectId && (
              <button type="button" className="btn-secondary btn-sm" onClick={() => void summarizeSelected()}>
                Resumir expediente
              </button>
            )}
          </div>

          {!selectedProjectId ? (
            <EmptyState
              title="Selecciona un proyecto"
              description="Elige un proyecto de la lista para administrar accesos específicos."
            />
          ) : (
            <>
              <form onSubmit={saveMemberAccess}>
                <label>
                  Miembro de la organización
                  <select value={grantUserId} onChange={(e) => setGrantUserId(e.target.value)}>
                    {orgMembers.map((m) => (
                      <option key={m.user_id} value={m.user_id}>
                        {m.email} ({m.role})
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Nivel de acceso al expediente
                  <select
                    value={grantAccess}
                    onChange={(e) => setGrantAccess(e.target.value as "read" | "write")}
                  >
                    <option value="read">Lectura y consulta</option>
                    <option value="write">Lectura y carga documental</option>
                  </select>
                </label>
                <button type="submit">Asignar acceso al proyecto</button>
              </form>

              <div>
                <h3 style={{ fontSize: 13.5, marginBottom: 8 }}>Accesos asignados</h3>
                {projectAccess.length === 0 ? (
                  <p style={{ fontSize: 12.5, color: "var(--ink-tertiary)" }}>
                    Aplica el rol general de la organización (propietarios y administradores tienen acceso completo).
                  </p>
                ) : (
                  <ul className="clean-list">
                    {projectAccess.map((a) => (
                      <li key={a.user_id}>
                        <span>
                          {a.email} <Badge>{a.access}</Badge>
                        </span>
                        <button
                          type="button"
                          className="btn-ghost btn-sm"
                          style={{ color: "var(--danger)" }}
                          onClick={() => void revokeAccess(a.user_id)}
                        >
                          Revocar
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              {summaryOut && (
                <div className="page-card">
                  <strong>Resumen consolidado del proyecto</strong>
                  <pre>{summaryOut}</pre>
                </div>
              )}
            </>
          )}
        </section>
      </div>
    </AppShell>
  );
}
