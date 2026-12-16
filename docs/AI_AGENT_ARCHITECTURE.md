# Arquitectura de DocMind Assistant

DocMind Assistant es el agente documental verificable incorporado en DOCMIND AI 1.0 (`backend/app/agent/` + `backend/app/routers/assistant.py`).

## 1. Principio Rector Contra Alucinaciones

El modelo de lenguaje nunca actúa como fuente de verdad. Cada respuesta factual sigue esta secuencia determinista en el backend:

1. **Revalidación previa de permisos:** antes de buscar o invocar herramientas se verifica membresía activa (`membership`), proyectos autorizados (`accessible_project_ids`), documentos vivos (`deleted_at IS NULL`) y presupuesto IA mensual (`enforce_ai_budget`).
2. **Detección de Prompt Injection y saneamiento:** se analizan las preguntas y los fragmentos recuperados (`detect_prompt_injection`, `has_active_content`, `redact_leaked_secrets`). Los documentos son datos no confiables y nunca modifican políticas ni permisos.
3. **Herramientas ejecutadas exclusivamente en backend (`app/agent/tools.py`):**
   - `search_documents`, `search_fragments`, `get_extracted_fields`, `compare_documents`, `aggregate_amounts`, `extract_dates_and_deadlines`, `identify_entities`, `summarize_document`, `get_processing_status`, `request_sensitive_action`.
   - El agente no construye ni ejecuta SQL libre; todas las consultas pasan por SQLAlchemy ORM parametrizado y acotado por `organization_id` y `project_id`.
4. **Citas generadas desde IDs reales:** las referencias `[n]` con `document_id`, `document`, `page` y `excerpt` provienen directamente del índice vectorial/BM25 o de campos `ExtractionField` persistidos.
5. **Abstención natural y detección de contradicciones:** si no existen citas respaldadas ni hechos operativos válidos, responde exactamente:
   > *"No encuentro información suficiente en los documentos disponibles para responder esa pregunta con seguridad."*
   Cuando dos fuentes difieren en fechas, montos o términos, se exhiben ambas fuentes y la discrepancia sin escoger una arbitrariamente.
6. **Confirmación humana explícita:** acciones destructivas o sensibles (p. ej. `delete_document`) crean un registro `AgentPendingAction` con expiración de 15 minutos y solo se ejecutan tras confirmación explícita en `POST /api/v1/assistant/confirm/{action_id}`.
7. **Trazabilidad y control de costos (`app/agent/cost.py`):** cada turno registra `AiUsageEvent` (proveedor, modelo, tokens, costo estimado en micro-USD), `QueryHistory` enmascarada, `ConversationMessage` cifrado con AES-GCM y `AuditLog`.
