# DOCMIND AI

Plataforma SaaS B2B multiempresa de inteligencia documental para cargar, organizar, extraer, comparar y consultar documentos mediante IA verificable, orientada a empresas en Chile (DTE, contratos, pólizas, escrituras, informes financieros y expedientes).

## Capacidades principales (v1.0)

- **Ingesta multiformato y OCR:** PDF (digital y escaneado), Word (`.docx`), Excel (`.xlsx`), PowerPoint (`.pptx`), CSV, TXT/MD e imágenes, con detección de duplicados por SHA-256, protección contra contenido activo/macros y escaneo antivirus (ClamAV fail-closed en producción).
- **Extracción estructurada y revisión humana:** esquemas JSON versionados (incluyendo plantilla `dte_cl`), validación de RUT chileno módulo 11, procedencia por página y fragmento, corrección auditada sin sobrescribir `original_value` y exportación JSON/CSV/XLSX.
- **DocMind Assistant (agente multimodal verificable):** recuperación híbrida (Qdrant + BM25 + reranking opcional), 10 herramientas ORM en backend, streaming SSE, citas por afirmación, abstención cuando falta evidencia, detección de contradicciones, confirmación humana explícita (`AgentPendingAction`), entrada/salida de voz por turnos con retención cero por defecto y adjuntos directos en chat.
- **Seguridad Zero Trust y aislamiento:** JWT con revocación por versión de sesión, Argon2id, MFA TOTP, CSRF, PostgreSQL Row-Level Security (RLS) en todas las tablas de tenant, cifrado AES-256-GCM en conversaciones y control de costos IA (`AiUsageEvent` + presupuesto mensual).
- **Experiencia *Archival Precision* (`es-CL`):** interfaz clara empresarial localizada a Chile (CLP, RUT, fechas) con visor documental partido, búsqueda en texto, panel de analítica real de 14 días y papelera recuperable.

## Inicio rápido en desarrollo local

### Requisitos
- Python 3.12+ (en entorno aislado `backend/.venv`), Node.js 20+, opcionalmente Docker Compose para PostgreSQL 17 / Redis 7 / Qdrant.

### 1. Backend
```bash
cd backend
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

### 2. Frontend
```bash
cd frontend
npm ci
npm run dev
```

### 3. Docker Compose completo (API + Worker + Scheduler + PostgreSQL + Redis + Qdrant + Web)
```bash
cp .env.example .env
docker compose up --build -d
```

## Pruebas y verificación

- Backend estático y pruebas: `ruff check .`, `mypy app`, `bandit -r app -ll`, `pytest --ignore=tests/test_docker_integration.py --cov=app --cov-fail-under=75`.
- Evaluación RAG: `python -m app.evaluation.rag --corpus extended --retrieval hybrid --answer-mode generative --min-citation-accuracy 1.0 --min-abstention-accuracy 1.0`.
- Frontend: `npm run lint && npm run typecheck && npm run build`.
- Aceptación en staging: `python backend/scripts/staging_smoke.py --base-url <URL> --acceptance`.

## Documentación clave

- [Plan Maestro de Implementación](docs/MASTER_IMPLEMENTATION_PLAN.md)
- [Arquitectura de DocMind Assistant](docs/AI_AGENT_ARCHITECTURE.md) · [Arquitectura Multimodal](docs/MULTIMODAL_ARCHITECTURE.md)
- [Seguridad](docs/SECURITY.md) · [Matriz de Autorización](docs/AUTHORIZATION_MATRIX.md)
- [Privacidad Chile (Ley 19.628 / 21.719 / 21.855)](docs/PRIVACY_COMPLIANCE_CL_21719.md) · [Política de Privacidad (Borrador)](docs/PRIVACY.md) · [Términos B2B (Borrador)](docs/TERMS_OF_SERVICE_DRAFT_CL.md)
- [Despliegue](docs/DEPLOYMENT.md) · [Operaciones y RPO/RTO](docs/OPERATIONS.md) · [Pruebas](docs/TESTING.md)
- [Modelo Comercial](docs/COMMERCIAL_MODEL.md) · [Plan de Pilotos](docs/PILOT.md) · [Índice completo](docs/INDEX.md)
