"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import AgentPlanPanel from "../../components/AgentPlanPanel";
import AppShell from "../../components/AppShell";
import { IconMic, IconPaperclip, IconVolume } from "../../components/Icons";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
import { api, apiUrl, csrfHeaders } from "../../lib/api";
import { formatDateTimeCL } from "../../lib/format";
import {
  VOICE_COMMAND_PATH,
  buildVoiceCommandForm,
  decodeSpeech,
  parseVoiceCommandResponse,
  voiceErrorMessage,
  voicePhaseLabel,
  type VoicePhase,
} from "../../lib/voiceCommand";
import { useWorkspace } from "../../lib/workspace";

type Project = { id: string; name: string };
type DocRow = { id: string; filename: string; project_id: string };
type ConversationSummary = { id: string; project_id: string | null; messages: number; updated_at: string };

type Citation = {
  document_id: string;
  document: string;
  page: number;
  excerpt: string;
  document_version?: number;
  document_url?: string;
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
  via_voice?: boolean;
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

  // Voice STT / TTS & chat attachments
  const [recording, setRecording] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
  const [audioUrl, setAudioUrl] = useState<string | null>(null);
  const [audioPlaying, setAudioPlaying] = useState(false);
  const [audioVolume, setAudioVolume] = useState(0.9);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const recordedChunksRef = useRef<Blob[]>([]);
  const audioElemRef = useRef<HTMLAudioElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // Spoken orders to the agent (M10): record, send, show transcript + answer; never auto-confirm.
  const [voicePhase, setVoicePhase] = useState<VoicePhase>("idle");
  const [voiceError, setVoiceError] = useState<string | null>(null);
  const [voiceTranscript, setVoiceTranscript] = useState<string | null>(null);
  const [speakAnswers, setSpeakAnswers] = useState(false);
  const commandRecorderRef = useRef<MediaRecorder | null>(null);
  const commandChunksRef = useRef<Blob[]>([]);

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

  useEffect(() => {
    if (audioElemRef.current) {
      audioElemRef.current.volume = audioVolume;
    }
  }, [audioVolume]);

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
              document_version:
                c.document_version !== undefined && c.document_version !== null
                  ? Number(c.document_version)
                  : undefined,
              document_url: typeof c.document_url === "string" ? c.document_url : undefined,
            }))
          : [],
        conflicts: Array.isArray(t.conflicts) ? t.conflicts : [],
        tables: Array.isArray(t.tables) ? (t.tables as AgentTable[]) : undefined,
        tool_calls: Array.isArray(t.tool_calls) ? (t.tool_calls as Array<{ tool: string }>) : undefined,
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

  function stopAudioPlayback() {
    if (audioElemRef.current) {
      audioElemRef.current.pause();
      audioElemRef.current.currentTime = 0;
    }
    if (audioUrl) URL.revokeObjectURL(audioUrl);
    setAudioUrl(null);
    setAudioPlaying(false);
  }

  async function toggleMicRecording() {
    setError(null);
    if (recording && mediaRecorderRef.current) {
      mediaRecorderRef.current.stop();
      setRecording(false);
      return;
    }
    if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
      setError("Tu navegador no habilita grabación de micrófono en este contexto.");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const recorder = new MediaRecorder(stream);
      recordedChunksRef.current = [];
      recorder.ondataavailable = (ev) => {
        if (ev.data.size > 0) recordedChunksRef.current.push(ev.data);
      };
      recorder.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        if (!orgId || recordedChunksRef.current.length === 0) return;
        const blob = new Blob(recordedChunksRef.current, { type: recorder.mimeType || "audio/webm" });
        setTranscribing(true);
        try {
          const fd = new FormData();
          fd.append("file", blob, "consulta-voz.webm");
          fd.append("language", "es-CL");
          const res = await api(`/api/v1/assistant/voice/transcribe?organization_id=${orgId}`, {
            method: "POST",
            body: fd,
          });
          if (!res.ok) {
            const errBody = (await res.json().catch(() => ({}))) as { detail?: string };
            setError(errBody.detail || "No se pudo transcribir el audio.");
            return;
          }
          const data = (await res.json()) as { transcript: string };
          setPromptText((prev) => (prev ? `${prev} ${data.transcript}` : data.transcript));
          setNotice("Audio transcrito para revisión antes de enviar (grabación no retenida).");
        } finally {
          setTranscribing(false);
        }
      };
      mediaRecorderRef.current = recorder;
      recorder.start();
      setRecording(true);
    } catch {
      setError("Permiso de micrófono denegado o dispositivo de audio no disponible.");
    }
  }

  async function speakTurn(turn: Turn) {
    if (!orgId || !turn.text) return;
    setError(null);
    stopAudioPlayback();
    const res = await api(`/api/v1/assistant/voice/synthesize?organization_id=${orgId}`, {
      method: "POST",
      body: JSON.stringify({
        text: turn.text,
        conversation_id: selectedConvId || null,
        turn_seq: turn.seq > 0 && selectedConvId ? turn.seq : null,
      }),
    });
    if (!res.ok) {
      setError("No se pudo sintetizar la respuesta de audio.");
      return;
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    setAudioUrl(url);
    setTimeout(() => {
      if (audioElemRef.current) {
        audioElemRef.current.volume = audioVolume;
        void audioElemRef.current.play().then(() => setAudioPlaying(true)).catch(() => {});
      }
    }, 30);
  }

  async function attachFile(file: File | undefined) {
    if (!file || !orgId) return;
    setError(null);
    setNotice(null);
    const targetProject = projectScope || projects[0]?.id;
    if (!targetProject) {
      setError("Crea al menos un proyecto antes de adjuntar archivos en el chat.");
      return;
    }
    const fd = new FormData();
    fd.append("file", file);
    const res = await api(
      `/api/v1/assistant/attachments?organization_id=${orgId}&project_id=${targetProject}`,
      { method: "POST", body: fd },
    );
    if (!res.ok) {
      const body = (await res.json().catch(() => ({}))) as { detail?: string };
      setError(body.detail || "El archivo adjunto fue rechazado por validación de seguridad.");
      return;
    }
    const data = (await res.json()) as { document_id?: string };
    if (data.document_id) {
      const docId = data.document_id;
      setSelectedDocIds((prev) => (prev.includes(docId) ? prev : [...prev, docId]));
    }
    setNotice(`Archivo "${file.name}" adjuntado al contexto seguro del chat.`);
    await loadSidebar();
  }

  function playSpeech(mediaType: string, audioB64: string) {
    stopAudioPlayback();
    const url = URL.createObjectURL(new Blob([decodeSpeech(audioB64)], { type: mediaType }));
    setAudioUrl(url);
    setTimeout(() => {
      if (audioElemRef.current) {
        audioElemRef.current.volume = audioVolume;
        void audioElemRef.current.play().then(() => setAudioPlaying(true)).catch(() => {});
      }
    }, 30);
  }

  async function sendVoiceCommand(audio: Blob) {
    if (!orgId) return;
    setVoicePhase("sending");
    try {
      const res = await api(`${VOICE_COMMAND_PATH}?organization_id=${encodeURIComponent(orgId)}`, {
        method: "POST",
        body: buildVoiceCommandForm(audio, {
          conversationId: selectedConvId || undefined,
          projectId: projectScope || undefined,
          documentIds: selectedDocIds,
          speak: speakAnswers,
        }),
      });
      const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
      if (!res.ok) {
        setVoiceError(voiceErrorMessage(res.status, body.detail));
        setVoicePhase("error");
        return;
      }
      const result = parseVoiceCommandResponse(body);
      const { agent } = result;
      const lastSeq = turns[turns.length - 1]?.seq ?? 0;
      const assistantSeq = agent.seq ?? lastSeq + 2;
      setVoiceTranscript(result.transcript);
      setTurns((prev) => [
        ...prev,
        { seq: assistantSeq - 1, role: "user", text: result.transcript, via_voice: true },
        {
          seq: assistantSeq,
          role: "assistant",
          text: agent.answer,
          abstained: agent.abstained,
          citations: agent.citations,
          conflicts: agent.conflicts,
          tables: agent.tables,
          tool_calls: agent.tool_calls,
          pending_action: agent.pending_action,
        },
      ]);
      if (agent.conversation_id) setSelectedConvId(agent.conversation_id);
      if (result.confirmationRequired) {
        setNotice("La orden requiere tu confirmación: usa el botón «Confirmar y ejecutar». Decir «sí» no la confirma.");
      }
      if (result.speech) playSpeech(result.speech.media_type, result.speech.audio_b64);
      setVoicePhase("idle");
      await loadSidebar();
    } catch {
      setVoiceError("Error de conexión al enviar la orden por voz.");
      setVoicePhase("error");
    }
  }

  async function toggleVoiceCommand() {
    setVoiceError(null);
    if (voicePhase === "recording" && commandRecorderRef.current) {
      commandRecorderRef.current.stop();
      return;
    }
    if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      setVoiceError("Tu navegador no permite grabar audio en este contexto.");
      setVoicePhase("error");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const recorder = new MediaRecorder(stream);
      commandChunksRef.current = [];
      recorder.ondataavailable = (ev) => {
        if (ev.data.size > 0) commandChunksRef.current.push(ev.data);
      };
      recorder.onstop = () => {
        stream.getTracks().forEach((t) => t.stop());
        commandRecorderRef.current = null;
        if (commandChunksRef.current.length === 0) {
          setVoiceError("No se grabó audio. Vuelve a intentarlo.");
          setVoicePhase("error");
          return;
        }
        const blob = new Blob(commandChunksRef.current, { type: recorder.mimeType || "audio/webm" });
        commandChunksRef.current = [];
        void sendVoiceCommand(blob);
      };
      commandRecorderRef.current = recorder;
      recorder.start();
      setVoiceTranscript(null);
      setVoicePhase("recording");
    } catch {
      setVoiceError("Permiso de micrófono denegado o dispositivo de audio no disponible.");
      setVoicePhase("error");
    }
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

      const res = await fetch(apiUrl(`/api/v1/assistant/chat/stream?organization_id=${encodeURIComponent(orgId)}`), {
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

  async function exportMarkdown() {
    if (selectedConvId && orgId) {
      try {
        const res = await api(
          `/api/v1/conversations/${selectedConvId}/export?organization_id=${orgId}&format=md`,
        );
        if (res.ok) {
          const text = await res.text();
          const blob = new Blob([text], { type: "text/markdown; charset=utf-8" });
          const url = URL.createObjectURL(blob);
          const a = document.createElement("a");
          a.href = url;
          a.download = `docmind-conversacion-${selectedConvId}.md`;
          a.click();
          URL.revokeObjectURL(url);
          return;
        }
      } catch {
        // fallback below
      }
    }
    const md = turns
      .map((t) => {
        const head = t.role === "user" ? "### Usuario" : "### DocMind Assistant";
        const cites = (t.citations ?? [])
          .map((c, i) => `- [${i + 1}] ${c.document} (p. ${c.page}): ${c.excerpt}`)
          .join("\n");
        return `${head}\n\n${t.text}${cites ? `\n\nFuentes:\n${cites}` : ""}`;
      })
      .join("\n\n---\n\n");
    const blob = new Blob([md], { type: "text/markdown; charset=utf-8" });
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
        eyebrow="Agente multimodal verificable"
        title="DocMind Assistant"
        description="Consulta por texto, voz o adjuntos sobre tus documentos autorizados con citas reales por página."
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

      {audioUrl && (
        <div className="panel toolbar" style={{ marginBottom: 14, justifyContent: "space-between" }}>
          <div className="toolbar">
            <Badge tone="accent">{audioPlaying ? "Reproduciendo respuesta" : "Audio listo"}</Badge>
            <audio
              ref={audioElemRef}
              src={audioUrl}
              controls
              onPlay={() => setAudioPlaying(true)}
              onPause={() => setAudioPlaying(false)}
              onEnded={() => setAudioPlaying(false)}
            />
          </div>
          <div className="toolbar">
            <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12 }}>
              Volumen
              <input
                type="range"
                min={0}
                max={1}
                step={0.1}
                value={audioVolume}
                onChange={(e) => setAudioVolume(Number(e.target.value))}
              />
            </label>
            <button type="button" className="btn-secondary btn-sm" onClick={stopAudioPlayback}>
              Interrumpir audio
            </button>
          </div>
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
                description="Escribe, graba una consulta por micrófono o adjunta imágenes, PDF o Word directamente."
              />
            ) : (
              <>
                {turns.map((t, idx) => (
                  <div
                    key={`${t.seq}-${idx}`}
                    className={`turn-row ${t.role === "user" ? "turn-user" : "turn-assistant"}`}
                  >
                    <div className="toolbar" style={{ justifyContent: "space-between" }}>
                      <div className="turn-role">
                        {t.role === "user" ? "Usuario" : "DocMind Assistant"}{" "}
                        {t.via_voice && <Badge tone="accent">Orden por voz</Badge>}{" "}
                        {t.abstained && <Badge tone="warn">Evidencia insuficiente</Badge>}
                      </div>
                      {t.role === "assistant" && (
                        <button
                          type="button"
                          className="btn-ghost btn-sm"
                          onClick={() => void speakTurn(t)}
                          aria-label="Escuchar respuesta en audio"
                        >
                          <IconVolume size={14} />
                          Escuchar
                        </button>
                      )}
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
                              href={c.document_url || `/documents/${c.document_id}?page=${c.page}`}
                              style={{ color: "var(--accent)", fontWeight: 600 }}
                            >
                              [{cidx + 1}] {c.document}
                              {c.document_version ? ` · v${c.document_version}` : ""}, p.{c.page}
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
            <div aria-live="polite" role="status" className="voice-command-status" style={{ fontSize: 12 }}>
              {voicePhase !== "idle" && voicePhase !== "error" && (
                <span style={{ color: "var(--accent)", fontWeight: 500 }}>{voicePhaseLabel(voicePhase)}</span>
              )}
              {voicePhase === "idle" && voiceTranscript && (
                <span>
                  Orden por voz recibida: «{voiceTranscript}». La respuesta está en la conversación.
                </span>
              )}
            </div>
            {voiceError && (
              <AlertBanner tone="danger" role="alert">
                {voiceError}
              </AlertBanner>
            )}
            {(streamStage || recording || transcribing) && (
              <div style={{ fontSize: 12, color: "var(--accent)", fontWeight: 500 }}>
                {recording
                  ? "Escuchando micrófono... pulsa Detener cuando termines."
                  : transcribing
                    ? "Transcribiendo audio para tu revisión..."
                    : streamStage}
              </div>
            )}
            <textarea
              rows={2}
              value={promptText}
              onChange={(e) => setPromptText(e.target.value)}
              placeholder="Pregunta sobre facturas, montos, IVA, contratos, vencimientos o revisa aquí tu dictado por voz..."
            />
            <div className="toolbar" style={{ justifyContent: "space-between" }}>
              <div className="toolbar">
                <input
                  ref={fileInputRef}
                  type="file"
                  aria-label="Adjuntar archivo al asistente"
                  style={{ display: "none" }}
                  onChange={(e) => void attachFile(e.target.files?.[0])}
                />
                <button
                  type="button"
                  className="btn-secondary btn-sm"
                  onClick={() => fileInputRef.current?.click()}
                >
                  <IconPaperclip size={14} />
                  Adjuntar archivo
                </button>
                <button
                  type="button"
                  className={recording ? "btn-danger btn-sm" : "btn-secondary btn-sm"}
                  onClick={() => void toggleMicRecording()}
                  disabled={transcribing || voicePhase === "recording" || voicePhase === "sending"}
                >
                  <IconMic size={14} />
                  {recording ? "Detener voz" : "Dictar"}
                </button>
                <button
                  type="button"
                  className={voicePhase === "recording" ? "btn-danger btn-sm" : "btn-secondary btn-sm"}
                  onClick={() => void toggleVoiceCommand()}
                  disabled={voicePhase === "sending" || recording || transcribing || busy || !orgId}
                  aria-pressed={voicePhase === "recording"}
                  title="Graba una orden y el agente la ejecuta como si la hubieras escrito. Las acciones sensibles siempre piden confirmación con botón."
                >
                  <IconMic size={14} />
                  {voicePhase === "recording"
                    ? "Detener y enviar"
                    : voicePhase === "sending"
                      ? "Enviando orden..."
                      : "Orden por voz"}
                </button>
                <label className="inline-check" style={{ fontSize: 12 }}>
                  <input
                    type="checkbox"
                    checked={speakAnswers}
                    onChange={(e) => setSpeakAnswers(e.target.checked)}
                  />
                  <span>Leer respuesta corta en voz alta</span>
                </label>
              </div>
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
          {orgId && (
            <AgentPlanPanel orgId={orgId} projectScope={projectScope} selectedDocIds={selectedDocIds} />
          )}
        </section>
      </div>
    </AppShell>
  );
}
