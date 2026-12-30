# Cumplimiento Técnico — Protección de Datos Personales en Chile (Ley N° 19.628, Ley N° 21.719 y Ley N° 21.855)

> **Aviso importante:** Este documento describe controles técnicos implementados en la plataforma y brechas operativas pendientes. **No constituye certificación jurídica ni asesoría legal.** Todo contrato, DPA o política pública debe ser revisado por un abogado habilitado en Chile antes de su uso comercial.

**Marco normativo vigente y transición:**
- **Ley N° 19.628** sobre Protección de la Vida Privada (actualmente vigente en Chile).
- **Ley N° 21.719** que regula la protección y el tratamiento de los datos personales y crea la Agencia de Protección de Datos Personales.
- **Ley N° 21.855** (publicada en el Diario Oficial el 23 de noviembre de 2026): modificó la entrada en vigencia general de la Ley N° 21.719 al **15 de octubre de 2027** y amplió la composición del Consejo Directivo de la Agencia a **5 consejeros**.

**Rol habitual de DOCMIND AI (SaaS B2B):** *Encargado de Tratamiento* respecto de los documentos, expedientes y consultas procesadas por cuenta de cada organización cliente (*Responsable de Datos*), y *Responsable* respecto de las cuentas de usuario, facturación y registros de auditoría de plataforma.

---

## 1. Matriz de cumplimiento técnico implementado vs. pendiente legal/operativo

| Obligación (Ley 19.628 / 21.719 / 21.855) | Qué ya implementa el código de DOCMIND AI | Qué debe cerrar el operador / equipo legal antes de producción comercial |
|---|---|---|
| **Licitud y finalidad (Arts. 3, 12)** | Aislamiento por organización (`organization_id`) y proyecto (`project_id`) con RBAC (`OWNER`, `ADMIN`, `MEMBER`, `VIEWER`) y **PostgreSQL RLS** en todas las tablas de tenant (`0009`–`0015`). El registro puede exigir la aceptación de una versión de los términos y la política de privacidad (`TERMS_VERSION`, `TERMS_URL`, `PRIVACY_URL`): enlaza a los textos publicados y guarda en `audit_logs` (`terms.accept`) quién aceptó, qué versión y cuándo. | Revisión legal y publicación de Política de Privacidad ([PRIVACY.md](PRIVACY.md)), Términos de Servicio ([TERMS_OF_SERVICE_DRAFT_CL.md](TERMS_OF_SERVICE_DRAFT_CL.md)) y firma de DPA ([DPA_TEMPLATE_CL_21719.md](DPA_TEMPLATE_CL_21719.md)) con cada cliente B2B. |
| **Minimización y protección desde el diseño (Art. 14 quáter)** | Enmascaramiento determinista en [pii.py](../backend/app/ingestion/pii.py) y [entities.py](../backend/app/ingestion/entities.py) (incluyendo **RUT chileno** módulo 11) antes de indexar en Qdrant; retención **cero por defecto** de grabaciones de audio en el asistente (`audio_retained: false`). | Documentar configuración de `PII_DETECTORS` por cliente y validar alcance de `spacy` NER cuando se procesen datos sensibles reales. |
| **Seguridad y cifrado (Art. 14 quáter)** | Contraseñas con **Argon2id**, MFA TOTP (RFC 6238), cookies `HttpOnly`/`Secure`, CSRF double-submit, conversaciones cifradas con **AES-256-GCM por organización**, claves API SHA-256, defensa contra *prompt injection*, redacción de secretos y validación SSRF en webhooks. | Activar `ENVIRONMENT=production`, ClamAV (`ANTIVIRUS_PROVIDER=clamav`), S3 privado con KMS, TLS y backups cifrados probados en restauración. |
| **Transferencia internacional y subencargados (Arts. 27–28)** | `GET /api/v1/privacy/policy-summary` alerta explícitamente (`third_party_ai_transfer_warning: true`) si se usa `LLM_PROVIDER=gemini` (AI Studio). Embeddings corren **100 % locales** (`EMBEDDING_PROVIDER=local`). | Migrar a `LLM_PROVIDER=vertex` (Vertex AI con CDPA empresarial) o equivalente con DPA antes de subir datos reales, y publicar lista vigente de subencargados ([SUBPROCESSORS.md](SUBPROCESSORS.md)). |
| **Derechos ARCOP: Acceso y Portabilidad (Arts. 5 y 9)** | `GET /api/v1/privacy/me/export` genera JSON estructurado (`schema_version: "cl-21719-v1"`) sin exponer secretos; las métricas de costos IA excluyen contenido confidencial. | Habilitar canal formal de atención (`privacidad@`) y flujo interno dentro del plazo legal de **30 días corridos**. |
| **Derechos ARCOP: Rectificación (Art. 6)** | Edición humana de campos extraídos (`PATCH /api/v1/extraction-fields/{id}`) conservando `original_value`, autoría y motivo de corrección. | Formalizar procedimiento contractual en Términos de Servicio. |
| **Derechos ARCOP: Supresión y Eliminación (Art. 7)** | `DELETE /api/v1/privacy/me/history` elimina historial `/ask`, conversaciones y memoria semántica; `DELETE /api/v1/documents/{id}` elimina el documento, limpia el índice vectorial mediante outbox `vector_deletions` y permite purga definitiva tras el período de retención. | Definir plazos máximos de retención en backups y contratos B2B. |
| **Trazabilidad y Notificación de Incidentes (Art. 14 quinquies)** | `audit_logs` registra accesos, subidas, descargas, borrados, confirmaciones agénticas y eventos de privacidad sin texto de documentos; playbook en [BREACH_RESPONSE_PLAYBOOK_CL_21719.md](BREACH_RESPONSE_PLAYBOOK_CL_21719.md). | Mantener el **Registro de Actividades de Tratamiento (RAT)** y designar Encargado de Prevención / Delegado de Datos cuando corresponda. |

---

## 2. Checklist inmediato previo a clientes comerciales (transición hacia 15 de octubre de 2027)

1. **Revisión por abogado chileno** de [PRIVACY.md](PRIVACY.md), [DPA_TEMPLATE_CL_21719.md](DPA_TEMPLATE_CL_21719.md), [TERMS_OF_SERVICE_DRAFT_CL.md](TERMS_OF_SERVICE_DRAFT_CL.md) y licencia comercial (`LICENSING.md`).
2. **Proveedores empresariales con DPA:** usar Vertex AI (`LLM_PROVIDER=vertex`) o equivalente con *Zero Data Retention* y S3/PostgreSQL/Redis gestionados con cifrado en reposo.
3. **Configuración de retención:** ajustar `RETENTION_DELETED_DAYS`, `RETENTION_DOCUMENT_DAYS` y `CONVERSATION_RETENTION_DAYS` según contrato.
