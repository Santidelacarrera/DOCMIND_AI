# DOCMIND AI

DOCMIND AI es una plataforma documental multiempresa diseñada para equipos que trabajan todos los días con grandes volúmenes de archivos administrativos, contables y legales: facturas tributarias, contratos, escrituras, pólizas, actas e informes financieros.

El proyecto parte de un problema concreto en estudios contables, departamentos de finanzas y estudios jurídicos: la información crítica queda repartida entre carpetas compartidas, PDF escaneados y planillas aisladas, y cuando se busca una cifra o una cláusula es difícil saber de qué documento salió, en qué página aparece o si contradice otro archivo del mismo expediente. DOCMIND AI centraliza esos archivos por organización y proyecto, extrae campos estructurados, somete los datos dudosos a revisión humana y permite consultar los documentos mediante lenguaje natural exigiendo respaldo verificable para cada afirmación.

---

## 1. Propuesta de valor

Frente a buscadores genéricos de archivos o chatbots que responden sin mostrar origen, el sistema se apoya en cuatro principios de diseño:

- **Trazabilidad antes que fluidez:** cada respuesta del asistente y cada campo extraído apunta al documento, versión, página y fragmento textual que lo sustenta. Si no existe respaldo suficiente en las fuentes autorizadas del usuario, el sistema se abstiene de responder en lugar de completar huecos.
- **Aislamiento por organización y por expediente:** los permisos se validan en el backend antes de recuperar fragmentos o ejecutar herramientas, combinando autenticación de usuario, concesiones por proyecto, claves API acotadas y soporte de Row-Level Security (RLS) en PostgreSQL.
- **Operación local sin costo por defecto:** el stack completo puede ejecutarse en desarrollo con modelos de embedding locales o léxicos (`hashing`) y adaptadores simulados (`mock`) para pruebas sin enviar documentos confidenciales a terceros.
- **Adaptación al contexto empresarial chileno:** validación de RUT mediante módulo 11, esquema base `dte_cl`, formatos numéricos y fechas en español de Chile (`es-CL`) y marco documental alineado con la transición entre la Ley N° 19.628 y la Ley N° 21.719 modificada por la Ley N° 21.855.

---

## 2. Funcionalidades implementadas

### Gestión documental y organización
- Organizaciones independientes, gestión de miembros con roles (`OWNER`, `ADMIN`, `MEMBER`, `VIEWER`) e invitaciones por correo.
- Proyectos y expedientes con control granular de acceso por usuario y por API key (`project_ids`).
- Carga múltiple mediante arrastrar y soltar, detección de duplicados por SHA-256 en documentos activos y versionado explícito (`POST /api/v1/documents/{document_id}/versions`).
- Búsqueda de texto, filtros por categoría, etiquetas, papelera recuperable con borrado lógico (`deleted_at`), documentos protegidos (`protected`) y políticas de retención configurables.

### Extracción estructurada y revisión humana
- Esquemas JSON versionados por organización y proyecto, además de plantillas predefinidas (`invoice`, `dte_cl`, `contract`, `policy`, `receipt`).
- Clasificación automática por documento, extracción determinista de entidades (fechas, montos, correos y RUT) y resúmenes por documento o proyecto.
- Bandeja de revisión humana que separa el valor original detectado del valor corregido, registra el usuario y la fecha de modificación y conserva la procedencia exacta de página y fragmento.
- Comparación multi-documento y exportaciones sanitizadas contra inyección de fórmulas en formatos JSON, CSV y XLSX.

### Administración, métricas y facturación SaaS
- Panel principal conectado a consultas SQL reales (`GET /api/v1/dashboard/summary` y `GET /api/v1/usage`) con conteo de documentos, cola de procesamiento, serie diaria de los últimos 14 días y gasto mensual estimado de IA.
- Claves API con alcances explícitos (incluyendo `documents:delete` opcional), webhooks salientes firmados con HMAC y validación anti-SSRF.
- Catálogo de 5 planes configurables (`FREE`, `STARTER`, `PROFESSIONAL`, `BUSINESS`, `ENTERPRISE`), alertas tempranas de consumo y límites automáticos (`402 QUOTA_EXCEEDED`).
- Adaptadores de pago desacoplados para Sandbox (activo por defecto), Stripe, Mercado Pago y Transbank, con máquina de estados e idempotencia en webhooks.

---

## 3. DocMind Assistant y capacidades multimodales

El asistente documental vive en [`backend/app/agent/`](backend/app/agent) y [`backend/app/routers/assistant.py`](backend/app/routers/assistant.py), con interfaz dedicada en `/assistant` ([`frontend/app/assistant/page.tsx`](frontend/app/assistant/page.tsx)):

- **Flujo contra alucinaciones:** valida permisos de organización, proyecto y documentos seleccionados; detecta patrones de prompt injection en la pregunta; consulta índices vectoriales (Qdrant) y léxicos (BM25 + RRF opcional); detecta contradicciones entre fragmentos; verifica cada afirmación contra la evidencia recuperada y entrega citas `[n]` con identificador, versión del documento, número de página y enlace directo al visor.
- **10 herramientas internas auditadas:** búsqueda documental y de fragmentos, agregación de montos e IVA, extracción de fechas y plazos, comparación de documentos, identificación de entidades, resumen, estado de procesamiento y solicitud de acciones sensibles. El modelo nunca genera ni ejecuta SQL libre contra la base de datos.
- **Confirmación humana explícita:** acciones destructivas como solicitar la eliminación de un documento crean una solicitud persistente (`AgentPendingAction`) que exige confirmación manual antes de ejecutarse y queda neutralizada si la consulta contiene patrones de prompt injection.
- **Memoria conversacional cifrada:** las conversaciones y sus mensajes se cifran por organización con AES-256-GCM mediante clave derivada HKDF (`CONVERSATION_ENCRYPTION_KEY`) y revalidan permisos en cada turno.
- **Voz y adjuntos multimodales:** [`backend/app/multimodal/audio.py`](backend/app/multimodal/audio.py) ofrece transcripción (STT) por turnos con paso previo de revisión humana del texto reconocido, síntesis de voz (TTS) interrumpible, límites de tamaño/duración y política de retención cero para el audio original crudo. Incluye también la pasarela bidireccional [`WS /api/v1/assistant/voice/realtime`](backend/app/multimodal/realtime.py) protegida tras `FEATURE_REALTIME_VOICE_ENABLED=false` por defecto. Además permite adjuntar imágenes, PDF o Word directo en la conversación y controlar el gasto acumulado mediante `AI_MONTHLY_BUDGET_USD`.

---

## 4. Procesamiento documental y visor

- **Formatos soportados:** PDF digitales y escaneados, documentos tributarios electrónicos XML del SII (`.xml`), Word (`.docx`), Excel (`.xlsx`), PowerPoint (`.pptx`), CSV, texto plano/Markdown (`.txt`, `.md`) e imágenes (`png`, `jpg`, `webp`, `tiff`).
- **Ingesta segura:** validación de extensión, MIME y magic bytes, rechazo de contenido activo y macros OOXML/JavaScript PDF, límites de páginas/tamaño, protección contra zip bombs, escaneo opcional con ClamAV (fail-closed cuando `ENVIRONMENT` es `staging` o `production`) y enmascarado de PII antes de indexar fragmentos en Qdrant.
- **OCR:** integración con Tesseract y Poppler (`OCR_LANGUAGES`), detección mixta por página y envío automático a revisión humana cuando la confianza promedio o de palabra queda bajo umbral (`OCR_REVIEW_THRESHOLD`, `OCR_WORD_REVIEW_THRESHOLD`).
- **Visor documental:** la ruta `/documents/[id]` presenta una vista dividida entre la navegación/búsqueda por página (con resaltado de texto citado) y las pestañas de campos extraídos, entidades, resumen y versiones (incluyendo comparación de diff entre versiones y paleta global `Ctrl+K`).

---

## 5. Arquitectura y stack tecnológico

DOCMIND AI sigue una arquitectura de monolito modular:

```text
Navegador (Next.js 16 / React 19 / TypeScript, puerto 3000)
   │ HTTP JSON + Cookies HttpOnly + CSRF + SSE
   ▼
API FastAPI (/api/v1, Python 3.12, puerto 8000)
   ├── PostgreSQL 17 (SQLAlchemy 2 + Alembic 0001..0016 + RLS por organizacion)
   ├── Almacenamiento (LocalStorageProvider en dev / S3StorageProvider + SSE-KMS)
   ├── Redis 7 (rate limiting + broker/backend de Celery)
   ├── Qdrant (indice vectorial filtrado por tenant_id y project_id)
   └── Worker / Scheduler Celery
          ├── Extraccion multiformato + OCR Tesseract/Poppler + ClamAV
          ├── Proveedores LLM (mock, openai, gemini, vertex) y Audio (mock, openai)
          └── Despacho de webhooks HMAC, retencion y reconciliacion
```

| Capa | Tecnologías principales | Propósito en el proyecto |
|---|---|---|
| Backend API y dominio | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic | Endpoints REST/SSE/WS (`91` paths OpenAPI, `113` rutas inventariadas en matriz de autorización), validación y migraciones |
| Base de datos y colas | PostgreSQL 17, psycopg 3, Celery 5, Redis 7 | Persistencia relacional con RLS, procesamiento asíncrono idempotente y tareas periódicas |
| Recuperación e IA | Qdrant, `fastembed` (ONNX), BM25, `cryptography`, adaptadores LLM/STT/TTS | Indexado vectorial aislado por tenant, búsqueda híbrida, verificación de citas y cifrado de hilos |
| Procesamiento archivos | `pypdf`, `pytesseract`, `openpyxl`, `python-docx`, `python-pptx`, `defusedxml`, `clamd` | Extracción de texto, tablas, DTE XML, metadatos y control de seguridad en ingesta |
| Frontend | Next.js 16.5.1, React 19.3, TypeScript 5.9, Playwright | Interfaz *Archival Precision* (`23` rutas App Router incluyendo `/onboarding`) localizada a `es-CL`, accesible WCAG 2.1 AA y pruebas E2E (`17` specs) |
| Observabilidad | Prometheus, Grafana, OpenTelemetry, JSON logging | Métricas de latencia, consumo IA, trazas distribuibles y reglas de alerta |

---

## 6. Estructura del repositorio

- [`backend/app/`](backend/app): núcleo FastAPI, routers (`routers/`), modelos (`models.py`), agente documental (`agent/`), multimodal (`multimodal/`), ingesta (`ingestion/`), RAG (`rag/`), planes/facturación (`plans.py`, `billing_providers.py`), RLS (`rls.py`), MFA (`mfa.py`) y evaluación (`evaluation/`).
- [`backend/alembic/`](backend/alembic): migraciones reversibles desde `0001` hasta `0016`.
- [`backend/tests/`](backend/tests): suite automatizada de API, seguridad, aislamiento multi-tenant, agente, multimodalidad, OCR, PostgreSQL/RLS y resiliencia.
- [`backend/scripts/`](backend/scripts): generación de matriz de autorización, smoke test de staging (`--acceptance`), reindexado vectorial y perfiles de carga.
- [`frontend/app/`](frontend/app): páginas App Router (`23` rutas, incluyendo `/onboarding`), componentes compartidos (`frontend/components/`) y utilidades (`frontend/lib/`).
- [`frontend/tests/e2e/`](frontend/tests/e2e): pruebas Playwright de flujo completo y diseño móvil.
- [`deploy/`](deploy): configuración de Prometheus, Alertmanager, Grafana, Collector OpenTelemetry y scripts de respaldo PostgreSQL.
- [`docs/`](docs): documentación técnica, auditorías, decisiones de arquitectura (ADR), cumplimiento legal Chile y planes de operación.

---

## 7. Instalación, variables de entorno y ejecución local

### Requisitos previos
- **Con Docker (stack completo):** Docker Engine con Compose v2 y al menos 4 GB de RAM disponibles.
- **Sin Docker (desarrollo local de código):** Python 3.12+ y Node.js 20+ (probado con Python 3.12.10 y Node.js 24). Opcionalmente `tesseract-ocr`, `poppler-utils` y `redis-server` si se desean ejecutar localmente pruebas de OCR real y cola Celery.

### Variables de entorno
La plantilla documentada vive en [`.env.example`](.env.example) y su esquema tipado en [`backend/app/core.py`](backend/app/core.py). Grupos principales:

- **Entorno y base de datos:** `ENVIRONMENT` (`development`, `staging`, `production`), `DATABASE_URL`, `DATABASE_SYSTEM_URL`, `RLS_ENFORCED`, `REDIS_URL`.
- **Seguridad y correo:** `JWT_SECRET` (mínimo 32 caracteres aleatorios en staging/producción), `COOKIE_SECURE`, `CSRF_ENABLED`, `CORS_ORIGINS`, `ANTIVIRUS_PROVIDER`, `METRICS_TOKEN`, `SMTP_HOST`, `FRONTEND_BASE_URL` y SSO OIDC opcional (`FEATURE_SSO_OIDC_ENABLED`, `OIDC_*`).
- **Almacenamiento e ingesta:** `STORAGE_PROVIDER` (`local` o `s3`), `S3_BUCKET`, `S3_REGION`, `S3_KMS_KEY_ID`, `MAX_UPLOAD_BYTES`, `MAX_PDF_PAGES`, `OCR_LANGUAGES`.
- **IA, RAG y multimodalidad:** `LLM_PROVIDER` (`mock`, `openai`, `gemini`, `vertex`), `EMBEDDING_PROVIDER` (`hashing` solo dev, `local`, `openai`), `QDRANT_URL`, `RETRIEVAL_MODE`, `ASK_MODE`, `CONVERSATION_ENCRYPTION_KEY`, `FEATURE_AGENT_ENABLED`, `FEATURE_VOICE_ENABLED`, `FEATURE_REALTIME_VOICE_ENABLED`, `AUDIO_PROVIDER`, `AI_MONTHLY_BUDGET_USD`.
- **Facturación y planes:** `BILLING_PROVIDER` (`sandbox` por defecto), `BILLING_LIVE_ENABLED` (`false` por defecto), `PLANS_CONFIG_JSON`.

Nunca incluyas claves reales, tokens ni archivos `.env` con secretos en Git.

### Ejecución local

#### Opción A: Stack completo con Docker Compose
```bash
cp .env.example .env
docker compose up --build -d --wait
```
Levanta `db` (PostgreSQL 17), `redis`, `qdrant`, `api` (puerto 8000), `worker`, `scheduler` y `web` (puerto 3000). Para añadir el perfil de observabilidad: `docker compose --profile observability up -d`.

#### Opción B: Backend y Frontend por separado (sin Docker)
Backend (usando SQLite local por defecto fuera de Docker):
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1   # Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

Frontend (en otra terminal):
```bash
cd frontend
npm ci
npm run dev
```

Para ver las instrucciones de despliegue en servidor, consulta [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) y [`docs/STAGING.md`](docs/STAGING.md).

---

## 8. Pruebas y verificaciones

### Backend
```bash
cd backend
ruff check . tests
mypy app
bandit -r app -ll -q
pip-audit
pytest --ignore=tests/test_docker_integration.py --cov=app --cov-fail-under=75 -q
```

Evaluaciones automatizadas sin costo de red:
```bash
cd backend
python -m app.evaluation.rag --min-recall-at-5 0.95 --min-citation-accuracy 0.85 --min-abstention-accuracy 1.0
python -m app.evaluation.rag --corpus extended --retrieval hybrid --answer-mode generative --min-citation-accuracy 1.0 --min-abstention-accuracy 1.0
python scripts/authorization_matrix.py
```

Nota: algunas pruebas se omiten cuando en la máquina local no hay daemon de Redis (`test_celery_redis.py`), binarios Tesseract/Poppler, PostgreSQL 17 (`TEST_DATABASE_URL` / `TEST_RLS_ENFORCED=1`) o servicios externos configurados; la matriz completa se ejecuta en [`.github/workflows/ci.yml`](.github/workflows/ci.yml).

### Frontend
```bash
cd frontend
npm run lint
npm run typecheck
npm run build
npm audit --omit=dev
```
Para pruebas E2E con Playwright contra el stack levantado: `cd frontend && npm run test:e2e`.

---

## 9. Seguridad, privacidad y estado actual del proyecto

### Controles implementados
- Contraseñas con Argon2id, sesiones en cookies `HttpOnly` + protección CSRF, recuperación de contraseña por token de un solo uso, MFA TOTP RFC 6238 con secreto cifrado AES-GCM y SSO OIDC con PKCE S256 (desactivado tras `FEATURE_SSO_OIDC_ENABLED=false`).
- Autorización por organización, rol, proyecto (`project_access.py`) y API key con alcance granular; respuestas `404` uniformes para evitar enumeración entre inexistencia y falta de permiso.
- Aislamiento multi-tenant en Qdrant (`tenant_id` y `project_id` filtrados antes de responder), cifrado AES-256-GCM en conversaciones, eliminación coordinada de archivo, fila y vectores, y reglas de cumplimiento para Chile actualizadas a **Ley N° 19.628 (vigente)** y **Ley N° 21.719 modificada por Ley N° 21.855 (vigencia el 15 de octubre de 2027)**.

### Estado real y lo que requiere validación externa
- **Operativo y verificado en local y Docker Compose:** núcleo API (**750** pruebas backend en local con cobertura **86,25 %**), PostgreSQL 17.11 RLS (`57/57` y `46/46` con `TEST_RLS_ENFORCED=1`), Tesseract 5.5.0 + Poppler, Celery/Redis real, Qdrant + ClamAV EICAR + Moto S3 + Mailpit (`test_live_services.py` `4/4`), flujo E2E Playwright (`17/17`, incluyendo `@axe-core/playwright` WCAG 2.1 AA), smoke test de aceptación (`35/35`), respaldo/restauración `pg_dump`/`pg_restore`, reglas Prometheus (`promtool`) y análisis estático/dependencias de backend y frontend.
- **Pendiente de infraestructura o credenciales externas:** validación de proveedores reales de pago en vivo (`BILLING_LIVE_ENABLED=false`), llamadas reales a LLM de pago (Vertex AI / OpenAI / Gemini), IdP OIDC externo y transcripción OpenAI Whisper/TTS sobre documentos reales anonimizados, almacenamiento S3 con KMS real, ClamAV en producción, alertas reales vía Alertmanager, despliegue en staging remoto con pruebas de carga `50`/`100` y revisión legal profesional de los documentos de privacidad y contratos antes de comercialización.

El detalle punto por punto figura en [`docs/FINAL_AUDIT_AND_READINESS_REPORT.md`](docs/FINAL_AUDIT_AND_READINESS_REPORT.md).

---

## 10. Documentación relevante

- Auditoría integral y preparación comercial: [`docs/FINAL_AUDIT_AND_READINESS_REPORT.md`](docs/FINAL_AUDIT_AND_READINESS_REPORT.md)
- Índice maestro de documentación: [`docs/INDEX.md`](docs/INDEX.md)
- Plan maestro por fases: [`docs/MASTER_IMPLEMENTATION_PLAN.md`](docs/MASTER_IMPLEMENTATION_PLAN.md)
- Arquitectura técnica y del asistente: [`docs/architecture.md`](docs/architecture.md), [`docs/AI_AGENT_ARCHITECTURE.md`](docs/AI_AGENT_ARCHITECTURE.md), [`docs/MULTIMODAL_ARCHITECTURE.md`](docs/MULTIMODAL_ARCHITECTURE.md)
- Seguridad y matriz de permisos: [`docs/SECURITY.md`](docs/SECURITY.md), [`docs/AUTHORIZATION_MATRIX.md`](docs/AUTHORIZATION_MATRIX.md), [`docs/RLS_DESIGN.md`](docs/RLS_DESIGN.md)
- Privacidad y marco legal Chile (borradores para revisión jurídica): [`docs/PRIVACY.md`](docs/PRIVACY.md), [`docs/PRIVACY_COMPLIANCE_CL_21719.md`](docs/PRIVACY_COMPLIANCE_CL_21719.md), [`docs/TERMS_OF_SERVICE_DRAFT_CL.md`](docs/TERMS_OF_SERVICE_DRAFT_CL.md), [`docs/DPA_TEMPLATE_CL_21719.md`](docs/DPA_TEMPLATE_CL_21719.md)
- Instalación, variables, pruebas, despliegue y operación: [`docs/INSTALLATION.md`](docs/INSTALLATION.md), [`docs/ENVIRONMENT.md`](docs/ENVIRONMENT.md), [`docs/TESTING.md`](docs/TESTING.md), [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md), [`docs/OPERATIONS.md`](docs/OPERATIONS.md)
- Modelo comercial, pilotos y roadmap: [`docs/COMMERCIAL_MODEL.md`](docs/COMMERCIAL_MODEL.md), [`docs/PILOT.md`](docs/PILOT.md), [`docs/DOCMIND_ROADMAP.md`](docs/DOCMIND_ROADMAP.md)
- Limitaciones conocidas: [`docs/KNOWN_LIMITATIONS.md`](docs/KNOWN_LIMITATIONS.md)

---

## 11. Contribuciones y reporte de incidencias

1. Crea una rama independiente desde `main` antes de realizar cambios relevantes.
2. Mantén los cambios acotados y acompaña cualquier modificación funcional con pruebas unitarias o de integración en `backend/tests/` o `frontend/tests/e2e/`.
3. Ejecuta las verificaciones de backend (`ruff`, `mypy`, `bandit`, `pytest`, `rag`) y frontend (`lint`, `typecheck`, `build`) antes de abrir un pull request.
4. No subas credenciales, datos personales reales de clientes ni archivos `.env` al repositorio. Para reportar vulnerabilidades o fallos de seguridad, sigue los lineamientos de [`docs/SECURITY.md`](docs/SECURITY.md).

---

## 12. Limitaciones conocidas

- Las métricas de extracción (`app.evaluation`) y RAG (`app.evaluation.rag`) están medidas sobre corpus sintéticos; falta calibración sobre documentos reales anonimizados autorizados por clientes.
- Los proveedores por defecto en desarrollo (`LLM_PROVIDER=mock`, `AUDIO_PROVIDER=mock`, `EMBEDDING_PROVIDER=hashing`, `BILLING_PROVIDER=sandbox`) no validan comportamiento en producción de modelos o pasarelas reales.
- No hay vista previa visual embebida para archivos `.docx` en el visor (se visualiza el texto extraído/fragmentos y se descarga el original); la paginación de Word sin saltos explícitos es estimada.
- El modo de voz en tiempo real por WebSocket (`WS /api/v1/assistant/voice/realtime`) y el inicio de sesión SSO OIDC están implementados tras feature flags desactivados por defecto (`FEATURE_REALTIME_VOICE_ENABLED=false`, `FEATURE_SSO_OIDC_ENABLED=false`) para su activación controlada tras validar los pilotos e IdPs reales.
- El endpoint `/metrics` requiere restringirse por red/ingress o mediante `METRICS_TOKEN` en despliegues expuestos.
- Los documentos legales de privacidad, términos de servicio, DPA y licencia comercial requieren revisión expresa de un abogado habilitado en Chile antes de uso comercial.
