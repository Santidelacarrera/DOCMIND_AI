# Registro de Subencargados y Transferencias Internacionales — DOCMIND AI

> **Documento operativo en borrador — confirmar región final y contratos DPA con cada proveedor antes de clientes reales.**

| Subencargado / Proveedor | Rol técnico | Ubicación / Transferencia | Estado y salvaguarda recomendada |
|---|---|---|---|
| **Infraestructura gestionada (p. ej. AWS / GCP / Railway)** | Cómputo (`api`, `worker`, `web`, `scheduler`), PostgreSQL gestionado, Redis y almacenamiento S3 privado | EE. UU. o Región Sudamérica (`southamerica-east1`) | Firma de DPA corporativo, cifrado TLS/KMS en reposo y aislamiento VPC. |
| **Qdrant (autoalojado o Qdrant Cloud)** | Índice vectorial por `tenant_id` (almacena vectores y texto enmascarado de PII) | Región elegida del clúster | Preferir instancia privada autoalojada dentro de la misma VPC para evitar transferencia externa. |
| **Google Cloud Vertex AI / Proveedor LLM autorizado** | Inferencia generativa opcional y síntesis controlada | EE. UU. / Región Vertex seleccionada | **Obligatorio** usar tier empresarial con *Zero Data Retention* y CDPA firmado (`LLM_PROVIDER=vertex`), nunca AI Studio para datos reales. |
| **Proveedor de Audio (p. ej. OpenAI Whisper/TTS, opcional)** | Transcripción y síntesis por turnos cuando `AUDIO_PROVIDER != mock` | EE. UU. | Opt-in explícito por organización; retención cero local en DOCMIND AI (`audio_retained: false`). |
| **Pasarela de pagos (Stripe / Mercado Pago / Transbank)** | Suscripciones y cobros cuando `BILLING_LIVE_ENABLED=true` | Chile / EE. UU. | Recibe identificadores de cliente/suscripción y montos; Stripe y Mercado Pago también el correo de quien contrata, y Stripe el nombre de la organización; actualmente desactivado (`Sandbox` por defecto). |
| **Servicio SMTP transaccional (p. ej. SES / Postmark / Resend)** | Envío de invitaciones y recuperación de contraseña | EE. UU. / UE | Nunca envía contenido de documentos; requiere DPA del proveedor. |

**Procesamiento 100 % local sin salida a terceros:** embeddings ONNX (`EMBEDDING_PROVIDER=local`), OCR Tesseract, detección PII Chile (RUT módulo 11) y detección de contradicciones.
