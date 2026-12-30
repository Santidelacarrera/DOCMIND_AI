# Índice de documentación

Qué está vigente y qué es histórico. Revisado el 2026-12-16 (DOCMIND AI 1.0). Si dos documentos se contradicen, manda el de la sección «Estado actual».

## Estado actual

| Documento | Para qué |
|---|---|
| [AGENT_STATE.md](AGENT_STATE.md) | Programa DocuMind 2.0: matriz de estado de la etapa A y los 22 módulos, bloqueos y siguiente tarea (fuente única de verdad del trabajo del agente) |
| [FINAL_AUDIT_AND_READINESS_REPORT.md](FINAL_AUDIT_AND_READINESS_REPORT.md) | Auditoría final punto por punto del Prompt Maestro, resultados de pruebas y preparación comercial |
| [MASTER_IMPLEMENTATION_PLAN.md](MASTER_IMPLEMENTATION_PLAN.md) | Auditoría de repositorio y cierres verificados de Fases A–H (DOCMIND AI 1.0) |
| [AI_AGENT_ARCHITECTURE.md](AI_AGENT_ARCHITECTURE.md) | Arquitectura de DocMind Assistant, herramientas ORM, anti-alucinación y costos IA |
| [MULTIMODAL_ARCHITECTURE.md](MULTIMODAL_ARCHITECTURE.md) | Voz por turnos STT/TTS, retención cero, adjuntos chat y flag tiempo real |
| [CHANGELOG.md](CHANGELOG.md) | Registro de cambios de la versión 1.0.0 |
| [PRIVACY_COMPLIANCE_CL_21719.md](PRIVACY_COMPLIANCE_CL_21719.md) | Marco legal chileno actualizado (Ley N° 19.628 / Ley N° 21.719 / Ley N° 21.855 -> 15 oct 2027) |
| [PRIVACY.md](PRIVACY.md) · [TERMS_OF_SERVICE_DRAFT_CL.md](TERMS_OF_SERVICE_DRAFT_CL.md) · [SUBPROCESSORS.md](SUBPROCESSORS.md) | Borradores legales y lista de subencargados (requieren revisión de abogado) |
| [FINAL_READINESS_REPORT.md](FINAL_READINESS_REPORT.md) | Informe ejecutivo de preparación técnica de ronda previa (2026-11-16) |
| [FINAL_REPOSITORY_AUDIT.md](FINAL_REPOSITORY_AUDIT.md) | Auditoría integral del repositorio de ronda previa (2026-11-16) |
| [DOCMIND_IMPLEMENTATION_STATUS.md](DOCMIND_IMPLEMENTATION_STATUS.md) | Qué está implementado y validado |
| [DOCMIND_TECHNICAL_DEBT.md](DOCMIND_TECHNICAL_DEBT.md) | Deuda abierta y saldada, con evidencia |
| [DOCMIND_ROADMAP.md](DOCMIND_ROADMAP.md) | Siguiente trabajo por prioridad y lo bloqueado por el propietario |
| [DOCMIND_ARCHITECTURE_AUDIT.md](DOCMIND_ARCHITECTURE_AUDIT.md) | Auditoría de arquitectura de referencia |
| [PRODUCTION_CHECKLIST.md](PRODUCTION_CHECKLIST.md) | Lo que falta para salir a producción, separando lo hecho de lo que requiere al propietario |
| [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md) | Límites conocidos del producto |
| [UNIFICATION_PROGRESS.md](UNIFICATION_PROGRESS.md) | Unificación de ContextRAG dentro de DOCMIND (ADR-005): auditoría, matriz, entregas y pendientes |
| [decisions/](decisions/) y [DECISIONS_2026-11-10.md](DECISIONS_2026-11-10.md) | ADR y decisiones vigentes |

## Uso y operación

[INSTALLATION.md](INSTALLATION.md) · [ENVIRONMENT.md](ENVIRONMENT.md) · [DEVELOPMENT.md](DEVELOPMENT.md) · [TESTING.md](TESTING.md) · [DESIGN.md](DESIGN.md) · [TROUBLESHOOTING.md](TROUBLESHOOTING.md) · [DEPLOYMENT.md](DEPLOYMENT.md) · [PRODUCTION_DEPLOYMENT_GUIDE.md](PRODUCTION_DEPLOYMENT_GUIDE.md) · [S3_KMS_PRODUCTION_SETUP.md](S3_KMS_PRODUCTION_SETUP.md) · [LLM_PRODUCTION_SETUP.md](LLM_PRODUCTION_SETUP.md) · [BACKUP_AND_RESTORE.md](BACKUP_AND_RESTORE.md) · [STAGING.md](STAGING.md) · [OPERATIONS.md](OPERATIONS.md) · [CIERRE_DE_CLIENTE.md](CIERRE_DE_CLIENTE.md) (entregar y borrar todo al terminar un contrato) · [OBSERVABILITY.md](OBSERVABILITY.md) (alertas en `deploy/prometheus/`) · [RELIABILITY.md](RELIABILITY.md) · [API.md](API.md)

## Diseño y seguridad

[architecture.md](architecture.md) · [RLS_DESIGN.md](RLS_DESIGN.md) · [RLS_VALIDATION_REPORT.md](RLS_VALIDATION_REPORT.md) · [rls/](rls/) · [SECURITY.md](SECURITY.md) · [SECURITY_FINAL_REPORT.md](SECURITY_FINAL_REPORT.md) · [GRANULAR_PERMISSIONS.md](GRANULAR_PERMISSIONS.md) · [security/threat-model.md](security/threat-model.md) · [AUTHORIZATION_MATRIX.md](AUTHORIZATION_MATRIX.md) · [AUTHORIZATION_POLICY.md](AUTHORIZATION_POLICY.md) · [DOCUMENT_AUTHORIZATION.md](DOCUMENT_AUTHORIZATION.md) · [DATA_RETENTION.md](DATA_RETENTION.md) · [INGESTION.md](INGESTION.md) · [LOCAL_PROCESSING.md](LOCAL_PROCESSING.md) · [EXTERNAL_DEPENDENCIES.md](EXTERNAL_DEPENDENCIES.md) · [CASE_QUERY.md](CASE_QUERY.md)

## Calidad

[EVALUATION.md](EVALUATION.md) · [RAG_EVALUATION_REPORT.md](RAG_EVALUATION_REPORT.md) y los informes en [evaluation/](evaluation/) (`baseline-report.*`, `rag-report*.*`, `hybrid-retrieval-2026-11-12.md`). Para comparar otros modelos con el corpus sintético y una GPU de Google Colab: [evaluation/COLAB_MODELOS.md](evaluation/COLAB_MODELOS.md).

## Demo, piloto y negocio

[COMMERCIAL_MODEL.md](COMMERCIAL_MODEL.md) · [BILLING_INTEGRATION.md](BILLING_INTEGRATION.md) · [VENTA_MANUAL.md](VENTA_MANUAL.md) (vender por transferencia) · [DEMO_EMPRESARIAL.md](DEMO_EMPRESARIAL.md) (guion vigente: levantar, sembrar con `backend/scripts/seed_demo.py` y recorrer) · [DEMO.md](DEMO.md) (búsqueda con citas, sin interfaz) · [PILOT.md](PILOT.md) · [LICENSING.md](LICENSING.md) · [NOTA_PROYECTO.md](NOTA_PROYECTO.md) · [empresa.md](empresa.md)

## Histórico (no reflejan el estado actual)

| Documento | Superado por |
|---|---|
| [AUDIT_2026-10-26.md](AUDIT_2026-10-26.md), [AUDIT_PHASE2_2026-10-26.md](AUDIT_PHASE2_2026-10-26.md), [AUDIT_FINAL_2026-10-26.md](AUDIT_FINAL_2026-10-26.md), [AUDIT_PRODUCTION_2026-10-27.md](AUDIT_PRODUCTION_2026-10-27.md) | `DOCMIND_*.md` (2026-11-10 en adelante) |
| [CONTEXTRAG_INTEGRATION.md](CONTEXTRAG_INTEGRATION.md) | ADR-005 y [CONTEXTRAG_SYNC_RETIREMENT_PLAN.md](CONTEXTRAG_SYNC_RETIREMENT_PLAN.md) (sincronización retirada) |
| [DECISIONS_2026-10-30.md](DECISIONS_2026-10-30.md) | `DECISIONS_2026-11-10.md` y los ADR, salvo lo que estos no traten |
