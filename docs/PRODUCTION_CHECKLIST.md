# Lista de salida a producción

Estado al 2026-12-30. Marcas:

* **[hecho]**: está en el repositorio y lo comprueba el CI, o se probó como se indica.
* **[pendiente]**: falta hacerlo, o el repositorio no permite saber si ya se hizo.
* **[sin verificar]**: está hecho en el código, pero nadie lo ha visto funcionar en un entorno real. No lo des por bueno.

La parte A es del equipo (se resuelve en el repositorio). La parte B es del propietario: necesita una cuenta, un secreto, un pago o una decisión. Cada parte va en orden.

## A. Equipo

1. **[hecho]** Suite completa en SQLite, PostgreSQL 17 y PostgreSQL 17 con RLS activa (jobs `backend`, `backend-postgres`, `backend-postgres-rls`), y pruebas de navegador sobre el stack de desarrollo (job `e2e`).
2. **[hecho]** Validaciones de arranque: staging y producción no arrancan sin los secretos, HTTPS, S3, SMTP y antivirus (`backend/app/core.py`).
3. **[sin verificar]** OCR en español en la imagen del backend (`OCR_LANGUAGES=spa+eng`). El job `docker` comprueba que el idioma está en la imagen y pasa allí la puerta de calidad de extracción. Falta verlo con escaneados reales.
4. **[sin verificar]** Servicio `migrate` en `docker-compose.prod.yml`: aplica las migraciones antes de arrancar los demás. El CI valida solo que el archivo es correcto.
5. **[sin verificar]** Servicio `clamav` en `docker-compose.prod.yml`. El proveedor de ClamAV se probó con un contenedor 1.4 (`docs/EXTERNAL_DEPENDENCIES.md`), no con este servicio ni con sus actualizaciones de firmas.
6. **[pendiente]** Levantar el stack de producción completo (`docker-compose.yml` con `docker-compose.prod.yml`) en un servidor con Docker y pasarle la prueba de humo.
7. **[hecho]** Copia y restauración de PostgreSQL y de archivos, probadas en local con datos sintéticos (`docs/DEPLOYMENT.md`), servicio de copias diarias para la base incluida (`--profile backup`) y reconstrucción del índice vectorial sin LLM (`backend/scripts/reindex_vectors.py`, unos 31 min por 10 000 documentos y proceso).
8. **[hecho]** Métricas Prometheus, trazas OpenTelemetry y 13 reglas de alerta probadas con `promtool` (`deploy/prometheus/alerts.yml`).
9. **[hecho]** Proveedor Vertex AI (`LLM_PROVIDER=vertex`) probado sin red. **[sin verificar]** contra Vertex real: no hay cuenta.
10. **[hecho]** Revisión humana obligatoria de `governing_law` y `counterparty` (`ALWAYS_REVIEW_FIELDS`).

## B. Propietario, en este orden

### 1. Cuentas y servicios

1. **[pendiente]** PostgreSQL y Redis gestionados, con TLS y contraseña. Confirmar a qué base conecta producción: el `.env` local apuntaba a una base que no resolvió por DNS cuando se probó.
2. **[pendiente]** Almacenamiento S3 privado, con versionado y cifrado. La clave KMS real está **[sin verificar]**.
3. **[pendiente]** ClamAV accesible desde `api` por red privada, con 3 a 4 GB de memoria, volumen para las firmas y salida a internet para actualizarlas.
4. **[pendiente]** SMTP con TLS para invitaciones y recuperación de contraseña.
5. **[pendiente]** Qdrant gestionado o detrás de TLS, con clave. El `qdrant` de Compose va por http y producción lo rechaza. Se puede dejar `QDRANT_URL` vacía: entonces no hay índice ni `/ask`.
6. **[pendiente]** Dominio, HTTPS y un filtro de red para `/metrics` (o `METRICS_TOKEN`).
7. **[pendiente]** Proyecto de Vertex AI con facturación, cuenta de servicio y región (`docs/OWNER_SETUP.md`, sección 1), con tope de gasto. **La capa gratuita de Gemini es solo para documentos sintéticos o no confidenciales:** Google puede usar ese contenido para mejorar sus productos.

### 2. Secretos y variables

Desde el gestor de secretos, nunca en el repositorio, y distintos en cada entorno:

| Variable | Qué poner |
|---|---|
| `ENVIRONMENT` | `staging` o `production`: activa las validaciones de arranque |
| `JWT_SECRET` | valor aleatorio largo (`python -c "import secrets;print(secrets.token_urlsafe(64))"`) |
| `DATABASE_URL`, `REDIS_URL` | los servicios gestionados |
| `STORAGE_PROVIDER=s3` y `S3_*` / `AWS_*` | los mismos valores en API y worker |
| `COOKIE_SECURE=true`, `CORS_ORIGINS`, `FRONTEND_BASE_URL` | solo el dominio real, con HTTPS |
| `ANTIVIRUS_PROVIDER=clamav`, `CLAMAV_HOST`, `CLAMAV_PORT` | la dirección de clamd |
| `SMTP_HOST` y `SMTP_*` | el servidor de correo |
| `LLM_PROVIDER=vertex`, `VERTEX_*`, `GEMINI_INPUT_PRICE_PER_1M`, `GEMINI_OUTPUT_PRICE_PER_1M` | proyecto, región y precios vigentes |
| `QDRANT_URL`, `QDRANT_API_KEY` | `https://` y clave, o vacías |
| `CONVERSATION_ENCRYPTION_KEY` | clave larga con copia aparte (`docs/OWNER_SETUP.md`, sección 2) |
| `OCR_LANGUAGES` | `spa+eng`, o sin definir (la imagen ya lo trae). Si quedó en `eng`, cambiarla |

Cómo validar sin mostrar valores: `docs/STAGING.md`, sección «Avoiding split configuration».

### 3. Staging en Railway

1. **[pendiente]** Hacer las cinco comprobaciones de `docs/DEPLOYMENT.md`, sección «Railway»: constructor de la imagen, idioma del OCR, quién corre las migraciones, antivirus y Qdrant. El repositorio no tiene configuración de Railway, así que nada de eso se puede dar por hecho.
2. **[pendiente]** Tomar una copia de la base antes de migrar.
3. **[pendiente]** Aplicar las migraciones (`alembic upgrade head`) como paso propio, antes de actualizar `api`, `worker` y `scheduler`.
4. **[pendiente]** Provisionar el modelo de embeddings (`docs/DEPLOYMENT.md`, «Orden de despliegue», paso 2).
5. **[pendiente]** Pasar la prueba de humo contra staging. Contra el stack local ya pasó.

   ```bash
   python backend/scripts/staging_smoke.py --base-url https://staging.example.com --lifecycle
   ```

   Usa dos organizaciones de prueba y documentos sintéticos. Comprueba subida, extracción, exportación, preguntas con cita y que una organización no ve lo de la otra. Debe terminar con `smoke test passed`.
6. **[pendiente]** Subir un escaneado en español y revisar que las tildes y la «ñ» salen bien.
7. **[pendiente]** Activar RLS siguiendo `docs/rls/ACTIVATION_RAILWAY.md`, y dejar pasar un día de uso sin errores. Desde entonces `MIGRATION_DATABASE_URL` va solo en el paso que migra.

### 4. Calidad con documentos reales

1. **[pendiente]** Medir con 30 a 50 documentos reales anonimizados (`docs/evaluation/REAL_DOCUMENT_EVALUATION.md`). Los resultados publicados son sobre un corpus sintético: no son una cifra de clientes ni se deben presentar así.

### 5. Antes del primer cliente

1. **[pendiente]** Copias de la base gestionada (PITR, 14 días o más), versionado del bucket y una restauración de prueba en un entorno aparte.
2. **[pendiente]** Conectar las alertas a Prometheus y Alertmanager, y decidir a quién avisan.
3. **[pendiente]** Revisión de un abogado: licencia (`LICENSE`) y su titular, términos, privacidad y acuerdo de tratamiento de datos. Documentar proveedor, región y retención (`docs/DATA_RETENTION.md`).
4. **[pendiente]** Repetir en producción los pasos de la sección 3.
