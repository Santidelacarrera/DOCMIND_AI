// Unit tests for the spoken-order helpers of /assistant (M10). Synthetic data only; no network.
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  audioFileName,
  buildVoiceCommandForm,
  decodeSpeech,
  parseVoiceCommandResponse,
  voiceErrorMessage,
  voicePhaseLabel,
} from "../../lib/voiceCommand.ts";

const PENDING = {
  id: "11111111-1111-4111-8111-111111111111",
  tool_name: "delete_document",
  summary: "Eliminar el documento 'prueba-sintetica.pdf' de la organización.",
  status: "pending",
  expires_at: "2026-12-25T12:00:00+00:00",
};

function answer(overrides: Record<string, unknown> = {}) {
  return {
    transcript: "Elimina el documento de prueba",
    language: "es-CL",
    audio_retained: false,
    agent: {
      conversation_id: "22222222-2222-4222-8222-222222222222",
      seq: 2,
      answer: "Esta acción requiere tu confirmación explícita.",
      abstained: false,
      citations: [{ document_id: "d1", document: "prueba.pdf", page: 3, excerpt: "texto literal" }],
      conflicts: [],
      tables: [],
      tool_calls: [{ tool: "request_sensitive_action" }],
      pending_action: PENDING,
    },
    confirmation_required: true,
    speech: null,
    speech_skipped_reason: "NOT_REQUESTED",
    ...overrides,
  };
}

describe("voice command helpers", () => {
  it("labels each phase and is silent when idle", () => {
    assert.equal(voicePhaseLabel("idle"), "");
    assert.match(voicePhaseLabel("recording"), /Grabando/);
    assert.match(voicePhaseLabel("sending"), /Enviando/);
    assert.match(voicePhaseLabel("error"), /no se pudo/);
  });

  it("names the recording after the recorder's mime type", () => {
    assert.equal(audioFileName("audio/webm;codecs=opus"), "orden-voz.webm");
    assert.equal(audioFileName("audio/ogg; codecs=opus"), "orden-voz.ogg");
    assert.equal(audioFileName("audio/mp4"), "orden-voz.m4a");
    assert.equal(audioFileName("audio/wav"), "orden-voz.wav");
    assert.equal(audioFileName("audio/mpeg"), "orden-voz.mp3");
    assert.equal(audioFileName(""), "orden-voz.webm");
  });

  it("builds the multipart form with scope, documents (max 25) and speak flag", async () => {
    const audio = new Blob([new Uint8Array([0x1a, 0x45, 0xdf, 0xa3])], { type: "audio/webm" });
    const docs = Array.from({ length: 30 }, (_, i) => `doc-${i}`);
    const fd = buildVoiceCommandForm(audio, { conversationId: "c1", projectId: "p1", documentIds: docs, speak: true });
    assert.equal(fd.get("language"), "es-CL");
    assert.equal(fd.get("conversation_id"), "c1");
    assert.equal(fd.get("project_id"), "p1");
    assert.equal(fd.getAll("document_ids").length, 25);
    assert.equal(fd.get("speak"), "true");
    const file = fd.get("file") as File;
    assert.equal(file.name, "orden-voz.webm");
    assert.equal((await file.arrayBuffer()).byteLength, 4);

    const bare = buildVoiceCommandForm(audio);
    assert.equal(bare.get("conversation_id"), null);
    assert.equal(bare.get("project_id"), null);
    assert.equal(bare.getAll("document_ids").length, 0);
    assert.equal(bare.get("speak"), "false");
  });

  it("maps server error codes to Spanish messages", () => {
    assert.match(voiceErrorMessage(422, "EMPTY_TRANSCRIPT"), /No se entendió/);
    assert.match(voiceErrorMessage(415, "INVALID_AUDIO_SIGNATURE"), /no es un audio válido/);
    assert.match(voiceErrorMessage(413, "REQUEST_TOO_LARGE"), /demasiado grande/);
    assert.match(voiceErrorMessage(429, undefined), /Espera un minuto/);
    assert.match(voiceErrorMessage(403, "INSUFFICIENT_SCOPE"), /credencial/);
    assert.match(voiceErrorMessage(403, { nested: true }), /No tienes acceso/);
    assert.match(voiceErrorMessage(401, undefined), /sesión expiró/);
    assert.equal(voiceErrorMessage(500, "X"), "No se pudo procesar la orden por voz.");
  });

  it("keeps a pending action pending and flags that it needs the button", () => {
    const parsed = parseVoiceCommandResponse(answer());
    assert.equal(parsed.transcript, "Elimina el documento de prueba");
    assert.equal(parsed.agent.pending_action?.id, PENDING.id);
    assert.equal(parsed.agent.pending_action?.status, "pending");
    assert.equal(parsed.confirmationRequired, true);
    assert.equal(parsed.agent.citations[0].page, 3);
    assert.equal(parsed.speech, null);

    // Even if the flag were missing, a pending action still requires confirmation.
    const noFlag = parseVoiceCommandResponse(answer({ confirmation_required: undefined }));
    assert.equal(noFlag.confirmationRequired, true);

    const plain = parseVoiceCommandResponse(
      answer({ confirmation_required: false, agent: { ...answer().agent, pending_action: null } }),
    );
    assert.equal(plain.confirmationRequired, false);
    assert.equal(plain.agent.pending_action, null);
  });

  it("rejects bodies that are not a voice command answer", () => {
    assert.throws(() => parseVoiceCommandResponse({}), /INVALID_VOICE_COMMAND_RESPONSE/);
    assert.throws(() => parseVoiceCommandResponse(null), /INVALID_VOICE_COMMAND_RESPONSE/);
    assert.throws(() => parseVoiceCommandResponse({ transcript: "x", agent: {} }), /INVALID_VOICE_COMMAND_RESPONSE/);
  });

  it("decodes the spoken answer", () => {
    const b64 = Buffer.from("RIFF0000WAVE").toString("base64");
    const parsed = parseVoiceCommandResponse(
      answer({ speech: { media_type: "audio/wav", audio_b64: b64, duration_seconds: 1 } }),
    );
    assert.equal(parsed.speech?.media_type, "audio/wav");
    const bytes = decodeSpeech(parsed.speech!.audio_b64);
    assert.equal(Buffer.from(bytes).toString("ascii", 0, 4), "RIFF");
  });
});
