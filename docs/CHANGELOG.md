# Changelog — DOCMIND AI

## [1.0.0] — 2026-12-16 (Rama `feat/docmind-1.0-enterprise`)

### Seguridad y Cumplimiento Empresarial
- Implementada autenticación MFA TOTP (RFC 6238 en `app/mfa.py`) con secreto cifrado AES-256-GCM.
- Añadidos flujos de recuperación de contraseña (`password-reset/request` y `confirm` sin enumeración), cambio de clave y revocación global de sesiones (`sessions/revoke-all`).
- Añadidas tablas `agent_pending_actions` y `ai_usage_events` cubiertas por PostgreSQL RLS (`alembic/versions/0015_enterprise_security_agent_costs.py` y `app/rls.py`).
- Actualizado marco normativo chileno a **Ley N° 19.628** vigente y **Ley N° 21.719 modificada por Ley N° 21.855** (**15 de octubre de 2027**, Consejo Directivo de 5 consejeros), incorporando `PRIVACY.md`, `TERMS_OF_SERVICE_DRAFT_CL.md` y `SUBPROCESSORS.md`.

### DocMind Assistant y Multimodalidad
- Nuevo módulo `app/agent/` (`cost.py`, `tools.py`, `orchestrator.py`) y `routers/assistant.py`: 10 herramientas ORM acotadas por organización/proyecto, citas verificables por ID real, abstención natural, detección de contradicciones, streaming SSE, confirmación humana obligatoria para acciones sensibles y presupuesto mensual IA en USD.
- Nuevo módulo `app/multimodal/` (`audio.py`) y `routers/multimodal.py`: STT/TTS por turnos con validación por *magic bytes*, retención cero de grabaciones por defecto, síntesis restringida a texto verificado del asistente, adjuntos directos en chat y configuración *feature-flagged* para voz en tiempo real (`FEATURE_REALTIME_VOICE_ENABLED=false`).

### Experiencia Visual (*Archival Precision*, `es-CL`) y Producto
- Rediseño integral del frontend (`frontend/`) en español de Chile (`es-CL`), formato CLP/RUT/fechas locales, barra lateral corporativa `AppShell`, visor partido con búsqueda y salto a página citada, historial de versiones, papelera con restauración (`include_deleted`) y analítica real de 14 días (`GET /api/v1/dashboard/summary`).
- Operación empresarial: `--acceptance` en `staging_smoke.py`, perfiles `10|50|100` en scripts de carga, alertas Prometheus y runbooks RPO/RTO en `OPERATIONS.md`.
