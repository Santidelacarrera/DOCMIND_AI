"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { API_URL, api, csrfHeaders } from "../../lib/api";
import { formatDateTimeCL } from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";

type Project = { id: string; name: string };
type DocRow = { id: string; filename: string; project_id: string };
type ConversationSummary = { id: string; project_id: string | null; messages: number; updated_at: string };

type Citation = {
  document_id: string;
  document: string;
  page: number;
  excerpt: string;
};

type AgentTable = {
  title: string;
  columns: string[];
  rows: string[][];
};

type PendingAction = {
  id: string;
  tool_name: string;
  summary: string;
  status: string;
  expires_at: string;
};

type Turn = {
  seq: number;
  role: "user" | "assistant";
  text: string;
  abstained?: boolean;
  citations?: Citation[];
  conflicts?: Array<{ kind?: string; sources?: Array<{ document?: string; page?: number; text?: string }> }>;
  tables?: AgentTable[];
  tool_calls?: Array<{ tool: string }>;
  pending_action?: PendingAction | null;
};

export default function AssistantPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [projects, setProjects] = useState<Project[]>([]);
  const [docs, setDocs] = useState<DocRow[]>([]);
  const [convs, setConvs] = useState<ConversationSummary[]>([]);
  const [selectedConvId, setSelectedConvId] = useState("");
  const [projectScope, setProjectScope] = useState("");
  const [selectedDocIds, setSelectedDocIds] = useState<string[]>([]);

  const [turns, setTurns] = useState<Turn[]>([]);
  const [promptText, setPromptText] = useState("");
  const [streamingText, setStreamingText] = useState("");
  const [streamStage, setStreamStage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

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
    const [pRes, dRes, cRes] = await Promise.all([
      api(`/api/v1/projects?organization_id=${orgId}`),
      api(`/api/v1/documents?organization_id=${orgId}`),
      api(`/api/v1/conversations?organization_id=${orgId}`),
    ]);
    if (pRes.ok) setProjects((await pRes.json()) as Project[]);
    if (dRes.ok) setDocs((await dRes.json()) as DocRow[]);
    if (cRes.ok) {
      const list = (await cRes.json()) as ConversationSummary[];
      setConvs(list);
      if (list.length > 0 && !selectedConvId) setSelectedConvId(list[0].id);
    }
  }, [orgId, selectedConvId]);

  const loadThread = useCallback(async () => {
    if (!orgId || !selectedConvId) {
      setTurns([]);
      return;
    }
    const res = await api(`/api/v1/conversations/${selectedConvId}?organization_id=${orgId}`);
    if (res.ok) {
      const data = (await res.json()) as { turns?: Array<Record<string, unknown>> };
      const mapped: Turn[] = (data.turns ?? []).map((t) => ({
        seq: Number(t.seq ?? 0),
        role: (t.role === "user" ? "user" : "assistant") as "user" | "assistant",
        text: String(t.text ?? ""),
        abstained: Boolean(t.abstained),
        citations: Array.isArray(t.citations)
          ? t.citations.map((c: Record<string, unknown>) => ({
              document_id: String(c.document_id ?? ""),
              document: String(c.document ?? c.filename ?? "Documento"),
              page: Number(c.page ?? c.page_number ?? 1),
              excerpt: String(c.excerpt ?? c.snippet ?? ""),
            }))
          : [],
        conflicts: Array.isArray(t.conflicts) ? t.conflicts : [],
      }));
      setTurns(mapped);
    }
  }, [orgId, selectedConvId]);

  useEffect(() => {
    void Promise.resolve().then(loadSidebar);
  }, [loadSidebar]);

  useEffect(() => {
    void Promise.resolve().then(loadThread);
  }, [loadThread]);

  async function startNewConversation() {
    if (!orgId) return;
    setError(null);
    setNotice(null);
    const body: Record<string, string> = {};
    if (projectScope) body.project_id = projectScope;
    const res = await api(`/api/v1/conversations?organization_id=${orgId}`, {
      method: "POST",
      body: JSON.stringify(body),
    });
    if (!res.ok) {
      setError("No se pudo crear una nueva conversación.");
      return;
    }
    const created = (await res.json()) as ConversationSummary;
    setSelectedConvId(created.id);
    setTurns([]);
    await loadSidebar();
  }

  function cancelGeneration() {
    abortRef.current?.abort();
    abortRef.current = null;
    setBusy(false);
    setStreamStage(null);
  }

  async function sendMessage(e: FormEvent) {
    e.preventDefault();
    if (!orgId || !promptText.trim() || busy) return;
    const question = promptText.trim();
    setError(null);
    setNotice(null);
    setStreamingText("");
    setStreamStage("Recuperando evidencia documental...");
    setBusy(true);

    const controller = new AbortController();
    abortRef.current = controller;
    setPromptText("");

    const tempSeq = (turns[turns.length - 1]?.seq ?? 0) + 1;
    setTurns((prev) => [...prev, { seq: tempSeq, role: "user", text: question }]);

    try {
      const payload: Record<string, unknown> = { question, top_k: 6 };
      if (selectedConvId) payload.conversation_id = selectedConvId;
      if (projectScope) payload.project_id = projectScope;
      if (selectedDocIds.length > 0) payload.document_ids = selectedDocIds;

      const res = await fetch(`${API_URL}/api/v1/assistant/chat/stream?organization_id=${orgId}`, {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
          ...csrfHeaders(),
        },
        body: JSON.stringify(payload),
        signal: controller.signal,
      });

      if (!res.ok || !res.body) {
        const errBody = (await res.json().catch(() => ({}))) as { detail?: string };
        setError(
          errBody.detail === "AI_BUDGET_EXCEEDED"
            ? "La organización alcanzó el presupuesto mensual configurado de IA."
            : errBody.detail || "No se pudo consultar a DocMind Assistant.",
        );
        return;
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let currentEvent = "message";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() ?? "";
        for (const rawLine of lines) {
          const line = rawLine.trimEnd();
          if (line.startsWith("event:")) {
            currentEvent = line.slice(6).trim();
          } else if (line.startsWith("data:")) {
            const rawJson = line.slice(5).trim();
            if (!rawJson) continue;
            const parsed = JSON.parse(rawJson) as Record<string, unknown>;
            if (currentEvent === "status") {
              setStreamStage("Verificando citas y evidencias...");
            } else if (currentEvent === "delta") {
              setStreamingText((prev) => prev + String(parsed.text ?? ""));
            } else if (currentEvent === "done") {
              if (parsed.conversation_id) {
                setSelectedConvId(String(parsed.conversation_id));
              }
              const assistantTurn: Turn = {
                seq: Number(parsed.seq ?? tempSeq + 1),
                role: "assistant",
                text: String(parsed.answer ?? ""),
                abstained: Boolean(parsed.abstained),
                citations: Array.isArray(parsed.citations) ? (parsed.citations as Citation[]) : [],
                conflicts: Array.isArray(parsed.conflicts) ? parsed.conflicts : [],
                tables: Array.isArray(parsed.tables) ? (parsed.tables as AgentTable[]) : [],
                tool_calls: Array.isArray(parsed.tool_calls) ? (parsed.tool_calls as Array<{ tool: string }>) : [],
                pending_action: (parsed.pending_action as PendingAction | null) ?? null,
              };
              setStreamingText("");
              setTurns((prev) => [...prev, assistantTurn]);
            }
          }
        }
      }
      await loadSidebar();
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        setError("Error de conexión durante la respuesta del asistente.");
      }
    } finally {
      abortRef.current = null;
      setBusy(false);
      setStreamStage(null);
    }
  }

  async function resolvePendingAction(actionId: string, approved: boolean) {
    if (!orgId) return;
    setError(null);
    const res = await api(`/api/v1/assistant/confirm/${actionId}?organization_id=${orgId}`, {
      method: "POST",
      body: JSON.stringify({ approved }),
    });
    if (!res.ok) {
      const body = (await res.json().catch(() => ({}))) as { detail?: string };
      setError(body.detail || "No se pudo resolver la confirmación.");
      return;
    }
    const data = (await res.json()) as { status: string };
    setTurns((prev) =>
      prev.map((t) =>
        t.pending_action?.id === actionId
          ? { ...t, pending_action: { ...t.pending_action, status: data.status } }
          : t,
      ),
    );
    setNotice(approved ? "Acción sensible confirmada y ejecutada." : "Acción sensible rechazada.");
  }

  function exportMarkdown() {
    const md = turns
      .map((t) => {
        const head = t.role === "user" ? "### Usuario" : "### DocMind Assistant";
        const cites = (t.citations ?? [])
          .map((c, i) => `- [${i + 1}] ${c.document} (p. ${c.page}): ${c.excerpt}`)
          .join("\n");
        return `${head}\n\n${t.text}${cites ? `\n\nFuentes:\n${cites}` : ""}`;
      })
      .join("\n\n---\n\n");
    const blob = new Blob([md], { type: "text/markdown" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `docmind-conversacion-${selectedConvId || "sesion"}.md`;
    a.click();
    URL.revokeObjectURL(url);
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

  const visibleDocs = projectScope ? docs.filter((d) => d.project_id === projectScope) : docs;

  return (
    <AppShell current="assistant" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        eyebrow="Agente documental verificable"
        title="DocMind Assistant"
        description="Consulta tus documentos con herramientas de agregación, comparación y búsqueda híbrida. Cada afirmación se respalda con citas reales y se abstiene si falta evidencia."
        actions={
          turns.length > 0 ? (
            <button type="button" className="btn-secondary btn-sm" onClick={exportMarkdown}>
              Exportar Markdown
            </button>
          ) : undefined
        }
      />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}
      {notice && (
        <div style={{ marginBottom: 14 }}>
          <AlertBanner tone="ok">{notice}</AlertBanner>
        </div>
      )}

      <div className="assistant-shell">
        <aside className="assistant-sidebar">
          <button type="button" onClick={() => void startNewConversation()}>
            Nueva conversación
          </button>

          <label>
            Alcance por proyecto
            <select
              value={projectScope}
              onChange={(e) => {
                setProjectScope(e.target.value);
                setSelectedDocIds([]);
              }}
            >
              <option value="">Toda la organización</option>
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>

          {visibleDocs.length > 0 && (
            <fieldset>
              <legend>Acotar documentos ({selectedDocIds.length})</legend>
              <div style={{ maxHeight: 150, overflowY: "auto", display: "grid", gap: 4 }}>
                {visibleDocs.map((d) => (
                  <label key={d.id} className="inline-check" style={{ fontSize: 12 }}>
                    <input
                      type="checkbox"
                      checked={selectedDocIds.includes(d.id)}
                      onChange={(e) =>
                        setSelectedDocIds((prev) =>
                          e.target.checked ? [...prev, d.id] : prev.filter((id) => id !== d.id),
                        )
                      }
                    />
                    <span>{d.filename}</span>
                  </label>
                ))}
              </div>
            </fieldset>
          )}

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
                        color: selectedConvId === c.id ? "var(--accent)" : "var(--ink-primary)",
                        fontWeight: selectedConvId === c.id ? 600 : 400,
                      }}
                      onClick={() => setSelectedConvId(c.id)}
                    >
                      Hilo ({c.messages}) · {formatDateTimeCL(c.updated_at)}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </aside>

        <section className="assistant-main">
          <div className="assistant-thread">
            {turns.length === 0 && !streamingText ? (
              <EmptyState
                title="Conversa con los documentos de tu empresa"
                description="Ejemplos: ¿Cuál es el monto total e IVA de las facturas?, ¿Qué vencimientos existen?, ¿Existen diferencias entre contratos?"
              />
            ) : (
              <>
                {turns.map((t, idx) => (
                  <div
                    key={`${t.seq}-${idx}`}
                    className={`turn-row ${t.role === "user" ? "turn-user" : "turn-assistant"}`}
                  >
                    <div className="turn-role">
                      {t.role === "user" ? "Usuario" : "DocMind Assistant"}{" "}
                      {t.abstained && <Badge tone="warn">Evidencia insuficiente</Badge>}
                    </div>
                    <div className="turn-body">{t.text}</div>

                    {t.tables &&
                      t.tables.map((tbl, tidx) => (
                        <div key={tidx} className="table-wrap" style={{ marginTop: 8 }}>
                          <strong style={{ fontSize: 12.5, display: "block", marginBottom: 4 }}>
                            {tbl.title}
                          </strong>
                          <table>
                            <thead>
                              <tr>
                                {tbl.columns.map((col) => (
                                  <th key={col}>{col}</th>
                                ))}
                              </tr>
                            </thead>
                            <tbody>
                              {tbl.rows.map((r, ridx) => (
                                <tr key={ridx}>
                                  {r.map((cell, cidx) => (
                                    <td key={cidx}>{cell}</td>
                                  ))}
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      ))}

                    {t.conflicts && t.conflicts.length > 0 && (
                      <AlertBanner tone="warn">
                        Contradicción detectada entre las fuentes consultadas: revisa ambos documentos citados.
                      </AlertBanner>
                    )}

                    {t.pending_action && (
                      <div className="card stack" style={{ marginTop: 8 }}>
                        <div className="toolbar" style={{ justifyContent: "space-between" }}>
                          <strong>Confirmación humana requerida</strong>
                          <Badge tone={t.pending_action.status === "pending" ? "warn" : "ok"}>
                            {t.pending_action.status}
                          </Badge>
                        </div>
                        <p style={{ fontSize: 13 }}>{t.pending_action.summary}</p>
                        {t.pending_action.status === "pending" && (
                          <div className="toolbar">
                            <button
                              type="button"
                              className="btn-danger btn-sm"
                              onClick={() => void resolvePendingAction(t.pending_action!.id, true)}
                            >
                              Confirmar y ejecutar
                            </button>
                            <button
                              type="button"
                              className="btn-secondary btn-sm"
                              onClick={() => void resolvePendingAction(t.pending_action!.id, false)}
                            >
                              Rechazar
                            </button>
                          </div>
                        )}
                      </div>
                    )}

                    {t.citations && t.citations.length > 0 && (
                      <div className="stack" style={{ gap: 6, marginTop: 6 }}>
                        {t.citations.map((c, cidx) => (
                          <blockquote key={cidx} className="citation-quote">
                            <Link
                              href={`/documents/${c.document_id}?page=${c.page}`}
                              style={{ color: "var(--accent)", fontWeight: 600 }}
                            >
                              [{cidx + 1}] {c.document}, p.{c.page}
                            </Link>
                            <div style={{ marginTop: 2 }}>{c.excerpt}</div>
                          </blockquote>
                        ))}
                      </div>
                    )}
                  </div>
                ))}

                {streamingText && (
                  <div className="turn-row turn-assistant">
                    <div className="turn-role">DocMind Assistant (generando...)</div>
                    <div className="turn-body">{streamingText}</div>
                  </div>
                )}
              </>
            )}
          </div>

          <form onSubmit={sendMessage} className="assistant-composer">
            {streamStage && (
              <div style={{ fontSize: 12, color: "var(--accent)", fontWeight: 500 }}>{streamStage}</div>
            )}
            <textarea
              rows={2}
              value={promptText}
              onChange={(e) => setPromptText(e.target.value)}
              placeholder="Pregunta sobre facturas, montos, IVA, contratos, vencimientos o estado de procesamiento..."
            />
            <div className="toolbar" style={{ justifyContent: "space-between" }}>
              <span style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
                Respuestas vinculadas exclusivamente a evidencia verificada del usuario.
              </span>
              <div className="toolbar">
                {busy && (
                  <button type="button" className="btn-secondary" onClick={cancelGeneration}>
                    Cancelar
                  </button>
                )}
                <button type="submit" disabled={busy || !promptText.trim()}>
                  {busy ? "Analizando..." : "Enviar consulta"}
                </button>
              </div>
            </div>
          </form>
        </section>
      </div>
    </AppShell>
  );
}
