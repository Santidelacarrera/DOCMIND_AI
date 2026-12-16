# Architecture

```mermaid
flowchart LR
  U[User] --> W[Next.js]
  W --> A[FastAPI /api/v1]
  A --> P[(PostgreSQL)]
  A --> R[(Redis)]
  A --> S[StorageProvider]
  R --> C[Celery worker]
  C --> D[Document processing]
  D --> X[PDF parser / OCRProvider / LLMProvider]
  D --> P
```

Modular monolith (ADR-001, ADR-005): one backend, one document model, one pipeline. Modules inside `backend/app/`:

| Module | Responsibility |
|---|---|
| `routers/` | HTTP/SSE API (`100` `/api/v1/*` routes, `107` total inventoried routes); primary authorization boundary |
| `agent/` | DocMind Assistant orchestrator, 10 ORM backend tools, anti-hallucination verification and `AiUsageEvent` cost ledger |
| `multimodal/` | Turn-based STT/TTS voice adapters (magic-byte checks, duration limits, zero raw audio retention) |
| `ingestion/` | Sanitising, multi-format extraction (PDF/DOCX/TXT/MD/CSV/XLSX/PPTX/images) & OCR, PII masking, page-bounded chunks, embeddings, Qdrant store, extractive answers |
| `rag/` | BM25, rank fusion, claim verification, named-term gate, conflicts, safety guard, alias resolution, verified generation |
| `intelligence.py`, `plans.py`, `billing_providers.py` | Document classification, entities, summaries, comparisons, SaaS plans/quotas and Stripe/Mercado Pago/Transbank/Sandbox adapters |
| `conversations.py`, `routers/conversations.py` | AES-256-GCM encrypted, private conversations with key rotation |
| `worker.py`, `vector_index.py`, `retention.py`, `reconcile.py` | Asynchronous processing, indexing, deletion outbox, retention and trash recovery |
| `rls.py`, `security.py`, `project_access.py`, `mfa.py` | Tenancy: PostgreSQL RLS (`0001..0015`), Argon2id, JWT session versioning, TOTP MFA and case-level authorization |
| `evaluation/` | Extraction and RAG evaluation (`python -m app.evaluation.rag --corpus extended`) |

See [`README.md`](../README.md) and [`AI_AGENT_ARCHITECTURE.md`](AI_AGENT_ARCHITECTURE.md) for the end-to-end architecture and question-answering flow.

The API is the authorization boundary. Every organization-owned query receives an organization id derived from the authenticated principal; client-supplied organization ids never grant access. Workers reload the document version from the database and atomically claim jobs, making retries safe.

---
Relacionado: [[empresa]]
