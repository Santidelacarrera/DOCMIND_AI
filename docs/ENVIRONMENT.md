# Variables de entorno

La referencia completa, con valores por defecto seguros para desarrollo, es [`.env.example`](../.env.example); la fuente de verdad es `backend/app/core.py` (`Settings`). Aquí, lo que cambia el comportamiento o la seguridad.

## Arranque y seguridad

| Variable | Qué hace | Producción |
|---|---|---|
| `ENVIRONMENT` | `development` / `staging` / `production`. Cualquier valor que no sea `development` o `test` activa validaciones que impiden arrancar sin la configuración segura | `production` |
| `JWT_SECRET` | Firma de sesiones | ≥ 32 caracteres aleatorios, distinto por entorno |
| `METRICS_TOKEN` | Bearer opcional para proteger `/metrics` junto al filtro de red | Token aleatorio si `/metrics` es alcanzable |
| `COOKIE_SECURE`, `CORS_ORIGINS` | Cookies solo HTTPS, orígenes permitidos | `true`, solo `https://` |
| `NEXT_PUBLIC_API_URL` (web) | Origen de la API que usa la web y que entra en su política de seguridad de contenido. Se fija al compilar la imagen `web` (argumento de build), así que hay que reconstruirla al cambiarlo, y conviene definir el mismo valor en el servicio web. Tiene que ser un origen sin ruta y https, salvo hacia la misma máquina: `localhost`, `127.0.0.1` o `[::1]`. Si no lo es, el build falla con el motivo | `https://api.ejemplo.cl` |
| `ANTIVIRUS_PROVIDER` | `disabled` / `clamav` | `clamav` (obligatorio en staging/producción; `docker-compose.prod.yml` lo fija) |
| `CLAMAV_HOST`, `CLAMAV_PORT` | Dirección de clamd. Si no responde, las subidas se rechazan (503 `ANTIVIRUS_UNAVAILABLE`) | `clamav` y `3310` con el servicio de `docker-compose.prod.yml` |
| `DATABASE_URL`, `REDIS_URL` | Conexiones | Servicios gestionados, con TLS y contraseña; usuario de base de datos sin superusuario ni `BYPASSRLS` |
| `RLS_ENFORCED` | RLS fase 3 (ADR-004): `DATABASE_URL` es `docmind_app` y `/ready` responde 503 `RLS_ROLE_UNSAFE` si ese rol es superusuario, tiene `BYPASSRLS` o es dueño de tablas | `true` tras el periodo de prueba en staging |
| `DATABASE_SYSTEM_URL` | Conexión `docmind_system` solo para las tareas de mantenimiento entre organizaciones. Obligatoria con `RLS_ENFORCED=true`; vacía, se usa `DATABASE_URL` | Credenciales propias, distintas de las de la app |
| `MIGRATION_DATABASE_URL` | Conexión del dueño de las tablas, solo para Alembic. Vacía, Alembic usa `DATABASE_URL` | Necesaria con RLS activa. Solo en el servicio o paso que migra (`migrate`), nunca en `api`, `worker` ni `scheduler` |

## Registro, términos y soporte

| Variable | Qué hace | Producción |
|---|---|---|
| `REGISTRATION_MODE` | `open` (por defecto): cualquiera se registra y crea su organización. `invitation`: solo se registra quien tiene una invitación vigente para ese mismo correo (`403 REGISTRATION_BY_INVITATION_ONLY`), nadie crea organizaciones desde la app (`403 ORGANIZATION_CREATION_DISABLED`) y el SSO solo deja entrar a cuentas que ya existen. Las organizaciones de clientes se crean con `backend/scripts/invite_customer.py` ([PILOT.md](PILOT.md)) | `invitation` en un piloto cerrado |
| `TERMS_VERSION` | Versión de los términos que debe aceptar quien se registra (hasta 64 caracteres, por ejemplo una fecha). Vacía, el registro no pide nada. La aceptación queda en la auditoría (`terms.accept`) con la versión y la fecha. Cambiarla no vuelve a pedir la aceptación a las cuentas que ya existen | La versión que aprobó el abogado |
| `TERMS_URL`, `PRIVACY_URL` | Páginas donde están publicados los términos y la política de privacidad. Obligatorias con `TERMS_VERSION`. La app no incluye ningún texto legal | Solo `https://` |
| `SUPPORT_EMAIL` | Contacto de soporte que muestran la web (inicio de sesión, registro y pie de cada página) y los correos de invitación y contraseña. Vacío, no aparece | Un buzón que alguien lea |

## Documentos y procesamiento

| Variable | Qué hace |
|---|---|
| `MAX_UPLOAD_BYTES`, `MAX_PDF_PAGES`, `MAX_OCR_PAGES` | Límites de subida y de páginas con OCR |
| `OCR_LANGUAGES` | Idiomas de Tesseract separados por `+`. `spa+eng` en la imagen del backend y en `.env.example`; sin la variable y fuera de la imagen, `eng`. Cada idioma debe estar instalado (`tesseract --list-langs`): si falta uno, el documento escaneado falla con `OCR_LANGUAGE_MISSING`, sin reintentos, y el log del worker dice cuál |
| `LLM_PROVIDER` | `mock` (desarrollo: valores fijos que no salen del documento), `rules` (desarrollo y demos: reglas que leen el documento, sin red, sin clave y sin IA; rechazado en staging/producción), `openai`, `gemini` (capa gratuita: solo datos sintéticos), `vertex` (Gemini en Vertex AI, de pago, para documentos reales) |
| `VERTEX_PROJECT`, `VERTEX_LOCATION`, `VERTEX_MODEL` | Proyecto de Google Cloud, región (`southamerica-east1` deja los datos en São Paulo; `global` usa el endpoint global) y modelo (vacío = `GEMINI_MODEL`). Credenciales: Application Default Credentials de una cuenta de servicio, nunca una clave en `.env` |
| `GEMINI_INPUT_PRICE_PER_1M`, `GEMINI_OUTPUT_PRICE_PER_1M` | Precios vigentes, también para `vertex`: alimentan `estimated_cost` y la métrica `docmind_llm_estimated_cost_total` |
| `CONFIDENCE_REVIEW_THRESHOLD` | Campos con confianza menor van a revisión |
| `ALWAYS_REVIEW_FIELDS` | Campos que siempre revisa una persona |
| `OCR_REVIEW_THRESHOLD` | Media de confianza OCR por página bajo la cual todo el documento va a revisión |
| `OCR_WORD_REVIEW_THRESHOLD` | Un valor sostenido por una palabra OCR con confianza menor va a revisión (0,60; ver `DECISIONS_2026-11-10.md`) |
| `SCHEMA_VIOLATION_POLICY` | `review` o `reject` |

## Preguntas con cita (`/ask`)

| Variable | Qué hace |
|---|---|
| `QDRANT_URL`, `QDRANT_API_KEY`, `QDRANT_COLLECTION` | Índice vectorial. Vacío desactiva `/ask` (503). En staging/producción `QDRANT_URL` debe ser `https://` y llevar clave: el `qdrant` de Compose va por http, así que se usa uno gestionado o detrás de TLS |
| `EMBEDDING_PROVIDER` | `hashing` (desarrollo, léxico, rechazado en staging/producción), `local` (fastembed), `openai` (externo, requiere `EMBEDDING_ALLOW_EXTERNAL` y `EMBEDDING_ALLOWED_HOSTS`) |
| `EMBEDDING_MODEL` | Por defecto el multilingüe MiniLM. Cambiarlo sobre un índice existente se rechaza (`EMBEDDING_MODEL_MISMATCH`) |
| `ASK_MIN_EVIDENCE_COVERAGE` | Cobertura léxica mínima de la pregunta para responder (0,5, ADR-002) |
| `ASK_MIN_SEMANTIC_SIMILARITY` | Vacío = umbral calibrado para el modelo, o ninguno. Fijarlo solo tras medir con `python -m app.evaluation.rag` (ADR-003) |
| `RETRIEVAL_MODE` | `dense` (por defecto, búsqueda vectorial) o `hybrid` (vectorial + BM25 fusionados con RRF, ADR-005). Medir antes de cambiarlo |
| `RETRIEVAL_CANDIDATES` | Candidatos por ranking antes de fusionar en modo `hybrid` (20) |
| `RETRIEVAL_RRF_K` | Constante k de la fusión RRF (60) |
| `RETRIEVAL_LEXICAL_CACHE_SECONDS` | Antigüedad máxima del corpus léxico en memoria por organización (60 s) |
| `RETRIEVAL_LEXICAL_MAX_CHUNKS` | Por encima de estos fragmentos una organización no carga corpus léxico y usa solo búsqueda vectorial (50 000) |
| `RERANK_MODEL` | Vacío = sin reranking (por defecto). Modelo cross-encoder de fastembed, p. ej. `BAAI/bge-reranker-v2-m3-int8` (multilingüe, ONNX, 0,57 GB). Añade de 1 a 2 s por pregunta en CPU; medido en `docs/evaluation/rerank-2026-11-12.md` |
| `RERANK_CANDIDATES` | Candidatos que reordena el reranker (20) |
| `RERANK_TIMEOUT_SECONDS` | Tiempo máximo del reranker; si se supera, se conserva el orden de la primera etapa (5) |
| `ASK_MODE` | `extractive` (por defecto: cita frases literales, sin modelo) o `generative` (el `LLM_PROVIDER` redacta y cada frase se verifica contra su fuente; una llamada al modelo por pregunta) |
| `ASK_GENERATION_THRESHOLD` | Umbral de verificación de cada frase generada (0,95). Con el verificador léxico, solo 1,0 pasa |
| `ASK_CONTEXT_CHARS` | Máximo de caracteres de fragmentos enviados al modelo (6000) |
| `ASK_GENERATION_MAX_TOKENS` | Máximo de tokens de la respuesta generada (600) |
| `CONVERSATION_ENCRYPTION_KEY` | Secreto del que se deriva la clave AES-256-GCM de cada organización (HKDF). Sin él, las conversaciones están desactivadas (503). |
| `CONVERSATION_PREVIOUS_ENCRYPTION_KEY` | Clave anterior durante una rotación planificada: `open_turn` intenta abrir primero con la clave actual y luego con esta; `reencrypt_turn` permite recifrar en sitio |
| `CONVERSATION_RETENTION_DAYS` | Una conversación sin actividad durante estos días se borra (90) |
| `CONVERSATION_MEMORY_TURNS` | Turnos previos que se pasan al modelo como contexto no citable en modo generativo (3) |
| `PII_MASKING_KEY`, `PII_DETECTORS` | Enmascarado de PII antes de indexar (incluye RUT chileno con dígito verificador) |
| `PLANS_CONFIG_JSON` | JSON opcional para sobrescribir límites, precios y `features` del catálogo de planes (`FREE`, `STARTER`, `PROFESSIONAL`, `BUSINESS`, `ENTERPRISE`). Una función que no existe se ignora y se avisa en el log |
| `PLAN_FEATURES_ENFORCED` | `false` (por defecto): todas las organizaciones usan todas las funciones. `true`: cada una, solo las de su plan. Va igual en la API y en el worker ([VENTA_MANUAL.md](VENTA_MANUAL.md)) |
| `BILLING_PROVIDER`, `BILLING_LIVE_ENABLED`, `BILLING_WEBHOOK_SECRET` | Pasarela comercial (`sandbox`, `stripe`, `mercadopago`, `transbank`), interruptor de cobros reales (`false` por defecto) y secreto HMAC del formato propio de eventos. Mercado Pago usa `MERCADOPAGO_WEBHOOK_SECRET`, que debe ser distinto ([BILLING_INTEGRATION.md](BILLING_INTEGRATION.md)) |
| `REQUIRE_EXPLICIT_DELETE_SCOPE`, `PROJECT_CREATOR_AUTO_GRANT` | Exigir `documents:delete` en claves API para borrar documentos (`false` por defecto) y auto-conceder escritura al miembro creador de un proyecto (`true` por defecto; [GRANULAR_PERMISSIONS.md](GRANULAR_PERMISSIONS.md)) |
| `PASSWORD_RESET_EXPIRY_MINUTES` | Minutos de validez de los tokens de recuperación de contraseña (30 por defecto) |
| `FEATURE_SSO_OIDC_ENABLED`, `OIDC_ISSUER_URL`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_REDIRECT_URI`, `OIDC_ALLOWED_DOMAINS` | SSO empresarial OIDC con PKCE S256 (desactivado `false` por defecto); el secreto queda solo en servidor ([SECURITY.md](SECURITY.md)) |
| `FEATURE_AGENT_ENABLED`, `AGENT_MAX_STEPS`, `AGENT_TIMEOUT_SECONDS` | Controla **DocMind Assistant**, límite de pasos por turno y timeout interno ([AI_AGENT_ARCHITECTURE.md](AI_AGENT_ARCHITECTURE.md)) |
| `AGENT_MAX_ACTIVE_PLANS` | Planes del agente que una persona puede tener en curso a la vez (en cola, ejecutándose o esperando confirmación); el siguiente responde 429 `PLAN_ACTIVE_LIMIT` (3) |
| `PLAN_RETENTION_DAYS` | Un plan del agente (orden, pasos y resultados) se borra tras estos días desde su creación (30) |
| `AUTOMATION_RUN_RETENTION_DAYS` | El historial de automatizaciones (`automation_runs`) se borra tras estos días (90; mínimo 7); se conservan las corridas de un documento con un procesamiento sin terminar |
| `FEATURE_VOICE_ENABLED`, `FEATURE_REALTIME_VOICE_ENABLED`, `VOICE_REALTIME_MAX_CONCURRENT_SESSIONS`, `AUDIO_PROVIDER`, `AUDIO_MAX_*` | Voz por turnos (`mock` / `openai`), límites de archivo, pasarela WebSocket `WS /api/v1/assistant/voice/realtime` (`false` por defecto) y tope de sesiones concurrentes (`3`) ([MULTIMODAL_ARCHITECTURE.md](MULTIMODAL_ARCHITECTURE.md)) |
| `AI_MONTHLY_BUDGET_USD`, `AI_PRICING_JSON` | Tope mensual de gasto IA por organización (`0.0` = sin tope) y tabla JSON de tarifas por proveedor/modelo |

## Retención, almacenamiento y sincronización

`RETENTION_*` ([DATA_RETENTION.md](DATA_RETENTION.md)), `STORAGE_PROVIDER` y `S3_*` ([DEPLOYMENT.md](DEPLOYMENT.md)). Las variables `CONTEXTRAG_*` ya no existen y se ignoran (sincronización retirada, [CONTEXTRAG_SYNC_RETIREMENT_PLAN.md](CONTEXTRAG_SYNC_RETIREMENT_PLAN.md)).

Copias de la base incluida (`docker-compose.prod.yml --profile backup`): `BACKUP_INTERVAL_SECONDS` (86400) y `BACKUP_RETENTION_DAYS` (14).

## Nunca en el repositorio

Claves de LLM, `JWT_SECRET`, contraseñas de base de datos, Redis y SMTP, credenciales de S3. Vienen del gestor de secretos del entorno. `.env` está en `.gitignore`.

**Al rotar la contraseña de Redis**, reiniciar la API, el worker y el scheduler después de cambiar `REDIS_URL`. El límite de peticiones guarda un cliente de Redis por URL durante toda la vida del proceso (#200), y Celery mantiene sus propias conexiones al broker. En Railway, cambiar una variable ya vuelve a desplegar cada servicio que la usa. En otro entorno, el reinicio hay que hacerlo a mano. Hasta entonces, un proceso que conserve la contraseña vieja falla cada vez que necesita una conexión nueva a Redis: los login responden 503 `RATE_LIMIT_UNAVAILABLE` y el worker no puede volver a conectarse a la cola.
