# Changelog — DOCMIND AI

## [Sin publicar]

### Cambios visibles en la API de extracción
- `fields[].trust` tiene un valor nuevo, `automatic_evidenced_ocr` (#154): el valor se encontró en texto leído por OCR, sin incidencias abiertas. Antes salía como `automatic_evidenced`. Un cliente que solo acepte `automatic_evidenced` sin revisión ahora deja fuera también estos valores; uno con una lista cerrada de valores de `trust` tiene que agregarlo. Los webhooks no llevan `trust` (solo `document_id`); la exportación CSV sí, con el valor tal cual.
- `fields[].evidence.source` (`embedded_text`, `ocr` o `docx`) indica de dónde salió el texto citado (#143). Los PDF mixtos procesados antes de #143 muestran `ocr` en todas sus páginas, y por eso `automatic_evidenced_ocr`, hasta que se reprocesan (ver `docs/API.md`).
- `method.confidence_calibrated` indica si la confianza de los campos pasó por un mapa de calibración (#145, #147); sin `CONFIDENCE_CALIBRATION_FILE` siempre es `false`.
- Un valor de una sola palabra encontrado solo ignorando tildes, y que el documento repite, va a revisión con `weak_evidence` (#149).

## [1.0.1] — 2026-12-16 (Ciclo autónomo de 10 iteraciones en `feat/docmind-1.1-autonomous`)

### Rendimiento, Base de Datos y Parser Tributario Chileno
- Añadido parser nativo para XML de Documentos Tributarios Electrónicos (DTE) del SII (`app/ingestion/dte_xml.py`) con `defusedxml`, bloqueo XXE/DTD/etiquetas activas, validación de RUT módulo 11 y extracción de folio, tipo DTE, emisor, receptor, IVA, totales e ítems; integrado en `.xml`, `pipeline.py`, `intelligence.py` (`sii-dte`) y UI (`/documents`).
- Optimizada la distancia de edición en `app/evaluation/metrics.py` con algoritmo bit-parallel de Myers + recorte prefijo/sufijo (evaluación con Tesseract 5.5.0 reducida a `28 s`, `0.6437 s/doc`).
- Migración reversible `alembic/versions/0016_performance_indexes.py` con 4 índices compuestos `(organization_id, created_at/updated_at)` sobre `documents`, `audit_logs`, `query_history` y `ai_usage_events`.
- Corregido `backend/alembic.ini` (`path_separator = os`), consolidación de dependencias compatibles (`fastapi`, `openai`, `pillow`, `python-multipart`, `setuptools`, `next 16.5.1`, `@types/react`, `@types/node`, `eslint 10.16.0`) y `test_readiness_security.py` para evitar falsos negativos en `backend-postgres-rls`.

### Asistente, Versionado y Experiencia de Usuario (`a11y` + `Ctrl+K`)
- Exportación auditada de conversaciones `GET /api/v1/conversations/{conversation_id}/export` (`format=md|json`) respetando redacción de turnos retirados tras borrado de fuentes y aislamiento multi-tenant.
- Comparación textual entre versiones documentales (`GET /api/v1/documents/{document_id}/versions/diff`) con recuento de líneas agregadas/eliminadas y selector visual en `/documents/[id]`.
- Paleta global de comandos `Ctrl+K` / `Cmd+K` (`frontend/components/CommandPalette.tsx`) con búsqueda viva en proyectos/documentos y navegación por teclado.
- Corregida preservación de `document_version` y `document_url` al recargar conversaciones en `frontend/app/assistant/page.tsx`, ajustado contraste WCAG 2.1 AA (`--ink-tertiary`, `--ink-muted`) y subrayado de enlaces en `frontend/app/styles.css`.
- Añadido `@axe-core/playwright` y nuevas pruebas E2E (`assistant.spec.ts`, `enterprise-flows.spec.ts`, `accessibility.spec.ts`) además de `test_agent_tools_coverage.py` (`tools.py` **55 % -> 87 %**).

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
