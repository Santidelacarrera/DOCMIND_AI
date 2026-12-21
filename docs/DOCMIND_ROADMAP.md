# DocMind AI — Roadmap (1.0 y 1.1)

## DOCMIND AI 1.0 y Ciclo de Endurecimiento v1.0.1 (Ramas `feat/docmind-1.0-enterprise` y `feat/docmind-1.1-autonomous`)
- Seguridad Zero Trust: MFA TOTP, recuperación de contraseña, revocación de sesiones, SSO OIDC con PKCE S256 tras `FEATURE_SSO_OIDC_ENABLED=false`, RLS hasta migración `0016` y validación en vivo Qdrant + ClamAV EICAR + Moto S3 + Mailpit (`test_live_services.py` 4/4).
- Experiencia visual *Archival Precision* en español de Chile (`es-CL`), onboarding guiado `/onboarding`, visor partido con búsqueda/resaltado, diff textual entre versiones (`v1` vs `v2`), paleta global `Ctrl+K`, contraste WCAG 2.1 AA verificado con `@axe-core/playwright`, analítica real y papelera recuperable.
- Ingesta nativa de XML tributario SII DTE (`defusedxml`), optimización de distancia de edición (Myers bit-parallel) e índices compuestos multi-tenant (`0016`).
- **DocMind Assistant** multimodal: 10 herramientas ORM (`tools.py` 87 % cobertura), streaming SSE, citas por afirmación con versión preservada, exportación auditada (`MD`/`JSON`), abstención, detección de contradicciones, confirmaciones humanas, control de costos IA, voz STT/TTS con retención cero y pasarela WebSocket `WS /api/v1/assistant/voice/realtime` tras `FEATURE_REALTIME_VOICE_ENABLED=false`.
- Cumplimiento normativo chileno actualizado (Ley N° 19.628 / Ley N° 21.719 modificada por **Ley N° 21.855** -> **15 de octubre de 2027**).

## Siguiente versión — DOCMIND AI 1.1 (Tras 3 pilotos comerciales)
1. **Activación en producción de voz bidireccional en tiempo real (`FEATURE_REALTIME_VOICE_ENABLED=true`):** validar en staging con `AUDIO_PROVIDER=openai` o pasarela WebRTC de baja latencia sobre `WS /api/v1/assistant/voice/realtime` según feedback de pilotos.
2. **Habilitación en producción de SSO OIDC y evaluación SAML 2.0:** activar `FEATURE_SSO_OIDC_ENABLED=true` con IdPs reales (Google Workspace / Microsoft Entra ID) y agregar SAML 2.0 si clientes Enterprise lo requieren.
3. **Conectores contables y ERP prioritarios en Chile:** validación tras pilotos (p. ej. Bsale, Defontana o Nubox y validación de firma electrónica SII sobre DTE reales según feedback de clientes).
4. **Evaluación neuronal NLI (`DebertaNLI`) y calibración de confianza:** tras reunir corpus anonimizado con autorización en pilotos.
5. **Activación controlada de pasarela comercial en vivo:** habilitar `BILLING_LIVE_ENABLED=true` con Stripe / Mercado Pago / Transbank previa aprobación comercial y legal.

---

## Histórico de Bloques Anteriores (2026-11-10)

Regla: no se abren funcionalidades nuevas mientras haya un P0 abierto en el flujo principal. Hoy no queda ningún P0 de código abierto; los bloqueos que quedan dependen de cuentas, datos o decisiones del propietario.

## Bloque 1 — P0, cerrado en esta sesión

1. ~~Stack reproducible con consulta en lenguaje natural~~ — Qdrant en Compose, imagen con `.[qdrant]`, Python 3.12. **Validado** (`staging_smoke.py --ask`).
2. ~~Abstención con evidencia insuficiente~~ — `ASK_MIN_EVIDENCE_COVERAGE`. **Validado** (abstención 1,0).
3. ~~Evaluación RAG reproducible~~ — `python -m app.evaluation.rag` y compuerta en CI. **Validado** en local; CI pendiente de ejecutarse en el PR.

## Bloque 2 — P1, siguiente

| Orden | Tarea | Criterio de aceptación | Depende de |
|---|---|---|---|
| 1 | Medir RAG con embedder semántico (`--embedder local`) | Informe con las mismas 28 preguntas; decidir modelo de producción | Descargar el modelo (gratuito, ~130 MB) |
| 2 | RLS fase 1–2 (roles + políticas sin `FORCE`) | Suite negativa pasa con el rol `docmind_app` en PostgreSQL 17 | Ninguna (diseño aprobado) |
| 3 | Corpus de extracción con campos chilenos (nombre, RUT con dígito verificador, fecha, folio, monto CLP, entidad, tipo) | Ground truth + normalización de RUT y montos + F1 por campo separando errores de OCR, extracción y validación | Nada para el corpus sintético; datos reales anonimizados requieren aprobación |
| 4 | Playwright e2e sobre el stack nuevo (incluida la página `/ask` con extracto) | `npm run test:e2e` en verde contra Compose | — |
| 5 | Pruebas de OCR no omitibles en CI | PDF escaneado sintético, CER medido | — |
| 6 | Dividir `main.py` en routers | Sin cambios de contrato; la prueba de tabla de rutas pasa | — |

## Bloque 3 — P2

* Respuestas generadas con LLM, manteniendo cita obligatoria por afirmación y evaluación de fidelidad.
* Snapshots de Qdrant y medición de RTO de reindexado.
* Retirar los pasos temporales de CI y limpiar las deprecaciones de pypdf.
* Índice de vigencia de los documentos de auditoría.

## Bloqueado por el propietario

* LLM de pago o Vertex AI para documentos reales (la capa gratuita de Gemini solo admite datos sintéticos).
* Documentos reales anonimizados para evaluar.
* Cuenta S3/KMS para validar el almacenamiento de producción.
* Despliegue de staging (`staging_smoke.py --ask` contra staging).
* Revisión jurídica de la licencia.

## Actualización 2026-11-10 (tarde)

Hecho: RAG semántico calibrado (28/28 con el multilingüe), modelo multilingüe por defecto con guarda anti-mezcla, revisión por confianza OCR por palabra, RLS fases 1–2 probadas en PostgreSQL 17, corpus chileno, Playwright de `/ask`, documentación de entrega (`INSTALLATION`, `ENVIRONMENT`, `TESTING`, `TROUBLESHOOTING`, `KNOWN_LIMITATIONS`, `DEMO_EMPRESARIAL`) y `DECISIONS_2026-11-10.md`.

Siguiente, por prioridad:
1. RLS fase 3 en staging (`SECURITY DEFINER`, `docmind_system`, `FORCE`).
2. Dividir `main.py` en routers sin cambiar contratos.
3. Evaluación con documentos reales anonimizados y LLM de pago (bloqueado por el propietario: cuenta y datos).
4. Retirar los pasos temporales del CI y medir RTO de reindexado de Qdrant.

## Actualización 2026-11-11

Hecho: CI sin los pasos temporales (sin `pull-requests: write`), `main.py` dividido en 7 routers con contrato idéntico (55 rutas, OpenAPI byte a byte), `scripts/reindex_vectors.py` con RTO medido (~31 min por 10 000 documentos y proceso), y el arranque desde `.env.example` protegido por una prueba (el e2e del PR #69 había fallado por un valor vacío).

Siguiente, por prioridad:
1. RLS fase 3 según el inventario de `RLS_DESIGN.md` (8 puntos), probada como `docmind_app` con `FORCE`, y activada solo tras staging.
2. Evaluación con documentos reales y LLM de pago (bloqueado: cuenta y datos del propietario).

## Actualización 2026-11-12

Hecho sin depender del propietario: RLS fase 3 implementada y probada con la suite completa como `docmind_app` (ADR-004, job `backend-postgres-rls`); proveedor Vertex AI listo; almacenamiento S3/KMS probado contra S3 en proceso (y corregido: un objeto ausente daba 500); servicio de copias programadas verificado con restauración; 11 reglas de alerta probadas con `promtool`, incluida la de gasto del LLM.

Lo que queda, todo del propietario:
1. Staging: desplegar, activar RLS (`RLS_DESIGN.md`, «Activación») y pasar `staging_smoke.py --ask`.
2. Proyecto de Vertex AI y medición con 30–50 documentos reales anonimizados.
3. Cuenta S3/KMS real (o base y bucket gestionados con sus copias) y conectar las alertas a Alertmanager.
4. Revisión jurídica de la licencia.

## Actualización 2026-11-16 — Cierre técnico y comercial SaaS

Hecho en código y validado:
1. **Procesamiento multiformato y OCR por página**: soporte validado para PDF (digital, escaneado y mixto), DOCX, TXT, MD, CSV, XLSX, PPTX e imágenes (`formats.py`, `ocr.py`), con guardas contra zip-bombs, NUL bytes y macros/contenido activo OOXML.
2. **Unificación completa ContextRAG**: portados `rag/safety.py` y `rag/aliases.py`; creado helper de respaldo verificable para Fase 3 (`scripts/contextrag_phase3_retire.py`, sin `DROP TABLE` hasta autorización).
3. **Inteligencia documental (`/intelligence`)**: plantillas (`invoice`, `dte_cl`, `contract`, `policy`, `receipt`), clasificación/tags automáticos, extracción determinista de entidades con cita, resúmenes por documento/proyecto, comparación multi-documento (JSON/CSV/XLSX) e historial `/ask` con redacción automática al borrar fuentes.
4. **Modelo comercial SaaS y pasarelas de pago (`/billing`)**: 5 planes (`FREE`, `STARTER`, `PROFESSIONAL`, `BUSINESS`, `ENTERPRISE`), `PLANS_CONFIG_JSON`, cuotas `402 QUOTA_EXCEEDED`, adaptadores `StripeAdapter`, `MercadoPagoAdapter`, `TransbankAdapter` y `SandboxPaymentAdapter`, máquina de 7 estados normalizados, dunning/morosidad y webhooks firmados HMAC con protección anti-replay e idempotencia (`BILLING_INTEGRATION.md`).
5. **Permisos granulares (`GRANULAR_PERMISSIONS.md`)**: alcance `documents:delete`, protección `Document.protected` con confirmación y `restore`, auto-concesión `write` al miembro creador de proyecto y filtrado de webhooks por `project_ids`.
6. **Operación y seguridad**: rotación planificada con doble clave en conversaciones (`CONVERSATION_PREVIOUS_ENCRYPTION_KEY`), `fetch_models.py` con verificación de espacio y manifiesto SHA-256, `pg_backup.sh` con firma `.sha256` y plantilla `alertmanager.yml` parametrizada.

Lo que queda (100 % dependiente de credenciales, datos, decisiones comerciales o revisión jurídica del propietario): ver [`FINAL_READINESS_REPORT.md`](FINAL_READINESS_REPORT.md).
