"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import RowMenu from "../../components/RowMenu";
import { AlertBanner, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { translateRole } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";
import ConfirmInRow from "../members/ConfirmInRow";
import "./projects.css";

type Project = { id: string; name: string; description: string | null };
type Member = { user_id: string; email: string; role: string };
// The API lists who has access by id; the name comes from the people of the organization.
type ProjectAccess = { user_id: string; email?: string; access: string };

const ACCESS_LABELS: Record<string, string> = { read: "Puede leer", write: "Puede leer y subir" };

export default function ProjectsPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [projects, setProjects] = useState<Project[]>([]);
  const [orgMembers, setOrgMembers] = useState<Member[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState("");
  // Which project the list belongs to: null until the list of the open one has arrived.
  const [accessList, setAccessList] = useState<{ projectId: string; rows: ProjectAccess[] } | null>(null);
  const [revoking, setRevoking] = useState<string | null>(null);
  const [summaryOut, setSummaryOut] = useState<string | null>(null);

  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [grantUserId, setGrantUserId] = useState("");
  const [grantAccess, setGrantAccess] = useState<"read" | "write">("read");
  const [loaded, setLoaded] = useState(false);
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
    setLoaded(true);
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
      setAccessList(null);
      return;
    }
    const res = await api(`/api/v1/projects/${selectedProjectId}/members?organization_id=${orgId}`);
    if (res.ok) {
      setAccessList({ projectId: selectedProjectId, rows: (await res.json()) as ProjectAccess[] });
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
      setError("No se pudo crear el proyecto. Prueba de nuevo en un momento.");
      return;
    }
    setName("");
    setDescription("");
    setNotice(`Proyecto "${name.trim()}" creado.`);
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
      setError("No se pudo dar el acceso. Solo un administrador puede hacerlo.");
      return;
    }
    setNotice("Acceso guardado.");
    await loadAccess();
  }

  /** Null when it worked, or why it did not. */
  async function revokeAccess(userId: string): Promise<string | null> {
    if (!orgId || !selectedProjectId) return null;
    setError(null);
    setNotice(null);
    const res = await api(
      `/api/v1/projects/${selectedProjectId}/members/${userId}?organization_id=${orgId}`,
      { method: "DELETE" },
    );
    if (!res.ok) return "No se pudo quitar el acceso. Solo un administrador puede hacerlo.";
    setRevoking(null);
    setNotice("Acceso quitado.");
    await loadAccess();
    return null;
  }

  async function summarizeSelected() {
    if (!orgId || !selectedProjectId) return;
    setError(null);
    const res = await api(
      `/api/v1/projects/${selectedProjectId}/summarize?organization_id=${orgId}`,
      { method: "POST", body: JSON.stringify({ max_sentences: 6 }) },
    );
    if (!res.ok) {
      setError("No se pudo resumir el proyecto. Prueba de nuevo en un momento.");
      return;
    }
    const data = (await res.json()) as { summary?: string };
    setSummaryOut(data.summary || "Este proyecto todavía no tiene documentos leídos que se puedan resumir.");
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

  const selected = projects.find((p) => p.id === selectedProjectId);
  const access = accessList?.projectId === selectedProjectId ? accessList.rows : null;
  const emailOf = (a: ProjectAccess) =>
    a.email ?? orgMembers.find((m) => m.user_id === a.user_id)?.email ?? "Una persona que ya no está en la lista";

  return (
    <AppShell current="projects" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader title="Proyectos" />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}
      {notice && <AlertBanner tone="ok">{notice}</AlertBanner>}

      <div className="projects-page">
        <div className="stack projects-side">
          {projects.length > 0 && (
            <ul className="clean-list projects-list" aria-label="Proyectos">
              {projects.map((p) => (
                <li key={p.id} className={p.id === selectedProjectId ? "current" : undefined}>
                  <button
                    type="button"
                    className="btn-ghost"
                    aria-pressed={p.id === selectedProjectId}
                    onClick={() => {
                      setSelectedProjectId(p.id);
                      setSummaryOut(null);
                      setRevoking(null);
                    }}
                  >
                    {p.name}
                  </button>
                </li>
              ))}
            </ul>
          )}
          {!loaded && <p className="quiet">Buscando los proyectos</p>}

          {/* Open while there is nothing else to do here. */}
          <details
            className="new-project"
            key={loaded && projects.length === 0 ? "first" : "more"}
            open={loaded && projects.length === 0}
          >
            <summary>Crear un proyecto</summary>
            <form onSubmit={createProject} className="projects-new">
              <label>
                Nombre del cliente, la causa o el mes
                <input
                  type="text"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Ferretería El Roble"
                  required
                />
              </label>
              <label>
                De qué se trata (opcional)
                <input
                  type="text"
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="Compras y ventas de 2026"
                />
              </label>
              <button type="submit" className="btn-secondary">
                Crear proyecto
              </button>
            </form>
          </details>
        </div>

        {!selected ? (
          loaded && (
            <EmptyState
              title="Todavía no hay proyectos"
              description="Crea el primero. Si ya hay y no los ves, pídele acceso a un administrador."
            />
          )
        ) : (
          <section className="stack projects-open" aria-label={selected.name}>
            <div className="section-head">
              <div>
                <h2>{selected.name}</h2>
                {selected.description && <p>{selected.description}</p>}
              </div>
              <div className="toolbar">
                <button type="button" className="btn-ghost" onClick={() => void summarizeSelected()}>
                  Resumir
                </button>
                <Link href={`/documents?project_id=${selected.id}`} className="btn">
                  Ver sus documentos
                </Link>
              </div>
            </div>

            {summaryOut && (
              <div className="projects-summary" role="status">
                <p>{summaryOut}</p>
                <p className="quiet">Toma hasta los 25 documentos más nuevos.</p>
              </div>
            )}

            <div className="panel stack">
              <h3>Quién lo ve</h3>
              {/* Only an administrator gets this list; the rest are not told who is on it. */}
              {orgMembers.length === 0 ? (
                loaded && <p>Para dar o quitar acceso, pídeselo a un administrador.</p>
              ) : (
                <>
                  {access && (
                    <p>
                      {access.length > 0
                        ? "Además de los propietarios y administradores:"
                        : "Solo los propietarios y administradores."}
                    </p>
                  )}
                  {access && access.length > 0 && (
                    <ul className="clean-list projects-access">
                      {access.map((a) => (
                        <li key={a.user_id}>
                          <strong>{emailOf(a)}</strong>
                          <span className="quiet">{ACCESS_LABELS[a.access] ?? a.access}</span>
                          <RowMenu label={`Opciones de ${emailOf(a)}`}>
                            <button
                              type="button"
                              className="btn-ghost danger"
                              aria-label={`Quitar acceso a ${emailOf(a)}`}
                              onClick={() => setRevoking(a.user_id)}
                            >
                              Quitar acceso
                            </button>
                          </RowMenu>
                          {revoking === a.user_id && (
                            <ConfirmInRow
                              question={`¿Quitar a ${emailOf(a)} el acceso a este proyecto?`}
                              action="Quitar acceso"
                              onConfirm={() => revokeAccess(a.user_id)}
                              onCancel={() => setRevoking(null)}
                            />
                          )}
                        </li>
                      ))}
                    </ul>
                  )}
                  <details className="more-filters">
                    <summary>Dar acceso</summary>
                    <form onSubmit={saveMemberAccess} className="projects-grant">
                      <label>
                        Persona
                        <select value={grantUserId} onChange={(e) => setGrantUserId(e.target.value)}>
                          {orgMembers.map((m) => (
                            <option key={m.user_id} value={m.user_id}>
                              {m.email} ({translateRole(m.role).toLowerCase()})
                            </option>
                          ))}
                        </select>
                      </label>
                      <label>
                        Puede
                        <select value={grantAccess} onChange={(e) => setGrantAccess(e.target.value as "read" | "write")}>
                          <option value="read">Leer y preguntar</option>
                          <option value="write">Leer, preguntar y subir</option>
                        </select>
                      </label>
                      <button type="submit" className="btn-secondary">
                        Dar acceso
                      </button>
                    </form>
                  </details>
                </>
              )}
            </div>
          </section>
        )}
      </div>
    </AppShell>
  );
}
