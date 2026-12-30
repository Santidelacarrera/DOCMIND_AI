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
   - Creación de organización aislada con acceso por invitación (sección 3), alta de 2–5 usuarios con MFA activo y configuración de esquema JSON propio (`/schemas`).
   - Carga inicial de 30–100 documentos representativos y revisión humana en `/review`.
3. **Semana 2–3 — Uso real asistido:**
   - Uso diario de búsqueda híbrida, DocMind Assistant (`/assistant`) y exportación JSON/CSV/XLSX.
   - Registro de correcciones humanas y medición real de consumo en `/dashboard` y `/api/v1/assistant/usage`.
4. **Semana 4 — Evaluación y decisión de cierre:**
   - Revisión de latencia, precisión de campos, costo variable real por organización y feedback de usabilidad antes de definir tarifa definitiva o integraciones ERP en DOCMIND AI 1.1.

---

## 3. Acceso por invitación

En un piloto cerrado solo entra quien fue invitado. Con `REGISTRATION_MODE=invitation`, nadie se registra ni crea organizaciones por su cuenta ([ENVIRONMENT.md](ENVIRONMENT.md)).

1. **Antes de activarlo**, con el registro todavía abierto: crear la cuenta de quien opera el piloto (cada invitación registra quién la envió) y correr `staging_smoke.py`, que registra dos organizaciones de prueba y falla si el registro es por invitación o si hay `TERMS_VERSION`.
2. **Configurar** `REGISTRATION_MODE=invitation`, `SUPPORT_EMAIL` y, cuando un abogado haya aprobado los textos y estén publicados, `TERMS_VERSION`, `TERMS_URL` y `PRIVACY_URL`. Reiniciar la API.
3. **Crear la organización del cliente e invitar a su dueño**, desde `backend/`, con la configuración del entorno. Sin `--yes` solo muestra lo que haría:

   ```bash
   python scripts/invite_customer.py --organization "Estudio Ejemplo" --email duena@example.com --operator-email operador@example.com
   python scripts/invite_customer.py --organization "Estudio Ejemplo" --email duena@example.com --operator-email operador@example.com --yes
   ```

   `--print-link` muestra además el enlace, para entregarlo por otro canal: se cuida como una contraseña. Si vence sin usarse (`INVITATION_EXPIRY_HOURS`, 72 por defecto), repetir el mismo comando anula el anterior y envía uno nuevo, sin crear otra organización.
4. **La persona invitada** abre el enlace, crea su cuenta con ese mismo correo, acepta los términos si los hay y entra directo a la organización. Si ya tenía cuenta, inicia sesión y acepta la invitación.
5. **El dueño invita a su equipo** desde *Miembros*; cada persona entra con el rol que le asignaron y sin una organización de más.

Con SSO, la primera vez también se entra por el enlace de la invitación; desde entonces funciona el inicio de sesión corporativo.
