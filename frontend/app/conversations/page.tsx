"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import RowMenu from "../../components/RowMenu";
import { AlertBanner, EmptyState, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import { count } from "../../lib/fieldLabels";
import { formatDateTimeCL } from "../../lib/format";
import { askErrorMessage } from "../../lib/multidoc";
import { useWorkspace } from "../../lib/workspace";
import Sources, { type Source } from "../assistant/Sources";
import "../assistant/assistant.css";
import "./conversations.css";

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
  citations?: Source[];
};

export default function ConversationsPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [convs, setConvs] = useState<ConversationSummary[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Deleting is asked on the row itself, and a failure is told there too.
  const [deletingId, setDeletingId] = useState("");
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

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
    } else {
      setError("No se pudieron cargar tus conversaciones. Recarga la página en un momento.");
    }
    setLoaded(true);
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
      setError("No se pudo empezar otra conversación. Prueba de nuevo en un momento.");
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
        const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
        setError(askErrorMessage(body.detail));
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
    if (!orgId || deleteBusy) return;
    setDeleteBusy(true);
    setDeleteError(null);
    try {
      const res = await api(`/api/v1/conversations/${id}?organization_id=${orgId}`, { method: "DELETE" });
      if (!res.ok) {
        setDeleteError("No se pudo borrar. Prueba de nuevo.");
        return;
      }
      setConvs((all) => all.filter((c) => c.id !== id));
      setDeletingId("");
      if (selectedId === id) setSelectedId("");
      await loadList();
    } catch {
      setDeleteError("No hubo conexión y no se borró. Prueba de nuevo.");
    } finally {
      setDeleteBusy(false);
    }
  }

  function askToDelete(id: string) {
    setDeleteError(null);
    setDeletingId(id);
  }

  function keepConversation(row: Element | null) {
    setDeletingId("");
    setDeleteError(null);
    // Back to where the person was: the menu of that row.
    requestAnimationFrame(() => row?.querySelector<HTMLElement>("summary")?.focus());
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
        title="Conversaciones"
        description="Solo tú las ves, y se guardan cifradas."
        actions={
          <button type="button" className="btn-secondary" onClick={() => void createConversation()}>
            Nueva conversación
          </button>
        }
      />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}

      {!loaded ? (
        <p>Buscando tus conversaciones</p>
      ) : convs.length === 0 ? (
        !error && (
          <EmptyState
            title="Aquí quedan tus conversaciones"
            description="Todavía no tienes ninguna."
            action={
              <Link href="/assistant" className="btn">
                Ir a Preguntar
              </Link>
            }
          />
        )
      ) : (
        <div className="conversations-desk">
          <ul className="conversations-list" aria-label="Tus conversaciones">
            {convs.map((c) =>
              c.id === deletingId ? (
                <li key={c.id} className="deleting">
                  <p id="deleting-question">¿Borrar la del {formatDateTimeCL(c.updated_at)}? No se puede recuperar.</p>
                  {deleteError && <p role="alert" className="doc-failure">{deleteError}</p>}
                  <div className="toolbar">
                    <button
                      type="button"
                      className="btn-danger btn-sm"
                      aria-describedby="deleting-question"
                      disabled={deleteBusy}
                      onClick={() => void removeConversation(c.id)}
                    >
                      {deleteBusy ? "Borrando" : "Borrar"}
                    </button>
                    <button
                      type="button"
                      className="btn-secondary btn-sm"
                      aria-describedby="deleting-question"
                      // The menu that had the focus is gone; start on the harmless answer.
                      autoFocus
                      disabled={deleteBusy}
                      onClick={(e) => keepConversation(e.currentTarget.closest("li"))}
                    >
                      Cancelar
                    </button>
                  </div>
                </li>
              ) : (
                <li key={c.id} className={selectedId === c.id ? "open" : undefined}>
                  <button
                    type="button"
                    className="btn-ghost"
                    aria-current={selectedId === c.id ? "true" : undefined}
                    onClick={() => setSelectedId(c.id)}
                  >
                    <span>{formatDateTimeCL(c.updated_at)}</span>
                    <span className="quiet">{c.messages === 0 ? "vacía" : count(c.messages, "mensaje", "mensajes")}</span>
                  </button>
                  <RowMenu label={`Opciones de la conversación del ${formatDateTimeCL(c.updated_at)}`}>
                    <button
                      type="button"
                      className="btn-ghost btn-sm danger"
                      aria-label={`Borrar la conversación del ${formatDateTimeCL(c.updated_at)}`}
                      onClick={() => askToDelete(c.id)}
                    >
                      Borrar
                    </button>
                  </RowMenu>
                </li>
              ),
            )}
          </ul>

          <section className="conversations-sheet" aria-label="Conversación abierta">
            {turns.length === 0 ? (
              <p>Escribe abajo la primera pregunta.</p>
            ) : (
              turns.map((t) =>
                t.role === "user" ? (
                  <h2 key={t.seq} className="assistant-question">
                    {t.text}
                  </h2>
                ) : (
                  <div key={t.seq} className="assistant-answer">
                    <div className="assistant-said">
                      <p className="assistant-text">{t.text}</p>
                      {t.abstained && <p className="assistant-unsure">No hay respaldo suficiente. Prueba con otras palabras.</p>}
                    </div>
                    <Sources sources={t.citations ?? []} />
                  </div>
                ),
              )
            )}

            <form onSubmit={ask} className="assistant-ask">
              <label className="sr-only" htmlFor="conversation-question">Sigue preguntando en esta conversación</label>
              <textarea
                id="conversation-question"
                rows={2}
                placeholder="Sigue preguntando"
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                disabled={!selectedId}
              />
              <div className="toolbar conversations-send">
                <button type="submit" disabled={busy || !selectedId || !question.trim()}>
                  {busy ? "Buscando" : "Preguntar"}
                </button>
              </div>
            </form>
          </section>
        </div>
      )}
    </AppShell>
  );
}
