# Política de Privacidad y Protección de Datos — DOCMIND AI (Borrador Técnico)

> **Documento borrador — requiere revisión y aprobación de abogado antes de publicación o uso comercial.**

## 1. Marco Normativo Aplicable (Chile)

- **Ley N° 19.628** sobre Protección de la Vida Privada (normativa general vigente).
- **Ley N° 21.719**, cuya entrada en vigencia fue fijada para el **15 de octubre de 2027** según la modificación introducida por la **Ley N° 21.855** (que amplía el Consejo Directivo de la Agencia de Protección de Datos Personales a 5 consejeros).
- Los controles de seguridad de la plataforma (RLS, cifrado AES-GCM, Argon2id, MFA, enmascarado de PII y retención cero de voz) apoyan técnicamente la protección de la información, **sin constituir certificación jurídica automática**.

## 2. Datos Tratados y Finalidad

1. **Datos de cuenta y acceso:** correo electrónico, hash de contraseña (`Argon2id`), estado MFA (`mfa_enabled`) y registros de sesión para autenticación y seguridad.
2. **Documentos y expedientes corporativos:** cargados por cada organización cliente como *Responsable de Datos*. Se procesan exclusivamente para extracción, indexación híbrida aislada por tenant, comparación y respuesta con citas verificables.
3. **Consultas, conversaciones y voz:** el historial conversacional se cifra en reposo por organización (`AES-256-GCM`). Las grabaciones de voz enviadas a transcripción (`POST /api/v1/assistant/voice/transcribe`) operan con **retención cero por defecto** (`audio_retained: false`).

## 3. Retención y Eliminación

- Plazos configurables en plataforma: `RETENTION_DELETED_DAYS` (eliminación diferida tras papelera), `RETENTION_DOCUMENT_DAYS`, `CONVERSATION_RETENTION_DAYS`, `PLAN_RETENTION_DAYS` (planes del agente: orden, pasos y resultados, 30 días por defecto) y `AUTOMATION_RUN_RETENTION_DAYS` (historial de automatizaciones, 90 días por defecto).
- La eliminación de un documento revoca su visibilidad inmediata y agenda la eliminación de vectores en Qdrant (`vector_deletions`), fragmentos, archivos derivados y referencias conversacionales.

## 4. Derechos de los Titulares (ARCOP)

- **Acceso y Portabilidad:** `GET /api/v1/privacy/me/export` y `/privacy`.
- **Rectificación:** edición auditada de campos extraídos y actualización de cuenta.
- **Supresión / Oposición:** `DELETE /api/v1/privacy/me/history`, `DELETE /api/v1/documents/{id}` y canal formal pendiente de definición comercial (`privacidad@[dominio]`).

## 5. Subencargados y Transferencias Internacionales

Ver registro completo y salvaguardas en [SUBPROCESSORS.md](SUBPROCESSORS.md) y modelo contractual en [DPA_TEMPLATE_CL_21719.md](DPA_TEMPLATE_CL_21719.md).
