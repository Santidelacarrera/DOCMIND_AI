# Lista de salida a producción

Estado al 2026-12-30. Marcas:

* **[hecho]**: está en el repositorio y lo comprueba el CI, o se probó como se indica.
* **[pendiente]**: falta hacerlo, o el repositorio no permite saber si ya se hizo.
* **[sin verificar]**: está hecho en el código, pero nadie lo ha visto funcionar en un entorno real. No lo des por bueno.

Esta lista es lo que se resuelve en el repositorio, en orden. Lo que depende de quien opera cada instalación (cuentas, secretos, pagos y decisiones) se lleva fuera de él; los pasos están en [DEPLOYMENT.md](DEPLOYMENT.md), [STAGING.md](STAGING.md) y [OWNER_SETUP.md](OWNER_SETUP.md).

## Equipo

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
