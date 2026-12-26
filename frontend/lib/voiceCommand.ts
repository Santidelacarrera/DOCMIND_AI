// Pure helpers for spoken orders to the agent on /assistant (DocuMind 2.0, M10).
// The shapes mirror POST /api/v1/assistant/voice/command. A spoken order never confirms anything:
// a pending action returned here is resolved only with the explicit "Confirmar y ejecutar" button.

export type VoicePhase = "idle" | "recording" | "sending" | "error";

export type VoiceCitation = {
  document_id: string;
  document: string;
  page: number;
  excerpt: string;
  document_version?: number;
  document_url?: string;
};

export type VoiceTable = { title: string; columns: string[]; rows: string[][] };

export type VoicePendingAction = {
  id: string;
  tool_name: string;
  summary: string;
  status: string;
  expires_at: string;
};

export type VoiceAgentAnswer = {
  conversation_id: string | null;
  seq: number | null;
  answer: string;
  abstained: boolean;
  citations: VoiceCitation[];
  conflicts: Array<{ kind?: string; sources?: Array<{ document?: string; page?: number; text?: string }> }>;
  tables: VoiceTable[];
  tool_calls: Array<{ tool: string }>;
  pending_action: VoicePendingAction | null;
};

export type VoiceSpeech = { media_type: string; audio_b64: string; duration_seconds: number };

export type VoiceCommandResult = {
  transcript: string;
  agent: VoiceAgentAnswer;
  confirmationRequired: boolean;
  speech: VoiceSpeech | null;
};

export const VOICE_COMMAND_PATH = "/api/v1/assistant/voice/command";

export function voicePhaseLabel(phase: VoicePhase): string {
  switch (phase) {
    case "recording":
      return "Grabando tu orden… pulsa «Detener y enviar» cuando termines.";
    case "sending":
      return "Enviando la orden al agente…";
    case "error":
      return "La orden por voz no se pudo completar.";
    default:
      return "";
  }
}

/** File name the server sees for the recording, from the MediaRecorder mime type. */
export function audioFileName(mimeType: string): string {
  const base = mimeType.split(";")[0].trim().toLowerCase();
  if (base.includes("ogg")) return "orden-voz.ogg";
  if (base.includes("mp4") || base.includes("m4a") || base.includes("aac")) return "orden-voz.m4a";
  if (base.includes("wav")) return "orden-voz.wav";
  if (base.includes("mpeg") || base.includes("mp3")) return "orden-voz.mp3";
  return "orden-voz.webm";
}

export type VoiceCommandOptions = {
  conversationId?: string;
  projectId?: string;
  documentIds?: string[];
  speak?: boolean;
  language?: string;
};

export function buildVoiceCommandForm(audio: Blob, options: VoiceCommandOptions = {}): FormData {
  const fd = new FormData();
  fd.append("file", audio, audioFileName(audio.type || "audio/webm"));
  fd.append("language", options.language || "es-CL");
  if (options.conversationId) fd.append("conversation_id", options.conversationId);
  if (options.projectId) fd.append("project_id", options.projectId);
  for (const id of (options.documentIds ?? []).slice(0, 25)) fd.append("document_ids", id);
  fd.append("speak", options.speak ? "true" : "false");
  return fd;
}

const ERROR_MESSAGES: Record<string, string> = {
  EMPTY_AUDIO: "La grabación llegó vacía. Vuelve a intentarlo.",
  AUDIO_TOO_LARGE: "La grabación es demasiado grande. Graba una orden más corta.",
  AUDIO_DURATION_EXCEEDED: "La grabación supera la duración máxima permitida.",
  UNSUPPORTED_AUDIO_TYPE: "El formato de audio de tu navegador no es compatible.",
  INVALID_AUDIO_SIGNATURE: "El archivo no es un audio válido.",
  MALWARE_DETECTED: "El audio fue bloqueado por el antivirus.",
  ANTIVIRUS_UNAVAILABLE: "El antivirus no está disponible; intenta más tarde.",
  EMPTY_TRANSCRIPT: "No se entendió ninguna orden en la grabación. Habla más cerca del micrófono.",
  TRANSCRIPT_TOO_LONG: "La orden es demasiado larga. Divídela en órdenes más cortas.",
  TOO_MANY_DOCUMENTS: "Acota a 25 documentos como máximo.",
  VOICE_DISABLED: "Las órdenes por voz están desactivadas en esta instalación.",
  AGENT_DISABLED: "El agente está desactivado en esta instalación.",
  AI_BUDGET_EXCEEDED: "La organización alcanzó el presupuesto mensual configurado de IA.",
  RATE_LIMITED: "Demasiadas órdenes seguidas. Espera un minuto e inténtalo de nuevo.",
  INSUFFICIENT_SCOPE: "Esta credencial no tiene permiso para usar el agente.",
  FORBIDDEN: "No tienes acceso a esta organización o proyecto.",
  CONVERSATION_NOT_FOUND: "La conversación ya no existe. Empieza una nueva.",
  AUDIO_PROVIDER_UNAVAILABLE: "El servicio de transcripción no está disponible.",
  AUDIO_TRANSCRIPTION_FAILED: "El servicio de transcripción falló. Intenta de nuevo.",
};

export function voiceErrorMessage(status: number, detail: unknown): string {
  if (typeof detail === "string" && ERROR_MESSAGES[detail]) return ERROR_MESSAGES[detail];
  if (status === 413) return ERROR_MESSAGES.AUDIO_TOO_LARGE;
  if (status === 429) return ERROR_MESSAGES.RATE_LIMITED;
  if (status === 401) return "Tu sesión expiró. Vuelve a iniciar sesión.";
  if (status === 403) return ERROR_MESSAGES.FORBIDDEN;
  return "No se pudo procesar la orden por voz.";
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}

function parsePending(value: unknown): VoicePendingAction | null {
  const p = asRecord(value);
  if (typeof p.id !== "string" || !p.id) return null;
  return {
    id: p.id,
    tool_name: String(p.tool_name ?? ""),
    summary: String(p.summary ?? ""),
    status: String(p.status ?? "pending"),
    expires_at: String(p.expires_at ?? ""),
  };
}

function parseCitation(value: unknown): VoiceCitation {
  const c = asRecord(value);
  return {
    document_id: String(c.document_id ?? ""),
    document: String(c.document ?? "Documento"),
    page: Number(c.page ?? 1),
    excerpt: String(c.excerpt ?? ""),
    document_version: c.document_version !== undefined && c.document_version !== null ? Number(c.document_version) : undefined,
    document_url: typeof c.document_url === "string" ? c.document_url : undefined,
  };
}

/** Validate the server answer into a typed result; throws on a body that is not a voice command answer. */
export function parseVoiceCommandResponse(body: unknown): VoiceCommandResult {
  const root = asRecord(body);
  const agent = asRecord(root.agent);
  if (typeof root.transcript !== "string" || typeof agent.answer !== "string") {
    throw new Error("INVALID_VOICE_COMMAND_RESPONSE");
  }
  const speechRaw = asRecord(root.speech);
  const speech =
    typeof speechRaw.audio_b64 === "string" && speechRaw.audio_b64
      ? {
          media_type: String(speechRaw.media_type ?? "audio/wav"),
          audio_b64: speechRaw.audio_b64,
          duration_seconds: Number(speechRaw.duration_seconds ?? 0),
        }
      : null;
  const pending = parsePending(agent.pending_action);
  return {
    transcript: root.transcript,
    agent: {
      conversation_id: typeof agent.conversation_id === "string" ? agent.conversation_id : null,
      seq: typeof agent.seq === "number" ? agent.seq : null,
      answer: agent.answer,
      abstained: Boolean(agent.abstained),
      citations: Array.isArray(agent.citations) ? agent.citations.map(parseCitation) : [],
      conflicts: Array.isArray(agent.conflicts) ? (agent.conflicts as VoiceAgentAnswer["conflicts"]) : [],
      tables: Array.isArray(agent.tables) ? (agent.tables as VoiceTable[]) : [],
      tool_calls: Array.isArray(agent.tool_calls) ? (agent.tool_calls as Array<{ tool: string }>) : [],
      pending_action: pending,
    },
    // Trust the pending action itself, not only the flag: anything pending needs the button.
    confirmationRequired: Boolean(root.confirmation_required) || pending?.status === "pending",
    speech,
  };
}

/** Bytes of the base64 speech, for a Blob the page can play. */
export function decodeSpeech(audioB64: string): Uint8Array<ArrayBuffer> {
  const binary = atob(audioB64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return bytes;
}
