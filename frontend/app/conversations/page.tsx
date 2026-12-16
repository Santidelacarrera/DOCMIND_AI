"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { formatDateTimeCL } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";

type ConversationSummary = {
  id: string;
  project_id: string | null;
  messages: number;
  updated_at: string;
};

type Turn = {
  seq: number;
  role: "user" | "assistant";
  text: string;
  abstained?: boolean;
  citations?: Array<{
    document_id: string;
    document?: string;
    filename?: string;
    page?: number;
    page_number?: number;
    excerpt?: string;
    snippet?: string;
  }>;
};

export default function ConversationsPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [convs, setConvs] = useState<ConversationSummary[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [question, setQuestion] = useState("");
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

  const loadList = useCallback(async () => {
    if (!orgId) return;
    const res = await api(`/api/v1/conversations?organization_id=${orgId}`);
    if (res.ok) {
      const list = (await res.json()) as ConversationSummary[];
      setConvs(list);
      if (list.length > 0 && !selectedId) setSelectedId(list[0].id);
    }
  }, [orgId, selectedId]);

  const loadTurns = useCallback(async () => {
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
    void Promise.resolve().then(loadList);
  }, [loadList]);

  useEffect(() => {
    void Promise.resolve().then(loadTurns);
  }, [loadTurns]);

  async function createConversation() {
    if (!orgId) return;
    setError(null);
    const res = await api(`/api/v1/conversations?organization_id=${orgId}`, {
      method: "POST",
      body: JSON.stringify({}),
    });
    if (!res.ok) {
      setError("No se pudo crear la conversación.");
      return;
    }
    const created = (await res.json()) as ConversationSummary;
    setSelectedId(created.id);
    await loadList();
  }

  async function ask(e: FormEvent) {
    e.preventDefault();
    if (!orgId || !selectedId || !question.trim()) return;
    setError(null);
    setBusy(true);
    try {
      const res = await api(`/api/v1/conversations/${selectedId}/ask?organization_id=${orgId}`, {
        method: "POST",
        body: JSON.stringify({ question: question.trim(), top_k: 6 }),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: string };
        setError(body.detail || "Error al consultar en la conversación.");
        return;
      }
      setQuestion("");
      await loadTurns();
      await loadList();
    } finally {
      setBusy(false);
    }
  }

  async function removeConversation(id: string) {
    if (!orgId) return;
    const res = await api(`/api/v1/conversations/${id}?organization_id=${orgId}`, { method: "DELETE" });
    if (res.ok) {
      if (selectedId === id) setSelectedId("");
      await loadList();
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
        eyebrow="Historial cifrado"
        title="Conversaciones documentales"
        description="Hilos cifrados con AES-GCM por organización y usuario, con trazabilidad hacia las páginas citadas."
        actions={
          <Link href="/assistant" className="btn">
            Abrir DocMind Assistant
          </Link>
        }
      />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}

      <div className="assistant-shell">
        <aside className="assistant-sidebar">
          <button type="button" onClick={() => void createConversation()}>
            Nueva conversación
          </button>
          {convs.length === 0 ? (
            <p style={{ fontSize: 12.5, color: "var(--ink-tertiary)" }}>Sin hilos guardados.</p>
          ) : (
            <ul className="clean-list">
              {convs.map((c) => (
                <li key={c.id}>
                  <div>
                    <button
                      type="button"
                      className="btn-ghost btn-sm"
                      style={{
                        padding: 0,
                        minHeight: "auto",
                        color: selectedId === c.id ? "var(--accent)" : "var(--ink-primary)",
                        fontWeight: selectedId === c.id ? 600 : 400,
                      }}
                      onClick={() => setSelectedId(c.id)}
                    >
                      Hilo ({c.messages} mensajes)
                    </button>
                    <div style={{ fontSize: 11, color: "var(--ink-tertiary)" }}>
                      {formatDateTimeCL(c.updated_at)}
                    </div>
                  </div>
                  <button
                    type="button"
                    className="btn-ghost btn-sm"
                    style={{ color: "var(--danger)" }}
                    onClick={() => void removeConversation(c.id)}
                  >
                    Borrar
                  </button>
                </li>
              ))}
            </ul>
          )}
        </aside>

        <section className="assistant-main">
          <div className="assistant-thread">
            {turns.length === 0 ? (
              <EmptyState
                title="Conversación lista"
                description="Selecciona o crea una conversación y formula tu pregunta sobre los documentos."
              />
            ) : (
              turns.map((t) => (
                <div
                  key={t.seq}
                  className={`turn-row ${t.role === "user" ? "turn-user" : "turn-assistant"}`}
                >
                  <div className="turn-role">
                    {t.role === "user" ? "Usuario" : "DocMind Assistant"}{" "}
                    {t.abstained && <Badge tone="warn">Sin evidencia suficiente</Badge>}
                  </div>
                  <div className="turn-body">{t.text}</div>
                  {t.citations && t.citations.length > 0 && (
                    <div className="stack" style={{ gap: 6, marginTop: 4 }}>
                      {t.citations.map((c, idx) => {
                        const docName = c.document || c.filename || "Documento";
                        const pageNum = c.page ?? c.page_number ?? 1;
                        const quoteText = c.excerpt || c.snippet || "";
                        return (
                          <blockquote key={idx} className="citation-quote">
                            <strong>
                              <Link
                                href={`/documents/${c.document_id}?page=${pageNum}`}
                                style={{ color: "var(--accent)" }}
                              >
                                {docName}, p.{pageNum}
                              </Link>
                            </strong>
                            : {quoteText}
                          </blockquote>
                        );
                      })}
                    </div>
                  )}
                </div>
              ))
            )}
          </div>

          <form onSubmit={ask} className="assistant-composer">
            <textarea
              rows={2}
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              placeholder="Escribe tu consulta de seguimiento..."
              disabled={!selectedId}
            />
            <div className="toolbar" style={{ justifyContent: "flex-end" }}>
              <button type="submit" disabled={busy || !selectedId || !question.trim()}>
                {busy ? "Consultando..." : "Enviar"}
              </button>
            </div>
          </form>
        </section>
      </div>
    </AppShell>
  );
}
