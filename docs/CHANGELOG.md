# Changelog — DOCMIND AI

## [Sin publicar]

### Cambios visibles en la API de extracción
- `fields[].trust` tiene un valor nuevo, `automatic_evidenced_ocr` (#154): el valor se encontró en texto leído por OCR, sin incidencias abiertas. Antes salía como `automatic_evidenced`. Un cliente que solo acepte `automatic_evidenced` sin revisión ahora deja fuera también estos valores; uno con una lista cerrada de valores de `trust` tiene que agregarlo. Los webhooks no llevan `trust` (solo `document_id`); la exportación CSV sí, con el valor tal cual.
- `fields[].evidence.source` (`embedded_text`, `ocr` o `docx`) indica de dónde salió el texto citado (#143). Los PDF mixtos procesados antes de #143 muestran `ocr` en todas sus páginas, y por eso `automatic_evidenced_ocr`, hasta que se reprocesan (ver `docs/API.md`).
- `method.confidence_calibrated` indica si la confianza de los campos pasó por un mapa de calibración (#145, #147); sin `CONFIDENCE_CALIBRATION_FILE` siempre es `false`.
- `POST /api/v1/schemas` y `POST /api/v1/schemas/{id}/versions` responden 422 `SCHEMA_INVALID` a un JSON Schema mal formado (un `type` que no existe, un `pattern` que no compila, un número escrito como texto) o con un `$ref` que no apunte a una parte del mismo esquema (`#/$defs/...`). Antes se guardaba y cada extracción que lo usaba fallaba. Un esquema mal formado guardado antes de este cambio ya no hace fallar el job: queda como incidencia `SCHEMA_DEFINITION_INVALID` y el documento va a revisión según la política de esquemas. La validación ya no descarga nunca un `$ref` a una URL: antes jsonschema lo pedía por la red desde el worker.
- Tampoco se guarda (422 `SCHEMA_INVALID`) un esquema con un `$ref` en bucle que no avanza en el valor (por ejemplo `$defs.a` apuntando a sí mismo, o `allOf: [{"$ref": "#"}]`), uno que use `$id`, `$anchor` o `$dynamicAnchor`, o uno anidado a más de 64 niveles. El primero hacía fallar cada extracción con RecursionError, el segundo cambia a qué apunta `#`, y el tercero respondía 500 al guardarlo. Un esquema recursivo que sí avanza, como un árbol por `properties`, sigue permitido. Si ya hay uno así guardado, queda como incidencia `SCHEMA_DEFINITION_INVALID`.
- Un valor de una sola palabra encontrado solo ignorando tildes, y que el documento repite, va a revisión con `weak_evidence` (#149).
- En un PDF mixto, la incidencia `low_ocr_confidence` trae `fields` con los campos leídos de páginas escaneadas, y solo esos van a revisión (#156). Un campo que también aparece en una página escaneada sigue en el alcance. Si ninguno se leyó de esas páginas, la incidencia queda con `fields: []` como registro y no manda el documento a revisión. Un cliente que lea `validation_issues` debe mirar `fields` antes de marcar todo el documento.

### Asistente (`/ask`)
- Un código de referencia cuenta como el mismo código en cualquier escritura: QK-2290, QK2290, QK 2290 y QK.2290 (#157). QK-22901 sigue siendo otro código, y si los documentos solo tienen otro código con el mismo número (ZX-2290) el asistente se abstiene. Un RUT con dígito K (12345678-K) cuenta como código; uno solo de dígitos no. «QK 2290-A» también cuenta como QK-2290-A; tras una etiqueta de identidad (RUT, DNI, NIF…) el número sigue siendo su propio código. Todavía no cuentan como el mismo código: minúsculas («qk 2290») ni artículos con espacio («art. 12»).
- Si el modelo de embeddings no se puede cargar, `/ask`, las conversaciones y el asistente responden `503 EMBEDDER_UNAVAILABLE` con `Retry-After: 30`, en vez de 500; el motivo, que puede nombrar una carpeta del servidor, queda solo en el log (#183, #188). Si el índice se armó con otro modelo, el asistente responde `503 EMBEDDING_MODEL_MISMATCH` como ya hacía `/ask`, sin `Retry-After` porque hay que reindexar (#192). La voz en vivo manda esos mismos códigos como evento de error y la sesión sigue abierta (#190, #192).

### Interfaz web
- La política de seguridad de contenido (CSP) ya no permite scripts en línea: cada página lleva un nonce nuevo por petición (`proxy.ts`) y `strict-dynamic` (mejora 38). Por eso todas las páginas se generan en cada petición y no se prerenderizan; los estilos siguen con `'unsafe-inline'` porque React escribe atributos `style`.
- Las páginas salen con `Cache-Control: private, no-store`, porque cada una lleva su propio nonce y una caché compartida (un CDN o proxy delante del frontend) no debe guardarla ni servirla a otra persona. El test e2e de CSP lo comprueba en `/login`.
- Una fecha sin hora («2026-12-22», como las fechas de factura o de contrato) se muestra como ese mismo día; antes salía el día anterior en Chile (#150), y en formato fecha y hora ya no muestra un «00:00» inventado (#160).
- Un RUT escrito con espacios o con ceros adelante se valida y se formatea igual que el normal (#160).
- Todos los tests e2e fallan si una página que abren rompe la política de seguridad de contenido (un script, una petición, un marco, una imagen o un audio `blob:` bloqueados), no solo el de `/login` (`tests/e2e/test.ts`). Un test comprueba que ese control de verdad detecta una carga bloqueada.
- El cliente de la API solo envía peticiones a rutas del host de la API: una ruta que apunte a otro servidor se rechaza antes de mandar la cookie de sesión o el token CSRF (#160). El enlace de SSO, el chat en vivo, la descarga y las tres exportaciones pasan por la misma regla (#165).
- El build del frontend exige la versión de Node que declara `package.json` (`engine-strict`, #165).
- Si `NEXT_PUBLIC_API_URL` está mal configurada, la página del documento y la de inicio de sesión ya no fallan al dibujarse: el motivo queda en la consola del navegador (#174), y desde #179 los botones con ese enlace inválido (SSO, descarga y exportaciones JSON, CSV y XLSX) ya no se dibujan.
- `NEXT_PUBLIC_API_URL` tiene que ser un origen http o https sin ruta, usuario, parámetros ni espacios (por ejemplo `https://api.docmind.cl`). Si no lo es, el build del frontend falla con el motivo, porque ese valor entra en la política de seguridad de contenido y un `;` o una comilla podrían agregarle directivas.

### Operación
- El informe de la evaluación RAG con un embedder semántico explica cada fallo con la similitud y el puesto de la mejor frase y de la esperada, y muestra qué tan cerca quedan las preguntas que deben abstenerse (#187). Desde #191 solo cuenta las frases que el paso de respuesta puede citar (sin contenido activo), así que un puesto del informe puede cambiar respecto de #187.
- Con un modelo local, el informe de la evaluación RAG da la huella de `models.lock.json` para ese modelo, un hash de todos los archivos que fija (pesos, tokenizer y configuración). Un test falla si `docs/RAG_EVALUATION_REPORT.md` cita otra huella que la del lock, para que las cifras medidas se vuelvan a medir al cambiar cualquiera de esos archivos.
- El tope de costo de un job se calcula sobre ese job: al terminar bien se limpia el gasto guardado, y un reproceso empieza desde cero como job nuevo (#151).
- `backend/models.lock.json` fija el modelo de embeddings por el hash de todos sus archivos (pesos, tokenizer y configuración). `scripts/fetch_models.py` lo comprueba en cada corrida, también con caché, y sale con código 4 si la descarga falla (red, no calidad) o 5 si los archivos no coinciden; con `--require-lock` también falla un modelo que no está en el lock (#158). Si se cambia `EMBEDDING_MODEL` o `RERANK_MODEL`, hay que agregarlo al lock.
- Un mapa de calibración guarda cuántos valores tiene cada tramo y se rechaza si no suman `n` (#159). `counts` y `n` son lo que dice el archivo: el control real es revisar el mapa contra la salida del ajuste antes de subirlo a Railway. Un mapa ajustado para otro proveedor o modelo deja un aviso en el log una vez por proceso (la API y cada worker) y no se aplica; un mapa viejo de #145 (sin `model`) solo coincide con el proveedor `mock`, así que con `openai` u otro proveedor ese aviso sale en cada reinicio hasta reajustarlo.
- Fuera del proveedor `mock`, un mapa sin `counts` o con un tramo de menos de 10 valores ya no se aplica (#167): los mapas ajustados con #145 o #147, antes de que existieran los `counts`, hay que reajustarlos con la evaluación actual.
- Con varias versiones de un modelo en la caché, `fetch_models.py` comprueba la que marca `refs/main` y falla si esa referencia no es un hash válido o apunta a una versión que no está, en vez de comprobar otra (#164, #166).
- La API y el worker comprueban el modelo de embeddings contra `models.lock.json` la primera vez que lo cargan en cada proceso, según `MODEL_LOCK_POLICY` (#168): `warn` (por defecto) deja un error en el log si no coincide, `enforce` no carga el embedder y `off` no comprueba. Sin `EMBEDDING_CACHE_DIR` se comprueba la carpeta que usa fastembed (`FASTEMBED_CACHE_PATH` o `fastembed_cache` en la carpeta temporal). Pasar a `enforce` en Railway es una decisión aparte, después de que `fetch_models.py --verify-only` pase allí.
- Un webhook de facturación firmado pero mal formado (`data` o `metadata` que no son objetos, o un monto que no es un entero válido) responde 400 `INVALID_WEBHOOK_PAYLOAD` en vez de 500 (#175). Desde #178 el monto tiene que ser un entero JSON entre 0 y 2.147.483.647 centavos: se rechazan los decimales, `true`/`false`, los negativos (un reembolso llega como `payment.refunded` con monto positivo) y los montos más grandes; un monto ausente cuenta como 0.
- El límite de peticiones usa un solo cliente de Redis por proceso, en vez de abrir una conexión nueva en cada petición, y corta en un segundo una lectura que Redis no contesta (antes podía quedarse esperando). Si Redis no responde sigue saliendo 503 `RATE_LIMIT_UNAVAILABLE`.
- Un `userinfo` del proveedor OIDC que no es un objeto responde 401 `OIDC_EXCHANGE_FAILED` en vez de 500 (#171).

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
