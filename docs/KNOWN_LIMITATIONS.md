# Limitaciones conocidas (2026-12-16 — DOCMIND AI 1.0)

Lo que DocMind AI **no** garantiza ni da por validado en producción hoy.

## Calidad e IA

* **Evaluación medida sobre corpus sintéticos.** La evaluación de extracción (`python -m app.evaluation`) y la evaluación RAG (`python -m app.evaluation.rag`) corren sobre documentos de prueba sintéticos. No hay calibración publicada con documentos reales anonimizados de clientes ([EVALUATION.md](EVALUATION.md)).
* **Proveedores por defecto en desarrollo (`mock`, `hashing`, `sandbox`).** Las pruebas locales utilizan `LLM_PROVIDER=mock`, `AUDIO_PROVIDER=mock`, `EMBEDDING_PROVIDER=hashing` y `BILLING_PROVIDER=sandbox`; los adaptadores reales de OpenAI, Vertex AI, Gemini y pasarelas de pago requieren credenciales y validación en staging antes de uso comercial.
* **Voz bidireccional en tiempo real desactivada.** `FEATURE_REALTIME_VOICE_ENABLED=false` por defecto; el módulo multimodal 1.0 opera por turnos (STT con revisión previa + TTS interrumpible) ([MULTIMODAL_ARCHITECTURE.md](MULTIMODAL_ARCHITECTURE.md)).
* **Fechas numéricas ambiguas** (`03/04/2025`) o campos posicionales (`counterparty`, `governing_law`) se envían a revisión humana; no se asumen como confirmados.
* **Límites de los esquemas de extracción (diciembre de 2026).** Un esquema se rechaza al guardarlo (422 `SCHEMA_INVALID`) si al seguir sus `$ref` se despliega en más de 20.000 subesquemas, si un `pattern` mide más de 1000 caracteres o tiene una repetición sin tope dentro de otra (`(a+)+`), o si usa `$id`, `$anchor` o un `$ref` en bucle. Un valor extraído con más de 8 niveles de anidación (`FIELDS_TOO_DEEP`) o que pediría más de 200.000 aplicaciones del esquema (`FIELDS_TOO_LARGE`) no se valida y va a revisión. Los dos topes se fijaron sin documentos reales y son una cota alta: falta medirlos con los esquemas de los clientes. Detalle en [`API.md`](API.md).
* **Patrones lentos que todavía pasan.** El chequeo de `pattern` no detecta alternativas que se solapan bajo una repetición, como `(a|a)*` o `(a|aa)+`: con el `re` de Python pueden tardar segundos con entre 25 y 35 letras. Desde la mejora 108, la validación de un valor se corta a los 2 segundos y el documento va a revisión con `FIELDS_VALIDATION_TIMEOUT`. Conviene escribir los grupos repetidos de modo que sus ramas no puedan leer el mismo texto (en esos dos ejemplos sí pueden).

## Seguridad y datos

* **RLS implementado hasta migración `0016`, pendiente de verificación en servidor staging real.** La suite completa con `TEST_RLS_ENFORCED=1` está configurada en CI (`backend-postgres-rls`) y pasó en PostgreSQL 17.11 local en Docker, pero requiere revalidación continua sobre la instancia gestionada de staging (`RLS_DESIGN.md`).
* **Enmascarado de PII basado en reglas por defecto.** Cubre correo, tarjeta, IBAN, DNI/NIE, SSN, RUT chileno módulo 11, teléfono, IP y contexto básico; el detector estadístico (`spacy`) es opcional.
* **ClamAV en desarrollo vs producción.** En desarrollo `ANTIVIRUS_PROVIDER=disabled` (verificado localmente contra contenedor `clamav/clamav:stable` mediante `test_live_services.py`); en staging y producción es obligatorio `ANTIVIRUS_PROVIDER=clamav` con daemon operativo (fail-closed si no responde).
* **`/metrics` abierto si no se configura `METRICS_TOKEN` ni restricción de red.** Debe protegerse en ingress/reverse proxy y mediante `METRICS_TOKEN`.
* **Parser DTE XML SII sin validación de firma electrónica en línea.** `app/ingestion/dte_xml.py` extrae y valida campos tributarios, folio y RUT módulo 11 de forma local sin conectividad ni validación criptográfica de timbre CAF/XMLDSig ante el SII.

## Operación y producto

* **Cobros reales sin traducción de eventos.** Con `BILLING_LIVE_ENABLED=true`, el webhook de facturación solo entiende el formato propio de DOCMIND: un evento real de Stripe, Mercado Pago o Transbank se rechaza (falla cerrado, no da de alta un plan por error). Falta traducir el formato de cada pasarela antes de activar cobros ([`BILLING_INTEGRATION.md`](BILLING_INTEGRATION.md), «Formato de los eventos»).
* **Pendiente de despliegue en staging y producción reales.** Almacenamiento S3 con SSE-KMS real, SMTP real, Alertmanager conectado a destinatarios y backups automáticos en producción están documentados y probados en sintaxis/local, pero no validados en la infraestructura destino.
* **Qdrant sin respaldo binario automático:** los vectores se reconstruyen reprocesando o con [`scripts/reindex_vectors.py`](../backend/scripts/reindex_vectors.py).
* **Visor sin renderizado nativo de `.docx`:** Word y hojas/presentaciones muestran texto extraído y ofrecen descarga del original; la paginación de Word sin saltos explícitos es estimada.
* **Documentación legal y licencia comercial:** [`PRIVACY.md`](PRIVACY.md), [`TERMS_OF_SERVICE_DRAFT_CL.md`](TERMS_OF_SERVICE_DRAFT_CL.md), [`DPA_TEMPLATE_CL_21719.md`](DPA_TEMPLATE_CL_21719.md) y `LICENSE` requieren revisión formal de un abogado habilitado en Chile antes de comercialización.
