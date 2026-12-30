# DOCMIND AI 1.0 — Modelo Comercial SaaS y Unidad Económica

> **Nota de madurez comercial:** Los precios y márgenes presentados son **hipótesis comerciales de referencia**. Los cobros en vivo permanecen desactivados (`BILLING_LIVE_ENABLED=false`, modo `sandbox` por defecto) hasta obtener autorización expresa del propietario y validación tributaria/contractual.

---

## 1. Posicionamiento Comercial Inicial (Chile B2B)

Prioridad inicial en empresas chilenas con alto volumen documental y exigencia de trazabilidad:
1. **Estudios contables y áreas de finanzas:** facturas electrónicas DTE, boletas, conciliación de IVA, validación de RUT chileno módulo 11 y exportación estructurada JSON/CSV/XLSX.
2. **Empresas con facturación elevada:** control de vencimientos, detección de montos y alertas por estado.
3. **Estudios jurídicos y áreas de cumplimiento:** comparación de contratos/escrituras, detección de contradicciones, acceso granular por expediente y **DocMind Assistant** con citas verificables por página.

---

## 2. Planes Comerciales de Referencia (Hipótesis Configurables)

Configurados en [`backend/app/plans.py`](../backend/app/plans.py) y personalizables por variable `PLANS_CONFIG_JSON` (en `features`, un código que no existe se ignora):

| Plan | Mensual USD (Ref. CLP \$950) | Usuarios | Docs activos | Almacenamiento | Págs/mes | Consultas/mes | Tokens IA/mes |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Free / Trial** | \$0 | 5 | 50 | 100 MB | 20 | 200 | 100.000 |
| **Starter** | \$49 USD (~\$46.550 CLP) | 10 | 500 | 1 GB | 500 | 1.000 | 1.000.000 |
| **Professional** | \$149 USD (~\$141.550 CLP) | 30 | 5.000 | 10 GB | 5.000 | 10.000 | 10.000.000 |
| **Business** | \$399 USD (~\$379.050 CLP) | 100 | 25.000 | 50 GB | 25.000 | 50.000 | 50.000.000 |
| **Enterprise** | Contrato a medida | Custom | Custom | Custom | Custom | Custom | Custom |

---

### Qué incluye cada plan

La lista vive en `FEATURES`, `EVERY_PLAN` y `DEFAULT_PLANS` de `backend/app/plans.py`, y la pantalla de Facturación la muestra tal cual. Solo se anuncia lo que la aplicación entrega.

| Función (`código`) | Free | Starter | Professional | Business | Enterprise |
|---|:-:|:-:|:-:|:-:|:-:|
| PDF, Word, texto, CSV, Excel, PowerPoint, escaneados e imágenes; preguntas con cita; exportación; clasificación automática | Sí | Sí | Sí | Sí | Sí |
| API keys (`api_keys`) | – | Sí | Sí | Sí | Sí |
| Entidades de cada documento (`entity_extraction`) | – | Sí | Sí | Sí | Sí |
| Comparación de documentos (`document_comparison`) | – | – | Sí | Sí | Sí |
| Resúmenes (`summarization`) | – | – | Sí | Sí | Sí |
| Webhooks (`webhooks`) | – | – | Sí | Sí | Sí |
| Campos de extracción a medida (`custom_schemas`); las plantillas van en todos | – | – | Sí | Sí | Sí |
| Respuestas redactadas con IA (`generative_ask`), si la instalación usa `ASK_MODE=generative` | – | – | Sí | Sí | Sí |

Professional, Business y Enterprise traen las mismas funciones y se diferencian en los límites.

**Encendido.** Con `PLAN_FEATURES_ENFORCED=false` (por defecto) todas las organizaciones usan todo y la pantalla dice que los planes se diferencian en los límites. Enciéndelo antes de vender por funciones ([VENTA_MANUAL.md](VENTA_MANUAL.md)).

**Depende de la instalación, no del plan.** Reranking (`RERANK_MODEL`), SSO (`FEATURE_SSO_OIDC_ENABLED`), cifrado con KMS (`S3_KMS_KEY_ID`) y aislamiento por filas en PostgreSQL (`RLS_ENFORCED`) se configuran para todas las organizaciones a la vez. No se venden como función de un plan. Tampoco existen hoy la prioridad de procesamiento, la exportación de la auditoría ni una instalación dedicada automática: esta última solo como un despliegue aparte, acordado por contrato.

---

## 3. Modelo de Unidad Económica y Costo Variable Estimado por Organización

La plataforma mide consumo en tiempo real por organización, usuario, conversación, documento, páginas, tokens y segundos de audio (`usage_records` + `ai_usage_events` + `GET /api/v1/assistant/usage` y `GET /api/v1/dashboard/summary`).

**Supuestos técnicos base de costo variable (referencia de mercado a verificar en staging):**
- **Compute + DB + Redis + Qdrant compartido:** prorrateo aproximado \$1,50 – \$8,00 USD/org activa según plan (embeddings ONNX locales y Tesseract sin costo por llamada).
- **Almacenamiento S3 + KMS:** ~\$0,023 USD/GB-mes + tráfico egreso.
- **LLM generativo (modelo flash/mini ~\$0,15 / \$0,60 por 1M tokens):** costo directo al 50% de utilización de cuota entre \$0,05 y \$12,00 USD/mes.
- **Voz (Whisper STT ~\$0,006/min + TTS):** opcional por opt-in; acotado por `AUDIO_MAX_DURATION_SECONDS` y `AI_MONTHLY_BUDGET_USD`.

| Plan | Ingreso ref. mensual | Infra + OCR + S3 prorrateado | Costo IA + Voz est. (uso típico 50% cuota) | Soporte y pasarela (~3,5%) | Costo variable total est. | Margen de contribución bruto est. |
|---|---:|---:|---:|---:|---:|---:|
| **Free / Trial** | \$0,00 | \$0,60 | \$0,05 (modo extractivo \$0) | \$0,00 | ~\$0,65 USD | -\$0,65 USD (CAC / prueba) |
| **Starter** | \$49,00 | \$2,50 | \$0,45 – \$1,50 | \$2,70 | ~\$5,65 – \$6,70 USD | **~86% – 88%** |
| **Professional** | \$149,00 | \$6,00 | \$3,50 – \$7,50 | \$8,20 | ~\$17,70 – \$21,70 USD | **~85% – 88%** |
| **Business** | \$399,00 | \$15,00 | \$12,00 – \$28,00 | \$19,00 | ~\$46,00 – \$62,00 USD | **~84% – 88%** |
| **Enterprise** | Contrato | Dedicado / VPC | BYOK / Vertex dedicado | Acuerdo SLA | Cotizado | Objetivo ≥ 75% |

> **Regla anti-desborde:** si una organización activa uso intensivo de modelos pesados (`gpt-4o` / `claude-3-5-sonnet`) o audio continuo, el presupuesto mensual `AI_MONTHLY_BUDGET_USD` bloquea con `402 AI_BUDGET_EXCEEDED` antes de erosionar el margen.

---

## 4. Política de Activación Comercial

1. Mantener `BILLING_PROVIDER=sandbox` y `BILLING_LIVE_ENABLED=false` hasta aprobar cuentas Stripe / Mercado Pago / Transbank y precios finales en CLP/UF/USD.
2. Ejecutar primero 3 pilotos controlados ([PILOT.md](PILOT.md)) sin construir integraciones ERP hasta validar flujos reales de clientes.
