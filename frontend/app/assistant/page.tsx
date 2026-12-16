"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { formatDateTimeCL } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";

type Project = { id: string; name: string };
type ConversationSummary = { id: string; project_id: string | null; messages: number; updated_at: string };
type Turn = {
  seq: number;
  role: "user" | "assistant";
  text: string;
  abstained?: boolean;
  citations?: Array<{ document_id: string; filename: string; page_number: number; snippet: string }>;
};

export default function AssistantPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [projects, setProjects] = useState<Project[]>([]);
  const [convs, setConvs] = useState<ConversationSummary[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [projectScope, setProjectScope] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [promptText, setPromptText] = useState("");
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

  const loadSidebar = useCallback(async () => {
    if (!orgId) return;
    const [pRes, cRes] = await Promise.all([
      api(`/api/v1/projects?organization_id=${orgId}`),
      api(`/api/v1/conversations?organization_id=${orgId}`),
    ]);
    if (pRes.ok) setProjects((await pRes.json()) as Project[]);
    if (cRes.ok) {
      const list = (await cRes.json()) as ConversationSummary[];
      setConvs(list);
      if (list.length > 0 && !selectedId) setSelectedId(list[0].id);
    }
  }, [orgId, selectedId]);

  const loadThread = useCallback(async () => {
    if (!orgId || !selectedId) {
      setTurns([]);
      return;
    }
    const res = await api(`/api/v1/conversations/${selectedId}?organization_id=${orgId}`);
    if (res.ok) {
      const data = (await res.json()) as { turns?: Turn[] };
      setTurns(data.turns ?? []);
    }
  }, [orgId, selectedId]);

  useEffect(() => {
    void Promise.resolve().then(loadSidebar);
  }, [loadSidebar]);

  useEffect(() => {
    void Promise.resolve().then(loadThread);
  }, [loadThread]);

  async function startNewConversation() {
    if (!orgId) return;
    setError(null);
    const body: Record<string, string> = {};
    if (projectScope) body.project_id = projectScope;
    const res = await api(`/api/v1/conversations?organization_id=${orgId}`, {
      method: "POST",
      body: JSON.stringify(body),
    });
    if (!res.ok) {
      setError("No se pudo iniciar una nueva conversación.");
      return;
    }
    const created = (await res.json()) as ConversationSummary;
    setSelectedId(created.id);
    setTurns([]);
    await loadSidebar();
  }

  async function sendMessage(e: FormEvent) {
    e.preventDefault();
    if (!orgId || !promptText.trim()) return;
    setError(null);
    setBusy(true);
    try {
      let convId = selectedId;
      if (!convId) {
        const body: Record<string, string> = {};
        if (projectScope) body.project_id = projectScope;
        const cRes = await api(`/api/v1/conversations?organization_id=${orgId}`, {
          method: "POST",
          body: JSON.stringify(body),
        });
        if (!cRes.ok) {
          setError("No se pudo crear la conversación.");
          return;
        }
        const created = (await cRes.json()) as ConversationSummary;
        convId = created.id;
        setSelectedId(convId);
      }

      const res = await api(`/api/v1/conversations/${convId}/ask?organization_id=${orgId}`, {
        method: "POST",
        body: JSON.stringify({ question: promptText.trim(), top_k: 6 }),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: string };
        setError(body.detail || "No se pudo consultar a DocMind Assistant.");
        return;
      }
      setPromptText("");
      await loadThread();
      await loadSidebar();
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

  return (
    <AppShell current="assistant" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Agente documental"
        title="DocMind Assistant"
        description="Consulta en lenguaje natural sobre los expedientes autorizados. Cada afirmación se vincula a citas verificables y se abstiene si falta evidencia."
      />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}

      <div className="assistant-shell">
        <aside className="assistant-sidebar">
          <button type="button" onClick={() => void startNewConversation()}>
            Nueva conversación
          </button>

          <label>
            Alcance por proyecto
            <select value={projectScope} onChange={(e) => setProjectScope(e.target.value)}>
              <option value="">Toda la organización</option>
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>

          <div>
            <div className="nav-group-label" style={{ paddingLeft: 0 }}>
              Historial reciente
            </div>
            {convs.length === 0 ? (
              <p style={{ fontSize: 12.5, color: "var(--ink-tertiary)" }}>Aún no hay conversaciones.</p>
            ) : (
              <ul className="clean-list">
                {convs.map((c) => (
                  <li key={c.id}>
                    <button
                      type="button"
                      className="btn-ghost btn-sm"
                      style={{
                        padding: 0,
                        minHeight: "auto",
                        textAlign: "left",
                        color: selectedId === c.id ? "var(--accent)" : "var(--ink-primary)",
                        fontWeight: selectedId === c.id ? 600 : 400,
                      }}
                      onClick={() => setSelectedId(c.id)}
                    >
                      Consulta ({c.messages}) · {formatDateTimeCL(c.updated_at)}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </aside>

        <section className="assistant-main">
          <div className="assistant-thread">
            {turns.length === 0 ? (
              <EmptyState
                title="Consulta tus documentos con respaldo verificable"
                description="Ejemplo: ¿Cuáles son las facturas pendientes, qué contratos vencen pronto o qué montos aparecen en el expediente?"
              />
            ) : (
              turns.map((t) => (
                <div
                  key={t.seq}
                  className={`turn-row ${t.role === "user" ? "turn-user" : "turn-assistant"}`}
                >
                  <div className="turn-role">
                    {t.role === "user" ? "Tú" : "DocMind Assistant"}{" "}
                    {t.abstained && <Badge tone="warn">Evidencia insuficiente</Badge>}
                  </div>
                  <div className="turn-body">{t.text}</div>
                  {t.citations && t.citations.length > 0 && (
                    <div className="stack" style={{ gap: 6, marginTop: 4 }}>
                      {t.citations.map((c, idx) => (
                        <div key={idx} className="citation-quote">
                          <Link
                            href={`/documents/${c.document_id}?page=${c.page_number}`}
                            style={{ color: "var(--accent)", fontWeight: 600 }}
                          >
                            [{idx + 1}] {c.filename} — Página {c.page_number}
                          </Link>
                          <div style={{ marginTop: 2 }}>{c.snippet}</div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              ))
            )}
          </div>

          <form onSubmit={sendMessage} className="assistant-composer">
            <textarea
              rows={2}
              value={promptText}
              onChange={(e) => setPromptText(e.target.value)}
              placeholder="Pregunta sobre facturas, contratos, vencimientos, montos o cláusulas..."
            />
            <div className="toolbar" style={{ justifyContent: "space-between" }}>
              <span style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
                Respuestas verificadas contra fragmentos recuperados del usuario.
              </span>
              <button type="submit" disabled={busy || !promptText.trim()}>
                {busy ? "Analizando fuentes..." : "Enviar consulta"}
              </button>
            </div>
          </form>
        </section>
      </div>
    </AppShell>
  );
}
