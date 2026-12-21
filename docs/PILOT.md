# DOCMIND AI 1.0 — Plan de Pilotos Controlados (3 Organizaciones Chile)

> **Regla previa obligatoria:** Ningún piloto carga datos personales o tributarios reales sin autorización escrita del cliente participante, revisión legal del DPA ([DPA_TEMPLATE_CL_21719.md](DPA_TEMPLATE_CL_21719.md)) y credenciales empresariales aprobadas (`LLM_PROVIDER=vertex`, `STORAGE_PROVIDER=s3`, `ANTIVIRUS_PROVIDER=clamav`).

---

## 1. Selección de los 3 Pilotos Objetivo

| Piloto | Perfil de organización | Caso de uso principal | Criterio de éxito medible |
|---|---|---|---|
| **Piloto 1** | **Estudio contable (PyME Chile)** | Carga por lotes de facturas DTE / PDF y exportación mensual a Excel/CSV con RUT validado módulo 11 | ≥ 90% ahorro de digitación manual en campos `rut_emisor`, `folio`, `fecha` y `monto_total`; 0 errores de exportación |
| **Piloto 2** | **Departamento de finanzas / facturación** | Consultas mensuales al **DocMind Assistant** (suma de montos, IVA, documentos pendientes, voz/dictado) | Respuestas con 100% de citas verificables y abstención ante consultas sin respaldo |
| **Piloto 3** | **Estudio jurídico** | Gestión por expedientes/proyectos, comparación de contratos, detección de cláusulas contradictorias y visor con salto por página | Detección de divergencias contractuales y aislamiento estricto de permisos por proyecto |

---

## 2. Protocolo Operativo del Piloto (4 Semanas por Organización)

1. **Semana 0 — Pre-requisitos legales y técnicos:**
   - Firma de acuerdo de confidencialidad y DPA revisado por abogado (Ley N° 19.628 / transición Ley N° 21.719–21.855).
   - Verificación en staging con `python backend/scripts/staging_smoke.py --base-url <STAGING_URL> --acceptance`.
   - Definición de tope mensual `AI_MONTHLY_BUDGET_USD` por organización piloto.
2. **Semana 1 — Incorporación (*Onboarding*):**
   - Creación de organización aislada, alta de 2–5 usuarios con MFA activo y configuración de esquema JSON propio (`/schemas`).
   - Carga inicial de 30–100 documentos representativos y revisión humana en `/review`.
3. **Semana 2–3 — Uso real asistido:**
   - Uso diario de búsqueda híbrida, DocMind Assistant (`/assistant`) y exportación JSON/CSV/XLSX.
   - Registro de correcciones humanas y medición real de consumo en `/dashboard` y `/api/v1/assistant/usage`.
4. **Semana 4 — Evaluación y decisión de cierre:**
   - Revisión de latencia, precisión de campos, costo variable real por organización y feedback de usabilidad antes de definir tarifa definitiva o integraciones ERP en DOCMIND AI 1.1.
