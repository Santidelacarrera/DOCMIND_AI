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

## 4. Evaluación de Voz en Tiempo Real (Feature Flag)

- `GET /api/v1/assistant/realtime/config` expone el estado del flag `FEATURE_REALTIME_VOICE_ENABLED` (desactivado `false` por defecto hasta habilitar pasarela WebRTC/WebSocket dedicada con control de concurrencia, cancelación por *barge-in* y límites de sesión).
