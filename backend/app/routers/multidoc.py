"""Multi-document chat (M6): one question over several documents, in four modes.

``POST /api/v1/ask/multidoc`` takes a question, a ``mode`` and a scope, and answers with citations
(document, page and the literal fragment) for every statement:

* ``answer``: the ``/ask`` answer over the scope (same pipeline, same response under ``result``).
* ``compare``: the ``/ask`` answer of each document of the scope, side by side.
* ``contradictions``: statements of two different documents that disagree, each side cited.
* ``obligations``: duties, deadlines and responsible parties stated by each document.

Scope (one of them, or none for ``answer`` over every visible project): ``document_ids`` (up to 25),
``project_id``, ``tag`` or ``category`` (the two document classifications the data model has; there
are no folders or clients). A project may be combined with ``document_ids``, ``tag`` or ``category`` to
narrow them. The organization comes from the validated membership; every document of the scope must be
live (``deleted_at IS NULL``) and in a project the caller may read. A document of another organization,
of a project the caller may not read, deleted or nonexistent gets the same 404.
"""

import logging
import uuid
from collections.abc import Callable
from typing import Any, Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import api_support, plans, vector_index
from app.core import settings
from app.db import get_db
from app.models import AuditLog, Document, QueryHistory, User
from app.project_access import accessible_project_ids, as_strings, require_document, require_project
from app.rag import multidoc
from app.rate_limit import enforce
from app.routers.ask import _answer, _answer_body, _vector_store_outage
from app.security import ApiPrincipal, current_user, membership

logger = logging.getLogger("docmind")

router = APIRouter()

# Rows read to resolve a tag scope (tags are a JSON list, filtered after the query like /documents does).
_TAG_SCAN_LIMIT = 2000


class MultiDocInput(BaseModel):
    question: str = Field(min_length=3, max_length=500)
    mode: Literal["answer", "compare", "contradictions", "obligations"] = "answer"
    document_ids: list[uuid.UUID] | None = Field(default=None, max_length=multidoc.MAX_DOCUMENTS)
    project_id: uuid.UUID | None = None
    tag: str | None = Field(default=None, min_length=1, max_length=40)
    category: str | None = Field(default=None, min_length=1, max_length=64)
    top_k: int = Field(default=4, ge=1, le=8)


def _guarded(call: Callable[[], Any]) -> Any:
    """Retrieval and model errors as ``/ask`` reports them: a 503 the client may retry, never a 500."""
    from app.ingestion.vectorstore import EmbeddingModelMismatch
    from app.rag.generation import GenerationError

    try:
        return call()
    except EmbeddingModelMismatch:
        raise HTTPException(503, "EMBEDDING_MODEL_MISMATCH") from None
    except GenerationError:
        raise HTTPException(503, "LLM_UNAVAILABLE") from None
    except HTTPException:
        raise
    except Exception as exc:
        if _vector_store_outage(exc):
            logger.warning("vector store unavailable for a multidoc question", extra={"error": type(exc).__name__})
            raise HTTPException(503, "VECTOR_INDEX_UNAVAILABLE") from None
        raise


def _resolve_scope(
    db: Session, org_id: uuid.UUID, user: User | ApiPrincipal, payload: MultiDocInput,
) -> tuple[str, list[Document] | None, list[uuid.UUID]]:
    """``(scope type, documents or None for "whole project/organization", projects to search)``.

    Documents are checked one by one with ``require_document`` (organization, liveness, project access);
    any refusal is the same 404 as a document that does not exist."""
    visible = accessible_project_ids(db, org_id, user)
    project = payload.project_id
    if project is not None:
        require_project(db, org_id, user, project)
        visible = [project]
    if payload.document_ids is not None:
        if not payload.document_ids:
            raise HTTPException(422, "SCOPE_EMPTY")
        docs: list[Document] = []
        for doc_id in dict.fromkeys(payload.document_ids):
            item = require_document(db, org_id, user, doc_id)
            if project is not None and item.project_id != project:
                raise HTTPException(404, "DOCUMENT_NOT_FOUND")
            docs.append(item)
        return "documents", docs, visible
    if payload.tag is not None or payload.category is not None:
        if not visible:
            raise HTTPException(422, "SCOPE_EMPTY")
        query = select(Document).where(
            Document.organization_id == org_id,
            Document.deleted_at.is_(None),
            Document.project_id.in_(visible),
        )
        if payload.category is not None:
            query = query.where(Document.category == payload.category.strip().lower())
        tag = payload.tag.strip().lower() if payload.tag is not None else None
        matched: list[Document] = []
        for item in db.scalars(query.order_by(Document.created_at.desc()).limit(_TAG_SCAN_LIMIT)):
            if tag is not None and tag not in {str(t).lower() for t in (item.tags or [])}:
                continue
            matched.append(item)
            if len(matched) > multidoc.MAX_DOCUMENTS:
                raise HTTPException(422, "SCOPE_TOO_LARGE")
        if not matched:
            raise HTTPException(422, "SCOPE_EMPTY")
        return ("tag" if tag is not None else "category"), matched, visible
    if project is not None:
        if payload.mode == "answer":
            return "project", None, visible
        in_project = list(db.scalars(
            select(Document).where(
                Document.organization_id == org_id, Document.project_id == project, Document.deleted_at.is_(None),
            ).order_by(Document.created_at.desc()).limit(multidoc.MAX_DOCUMENTS + 1)
        ))
        if len(in_project) > multidoc.MAX_DOCUMENTS:
            raise HTTPException(422, "SCOPE_TOO_LARGE")
        if not in_project:
            raise HTTPException(422, "SCOPE_EMPTY")
        return "project", in_project, visible
    if payload.mode != "answer":
        raise HTTPException(422, "SCOPE_REQUIRED")
    return "organization", None, visible


@router.post("/api/v1/ask/multidoc")
def ask_multidoc(
    organization_id: str,
    payload: MultiDocInput,
    request: Request,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Ask one question across several documents: answer, compare, contradictions or obligations.

    Every statement carries its citations, verified against the retrieved chunks; without enough evidence
    the response abstains. Question and document text are not logged."""
    enforce(request, "ask_multidoc", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    if payload.mode in ("compare", "contradictions"):
        plans.require_feature(db, org_id, "document_comparison")
    scope_type, docs, projects = _resolve_scope(db, org_id, user, payload)
    if payload.mode in ("compare", "contradictions") and docs is not None and len(docs) < 2:
        raise HTTPException(422, "MULTIDOC_NEEDS_TWO_DOCUMENTS")
    if not vector_index.enabled():
        raise HTTPException(503, "VECTOR_INDEX_DISABLED")
    plans.check_query_quota(db, org_id)

    allowed = {str(d.id) for d in docs} if docs is not None else None
    project_scope: dict[str, Any] = (
        {"project_id": str(payload.project_id)} if payload.project_id is not None
        else {"project_ids": as_strings(projects)}
    )

    def is_live(document_id: str) -> bool:
        if allowed is not None and document_id not in allowed:
            return False
        try:
            doc_uuid = uuid.UUID(document_id)
        except ValueError:
            return False
        return db.scalar(
            select(Document.id).where(
                Document.id == doc_uuid,
                Document.organization_id == org_id,
                Document.deleted_at.is_(None),
                Document.project_id.in_(projects),
            )
        ) is not None

    cfg = settings()
    generative = plans.generative_ask(db, org_id)
    # One embedding per distinct text for the whole request: the question is asked of every document.
    pipeline = vector_index.get_pipeline().with_embedding_cache()
    common: dict[str, Any] = {
        "tenant_id": str(org_id), "question": payload.question, "top_k": payload.top_k, "is_live": is_live,
        "min_coverage": cfg.ask_min_evidence_coverage, "min_similarity": cfg.ask_min_semantic_similarity,
        **project_scope,
    }
    body: dict[str, object]
    citations: list[dict[str, Any]]
    if payload.mode == "answer":
        result = _answer(
            pipeline, generative=generative, document_ids=sorted(allowed) if allowed is not None else None, **common
        )
        answer_body = _answer_body(result)
        body = {"abstained": result.abstained, "result": answer_body}
        citations = cast(list[dict[str, Any]], answer_body["citations"])
        abstained, answer_mode, preview = result.abstained, str(result.mode), str(result.text)
    else:
        if docs is None:  # every mode but "answer" resolves a document list or refuses
            raise HTTPException(422, "SCOPE_REQUIRED")
        scope_docs = [multidoc.ScopeDocument(str(d.id), d.filename) for d in docs]
        mode_result = _guarded(lambda: _run_mode(payload, scope_docs, pipeline, common, generative))
        body = multidoc.result_body(mode_result)
        citations = [multidoc.citation_dict(c) for c in multidoc.cited(mode_result)]
        abstained, preview = mode_result.abstained, multidoc.preview(mode_result)
        answer_mode = "generative" if generative else "extractive"
    body = {
        "mode": payload.mode,
        "answer_mode": answer_mode,
        "scope": {
            "type": scope_type,
            "project_id": str(payload.project_id) if payload.project_id else None,
            "documents": [
                {"id": str(d.id), "filename": d.filename, "project_id": str(d.project_id),
                 "indexed": d.indexed_at is not None}
                for d in (docs or [])
            ],
        },
        **body,
    }
    masked_q = pipeline.mask_query(tenant_id=str(org_id), question=payload.question)
    db.add(
        QueryHistory(
            organization_id=org_id,
            user_id=user.id if isinstance(user, User) else None,
            project_id=payload.project_id,
            question=masked_q[:500],
            answer_preview=preview[:1000],
            abstained=abstained,
            mode=f"multidoc:{payload.mode}"[:24],
            citations=citations,
            document_ids=sorted(allowed) if allowed is not None else [],
        )
    )
    plans.record_query_usage(db, org_id)
    db.add(
        AuditLog(
            organization_id=org_id,
            actor_id=user.id if isinstance(user, User) else None,
            action="document.ask_multidoc",
            target_type="project" if payload.project_id else "organization",
            target_id=str(payload.project_id or org_id),
            metadata_={
                "mode": payload.mode, "scope": scope_type, "documents": len(allowed or ()),
                "citations": len(citations), "abstained": abstained,
            },
        )
    )
    db.commit()
    return body


def _run_mode(
    payload: MultiDocInput, documents: list[multidoc.ScopeDocument], pipeline: Any, common: dict[str, Any],
    generative: bool,
) -> multidoc.ModeResult:
    from app.ingestion.answering import retrieve
    from app.rag import generation

    cfg = settings()
    pipeline = pipeline.ensure_embedding_cache()  # the request's cache when it has one, never a second, empty one
    if payload.mode == "compare":
        return multidoc.compare(
            documents, lambda d: _answer(pipeline, generative=generative, document_ids=[d.id], **common)
        )
    keys = ("tenant_id", "question", "top_k", "is_live", "project_id", "project_ids")
    retrieval: dict[str, Any] = {k: common[k] for k in keys if k in common}
    hits = {d.id: retrieve(pipeline, document_ids=[d.id], **retrieval) for d in documents}
    generator = generation.build_generator(cfg.llm_provider) if generative else None
    options: dict[str, Any] = {
        "generator": generator, "threshold": cfg.ask_generation_threshold, "context_chars": cfg.ask_context_chars,
    }
    if payload.mode == "obligations":
        return multidoc.obligations(
            payload.question, hits, documents, min_coverage=cfg.ask_min_evidence_coverage, **options,
        )
    return multidoc.contradictions(payload.question, hits, documents, **options)
