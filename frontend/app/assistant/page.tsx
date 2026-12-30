"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import AgentPlanPanel from "../../components/AgentPlanPanel";
import AppShell from "../../components/AppShell";
import FilePicker from "../../components/FilePicker";
import { PenTick } from "../../components/PenMark";
import { AlertBanner, PageHeader } from "../../components/ui";
import { api, apiUrl, csrfHeaders } from "../../lib/api";
import { APP_NAME } from "../../lib/brand";
import { count, fieldLabel, toShown } from "../../lib/fieldLabels";
import { formatDateTimeCL } from "../../lib/format";
import { askErrorMessage } from "../../lib/multidoc";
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
import Sources from "./Sources";
import "./assistant.css";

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

type Notice = { tone: "ok" | "warn" | "neutral"; text: string };

// What happened with something that needed a person's confirmation.
const ACTION_STATUS: Record<string, string> = {
  executed: "Lo confirmaste y se hizo",
  rejected: "Lo rechazaste, no se hizo nada",
  expired: "Se venció el plazo para confirmar, no se hizo nada",
  cancelled: "Cancelado, no se hizo nada",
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
  const [openedId, setOpenedId] = useState("");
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
  const lastQuestionRef = useRef<HTMLHeadingElement | null>(null);

  // Spoken orders to the agent (M10): record, send, show transcript + answer; never auto-confirm.
  const [voicePhase, setVoicePhase] = useState<VoicePhase>("idle");
  const [voiceError, setVoiceError] = useState<string | null>(null);
  const [voiceTranscript, setVoiceTranscript] = useState<string | null>(null);
  const [speakAnswers, setSpeakAnswers] = useState(false);
  const commandRecorderRef = useRef<MediaRecorder | null>(null);
  const commandChunksRef = useRef<Blob[]>([]);

  const [notice, setNotice] = useState<Notice | null>(null);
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
    } else {
      setError("No se pudo abrir esa conversación. Prueba de nuevo o empieza otra.");
    }
    setOpenedId(selectedConvId);
  }, [orgId, selectedConvId]);

  useEffect(() => {
    void Promise.resolve().then(loadSidebar);
  }, [loadSidebar]);

  useEffect(() => {
    void Promise.resolve().then(loadThread);
  }, [loadThread]);

  // In a long conversation, bring the last question (and the start of its answer) into view.
  const questionCount = turns.filter((t) => t.role === "user").length;
  useEffect(() => {
    if (questionCount > 1) lastQuestionRef.current?.scrollIntoView({ block: "start" });
  }, [questionCount, openedId]);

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
      setError("No se pudo empezar otra conversación. Prueba de nuevo en un momento.");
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
      setError("Tu navegador no deja usar el micrófono en esta página.");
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
            setError(voiceErrorMessage(res.status, errBody.detail));
            return;
          }
          const data = (await res.json()) as { transcript: string };
          setPromptText((prev) => (prev ? `${prev} ${data.transcript}` : data.transcript));
          setNotice({
            tone: "neutral",
            text: "Lee lo que quedó escrito antes de enviarlo. La grabación no se guarda.",
          });
        } finally {
          setTranscribing(false);
        }
      };
      mediaRecorderRef.current = recorder;
      recorder.start();
      setRecording(true);
    } catch {
      setError("No se pudo usar el micrófono. Revisa que esté conectado y que el navegador tenga permiso.");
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
      setError("No se pudo leer la respuesta en voz alta.");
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
      setError("Para adjuntar un archivo, primero crea un proyecto: ahí queda guardado.");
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
      setError(`No se aceptó «${file.name}»: no pasó la validación de seguridad${body.detail ? ` (${body.detail})` : ""}.`);
      return;
    }
    const data = (await res.json()) as { document_id?: string };
    if (data.document_id) {
      const docId = data.document_id;
      setSelectedDocIds((prev) => (prev.includes(docId) ? prev : [...prev, docId]));
    }
    setNotice({
      tone: "ok",
      text: `«${file.name}» quedó guardado en ${projects.find((p) => p.id === targetProject)?.name ?? "tu proyecto"} y elegido para tus preguntas.`,
    });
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
        setNotice({
          tone: "warn",
          text: "Falta que confirmes con el botón «Confirmar y ejecutar». Decir «sí» no la confirma.",
        });
      }
      if (result.speech) playSpeech(result.speech.media_type, result.speech.audio_b64);
      setVoicePhase("idle");
      await loadSidebar();
    } catch {
      setVoiceError("Se cortó la conexión al enviar la orden por voz. Prueba de nuevo.");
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
      setVoiceError("Tu navegador no deja grabar audio en esta página.");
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
      setVoiceError("No se pudo usar el micrófono. Revisa que esté conectado y que el navegador tenga permiso.");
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
    setStreamStage("Buscando en tus documentos");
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
            ? "La organización llegó al presupuesto de IA de este mes."
            : askErrorMessage(errBody.detail),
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
              setStreamStage("Comprobando las citas");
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
        setError("Se cortó la conexión a mitad de la respuesta. Vuelve a preguntar.");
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
      setError(`No se pudo registrar tu decisión${body.detail ? ` (${body.detail})` : ""}. Prueba de nuevo.`);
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
    setNotice(
      approved
        ? { tone: "ok", text: "Listo, se hizo lo que confirmaste." }
        : { tone: "neutral", text: "Lo rechazaste: no se hizo nada." },
    );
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
        const head = t.role === "user" ? "### Pregunta" : `### ${APP_NAME}`;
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
          <p>Entra a tu cuenta para preguntarles a tus documentos.</p>
          <Link href="/login" className="btn">
            Iniciar sesión
          </Link>
        </div>
      </div>
    );
  }

  const visibleDocs = projectScope ? docs.filter((d) => d.project_id === projectScope) : docs;
  const scopeName =
    selectedDocIds.length > 0
      ? count(selectedDocIds.length, "documento elegido", "documentos elegidos")
      : projectScope
        ? (projects.find((p) => p.id === projectScope)?.name ?? "un proyecto")
        : "todos los documentos";
  const opening = Boolean(selectedConvId) && openedId !== selectedConvId && turns.length === 0;
  const lastQuestion = turns.reduce((last, t, idx) => (t.role === "user" ? idx : last), -1);
  const working = recording
    ? "Te estoy escuchando. Pulsa «Detener» cuando termines."
    : transcribing
      ? "Pasando a texto lo que dijiste"
      : streamStage;

  return (
    <AppShell current="assistant" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader
        title="Preguntar"
        actions={
          <>
            {turns.length > 0 && (
              <button type="button" className="btn-ghost assistant-download" onClick={exportMarkdown}>
                Descargar conversación
              </button>
            )}
            <button type="button" className="btn-secondary" onClick={() => void startNewConversation()}>
              Nueva conversación
            </button>
          </>
        }
      />

      {convs.length > 0 && (
        <details className="assistant-history">
          <summary>Conversaciones anteriores ({convs.length})</summary>
          <ul>
            {convs.map((c) => (
              <li key={c.id}>
                <button
                  type="button"
                  className="btn-ghost"
                  aria-current={selectedConvId === c.id ? "true" : undefined}
                  onClick={() => setSelectedConvId(c.id)}
                >
                  {formatDateTimeCL(c.updated_at)}
                </button>
                <span className="quiet">{c.messages === 0 ? "vacía" : count(c.messages, "mensaje", "mensajes")}</span>
              </li>
            ))}
          </ul>
          <p className="quiet">
            Para borrar alguna, ve a <Link href="/conversations">Conversaciones</Link>.
          </p>
        </details>
      )}

      <section className="assistant-thread" aria-label="Conversación">
        {opening ? (
          <p>Abriendo la conversación</p>
        ) : turns.length === 0 && !streamingText ? (
          <div className="assistant-blank">
            <h2>Pregunta como se lo preguntarías a alguien de la oficina</h2>
            <p>
              Por ejemplo, qué día vence el arriendo del local o cuánto le compraron a un proveedor en diciembre. La
              respuesta viene con el documento y la página, para que lo leas tú antes de confiar.
            </p>
          </div>
        ) : (
          <>
            {turns.map((t, idx) =>
              t.role === "user" ? (
                <h2
                  key={`${t.seq}-${idx}`}
                  className="assistant-question"
                  ref={idx === lastQuestion ? lastQuestionRef : undefined}
                >
                  {t.text}
                  {t.via_voice && <span className="quiet">La dijiste en voz alta</span>}
                </h2>
              ) : (
                <div key={`${t.seq}-${idx}`} className="assistant-answer">
                  <div className="assistant-said">
                    <p className="assistant-text">{t.text}</p>
                    {t.abstained && (
                      <p className="assistant-unsure">
                        Tus documentos no lo dicen con claridad. Prueba con otras palabras o elige en cuáles buscar.
                      </p>
                    )}

                    {t.tables?.map((tbl, tidx) => (
                      <div key={tidx} className="assistant-table">
                        <h3>{tbl.title}</h3>
                        <div className="table-wrap" tabIndex={0} role="region" aria-label={tbl.title}>
                          <table>
                            <thead>
                              <tr>
                                {tbl.columns.map((col) => (
                                  <th key={col}>{fieldLabel(col)}</th>
                                ))}
                              </tr>
                            </thead>
                            <tbody>
                              {tbl.rows.map((r, ridx) => (
                                <tr key={ridx}>
                                  {r.map((cell, cidx) => (
                                    <td key={cidx} className="printed">
                                      {fieldLabel(toShown(String(cell ?? "")))}
                                    </td>
                                  ))}
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    ))}

                    {t.conflicts && t.conflicts.length > 0 && (
                      <AlertBanner tone="warn">
                        Los documentos citados se contradicen en esto. Ábrelos y compáralos antes de decidir.
                      </AlertBanner>
                    )}

                    {t.pending_action &&
                      (t.pending_action.status === "pending" ? (
                        <div className="assistant-confirm">
                          <h3>Esto necesita tu confirmación</h3>
                          <p>{t.pending_action.summary}</p>
                          <div className="toolbar">
                            <button
                              type="button"
                              className="btn-danger"
                              onClick={() => void resolvePendingAction(t.pending_action!.id, true)}
                            >
                              Confirmar y ejecutar
                            </button>
                            <button
                              type="button"
                              className="btn-secondary"
                              onClick={() => void resolvePendingAction(t.pending_action!.id, false)}
                            >
                              Rechazar
                            </button>
                          </div>
                        </div>
                      ) : (
                        <p className="assistant-decided">
                          {t.pending_action.status === "executed" && <PenTick seed={t.pending_action.id} draw />}
                          <span>
                            {t.pending_action.summary}{" "}
                            <span className="quiet">
                              {ACTION_STATUS[t.pending_action.status] ?? t.pending_action.status}
                            </span>
                          </span>
                        </p>
                      ))}

                    <button
                      type="button"
                      className="btn-ghost btn-sm assistant-listen"
                      onClick={() => void speakTurn(t)}
                      aria-label="Escuchar respuesta en audio"
                    >
                      Escuchar
                    </button>
                  </div>
                  <Sources sources={t.citations ?? []} />
                </div>
              ),
            )}

            {streamingText && (
              <div className="assistant-answer">
                <p className="assistant-text">{streamingText}</p>
              </div>
            )}
          </>
        )}
      </section>

      <div className="assistant-dock">
        {error && (
          <AlertBanner tone="danger" role="alert">
            {error}
          </AlertBanner>
        )}
        {notice && <AlertBanner tone={notice.tone}>{notice.text}</AlertBanner>}

        {audioUrl && (
          <div className="assistant-audio" role="group" aria-label="Respuesta en audio">
            <span className="quiet">{audioPlaying ? "Leyendo la respuesta" : "Respuesta en audio"}</span>
            <audio
              ref={audioElemRef}
              src={audioUrl}
              controls
              onPlay={() => setAudioPlaying(true)}
              onPause={() => setAudioPlaying(false)}
              onEnded={() => setAudioPlaying(false)}
            />
            <label className="inline-check">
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
            <button type="button" className="btn-ghost btn-sm" onClick={stopAudioPlayback}>
              Cerrar audio
            </button>
          </div>
        )}

        <form onSubmit={sendMessage} className="assistant-ask">
          <label className="sr-only" htmlFor="assistant-prompt">
            Tu pregunta
          </label>
          <textarea
            id="assistant-prompt"
            rows={2}
            value={promptText}
            onChange={(e) => setPromptText(e.target.value)}
            placeholder="Un monto, un plazo, una cláusula"
          />
          <p className="assistant-working" role="status">
            {working}
          </p>
          <div className="assistant-tools">
            <details className="assistant-scope">
              <summary>
                Buscar en <strong>{scopeName}</strong>
              </summary>
              <div className="assistant-scope-options">
                <label>
                  Proyecto
                  <select
                    value={projectScope}
                    onChange={(e) => {
                      setProjectScope(e.target.value);
                      setSelectedDocIds([]);
                    }}
                  >
                    <option value="">Todos</option>
                    {projects.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                </label>
                {visibleDocs.length > 0 && (
                  <fieldset>
                    <legend>Solo en estos documentos</legend>
                    <div className="assistant-doc-picks">
                      {visibleDocs.map((d) => (
                        <label key={d.id} className="inline-check">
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
              </div>
            </details>
            <div className="toolbar assistant-inputs">
              <FilePicker
                label="Adjuntar archivo al asistente"
                button="Adjuntar"
                onPick={(files) => void attachFile(files?.[0])}
              />
              <button
                type="button"
                className={recording ? "btn-danger" : "btn-secondary"}
                onClick={() => void toggleMicRecording()}
                disabled={transcribing || voicePhase === "recording" || voicePhase === "sending"}
              >
                {recording ? "Detener" : "Dictar"}
              </button>
              {busy && (
                <button type="button" className="btn-secondary" onClick={cancelGeneration}>
                  Cancelar
                </button>
              )}
              <button type="submit" className="assistant-send" disabled={busy || !promptText.trim()}>
                {busy ? "Buscando" : "Preguntar"}
              </button>
            </div>
          </div>
        </form>
      </div>

      <div className="assistant-orders">
        <h2>Encargarle algo</h2>
        <details className="assistant-order">
          <summary>Dar una orden hablando</summary>
          <div className="stack">
            <p>
              Graba lo que necesitas y {APP_NAME} lo hace como si lo hubieras escrito. Lo delicado, como eliminar un
              documento, siempre te pide confirmar con un botón.
            </p>
            {voiceError && (
              <AlertBanner tone="danger" role="alert">
                {voiceError}
              </AlertBanner>
            )}
            <div className="toolbar">
              <button
                type="button"
                className={voicePhase === "recording" ? "btn-danger" : "btn-secondary"}
                onClick={() => void toggleVoiceCommand()}
                disabled={voicePhase === "sending" || recording || transcribing || busy || !orgId}
                aria-pressed={voicePhase === "recording"}
              >
                {voicePhase === "recording"
                  ? "Detener y enviar"
                  : voicePhase === "sending"
                    ? "Enviando la orden"
                    : "Grabar una orden"}
              </button>
              <label className="inline-check">
                <input
                  type="checkbox"
                  checked={speakAnswers}
                  onChange={(e) => setSpeakAnswers(e.target.checked)}
                />
                <span>Responder también en voz alta, en corto</span>
              </label>
            </div>
            <p role="status" aria-live="polite">
              {voicePhase !== "idle" && voicePhase !== "error" && voicePhaseLabel(voicePhase)}
              {voicePhase === "idle" &&
                voiceTranscript &&
                `Entendí «${voiceTranscript}». La respuesta está en la conversación.`}
            </p>
          </div>
        </details>
        {orgId && <AgentPlanPanel orgId={orgId} projectScope={projectScope} selectedDocIds={selectedDocIds} />}
      </div>
    </AppShell>
  );
}
