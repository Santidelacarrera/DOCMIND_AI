# Arquitectura Multimodal — DOCMIND AI 1.0

Este documento describe la integración de voz por turnos (STT/TTS), adjuntos multimodales en chat y preparación para voz en tiempo real (`backend/app/multimodal/` y `backend/app/routers/multimodal.py`).

## 1. Comunicación por Voz por Turnos (STT y TTS)

- **Validación de firmas binarias (magic bytes):** `validate_audio_upload` verifica encabezados WAV (`RIFF....WAVE`), MP3 (`ID3` o sync frame), OGG (`OggS`), WebM (`1A 45 DF A3`) y M4A (`ftyp`), además de `Content-Type`, tamaño máximo (`AUDIO_MAX_UPLOAD_BYTES`, por defecto 10 MB) y duración máxima (`AUDIO_MAX_DURATION_SECONDS`, por defecto 120 s).
- **Retención cero por defecto:** las grabaciones de micrófono procesadas en `POST /api/v1/assistant/voice/transcribe` permanecen únicamente en memoria durante la transcripción y **no** se almacenan en disco, S3 ni base de datos (`audio_retained: false`).
- **Misma regla de evidencia en audio que en texto:** `POST /api/v1/assistant/voice/synthesize` permite referenciar `conversation_id` + `turn_seq` de una respuesta ya verificada del asistente; el texto hablado proviene del turno persistido y cifrado en `ConversationMessage`, impidiendo que el TTS invente hechos ausentes en la respuesta escrita.
- **Revisión humana previa al envío:** en `/assistant`, la transcripción devuelta se inserta en el cuadro de texto editable para que el usuario la corrija antes de enviarla al orquestador.

## 2. Adjuntos de Imágenes y Documentos en Chat

- `POST /api/v1/assistant/attachments` delega directamente en la tubería de ingesta segura de documentos (`documents.upload_document`), aplicando validación de *magic bytes*, antivirus ClamAV (fail-closed en producción), protección contra bombas ZIP, OCR en páginas escaneadas, aislamiento por proyecto y cuota del plan.

## 3. Control de Costos de Audio y Adaptadores

- `AudioAdapter` desacopla `MockAudioAdapter` (local/offline) de `OpenAIAudioAdapter` (`whisper-1` y `tts-1`, fail-closed sin `OPENAI_API_KEY`).
- Toda operación `stt` y `tts` queda registrada en `ai_usage_events` (`audio_seconds`, `estimated_cost_microusd`) y sujeta a `AI_MONTHLY_BUDGET_USD`.

## 4. Voz Bidireccional en Tiempo Real (WebSocket bajo Feature Flag)

- El endpoint [`WS /api/v1/assistant/voice/realtime`](../backend/app/routers/multimodal.py) y el registro en memoria [`RealtimeSessionRegistry`](../backend/app/multimodal/realtime.py) implementan la sesión WebSocket bidireccional protegida detrás de `FEATURE_REALTIME_VOICE_ENABLED=false` y `GET /api/v1/assistant/realtime/config`.
- **Controles de acceso y cuotas:** la conexión exige autenticación por cabecera `Authorization: Bearer` o cookie `access_token` y membresía válida en `organization_id` (`4403` si la funcionalidad está deshabilitada o no autorizada, `4402` si excede el presupuesto/cuota IA, `4429` si supera `VOICE_REALTIME_MAX_CONCURRENT_SESSIONS=3` por usuario/organización).
- **Protocolo y reglas de evidencia:** soporta mensajes `ping`, `audio_chunk`, `interrupt` (*barge-in* para cancelar audio/generación en curso), `commit`, `text_turn` y `close`, midiendo latencia STT/respuesta/TTS sin persistir grabaciones crudas en disco/S3/BD y enrutando las respuestas exclusivamente por `orchestrator.run_assistant_turn` y `AudioAdapter` con registro de consumo en `ai_usage_events`.
