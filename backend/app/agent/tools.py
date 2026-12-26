"""Grounded backend-only tools for DocMind Assistant.

Every tool runs strictly inside the caller's validated organization membership,
accessible project IDs, and explicit document scope. The LLM never executes
free-form SQL or sees rows outside authorized boundaries.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from datetime import timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import intelligence, timeline, vector_index
from app.api_support import audit
from app.ingestion.answering import retrieve
from app.models import (
    AgentPendingAction,
    Document,
    DocumentPage,
    ExtractionField,
    ExtractionRun,
    JobStatus,
    ProcessingJob,
    Role,
    User,
    utcnow,
)
from app.project_access import require_document
from app.rag.safety import detect_prompt_injection, has_active_content, redact_leaked_secrets
from app.security import ApiPrincipal, membership

SENSITIVE_TOOLS = frozenset({"delete_document", "bulk_export", "share_externally"})

TOOL_CATALOG: list[dict[str, Any]] = [
    {
        "name": "search_documents",
        "description": "Lista y filtra documentos autorizados por nombre, categoria o proyecto.",
        "requires_confirmation": False,
        "parameters": {"query": "str", "category": "str?", "project_id": "uuid?", "limit": "int"},
    },
    {
        "name": "search_fragments",
        "description": "Recupera fragmentos con busqueda hibrida vectorial y BM25 dentro del alcance autorizado.",
        "requires_confirmation": False,
        "parameters": {"query": "str", "top_k": "int", "project_id": "uuid?", "document_ids": "list[uuid]?"},
    },
    {
        "name": "get_extracted_fields",
        "description": "Consulta campos estructurados extraidos con su pagina y cita de origen.",
        "requires_confirmation": False,
        "parameters": {"document_id": "uuid?", "limit": "int"},
    },
    {
        "name": "compare_documents",
        "description": "Compara de 2 a 5 documentos para detectar divergencias y contradicciones.",
        "requires_confirmation": False,
        "parameters": {"document_ids": "list[uuid]", "topic": "str?"},
    },
    {
        "name": "aggregate_amounts",
        "description": "Suma, promedio y detalle de montos e IVA extraidos sin calculo mental del modelo.",
        "requires_confirmation": False,
        "parameters": {"category": "str?", "project_id": "uuid?"},
    },
    {
        "name": "extract_dates_and_deadlines",
        "description": "Extrae fechas, vigencias y vencimientos detectados en contratos, polizas y facturas.",
        "requires_confirmation": False,
        "parameters": {"project_id": "uuid?", "limit": "int"},
    },
    {
        "name": "identify_entities",
        "description": "Identifica RUTs, fechas y montos presentes en los documentos autorizados.",
        "requires_confirmation": False,
        "parameters": {"document_id": "uuid?"},
    },
    {
        "name": "summarize_document",
        "description": "Resume extractivamente las paginas procesadas de un documento autorizado.",
        "requires_confirmation": False,
        "parameters": {"document_id": "uuid", "max_sentences": "int"},
    },
    {
        "name": "get_processing_status",
        "description": "Informa estado real de procesamiento, trabajos pendientes, errores y revision humana.",
        "requires_confirmation": False,
        "parameters": {"project_id": "uuid?"},
    },
    {
        "name": "request_sensitive_action",
        "description": "Propone una accion sensible (eliminacion o exportacion masiva) que exige aprobacion humana.",
        "requires_confirmation": True,
        "parameters": {"action": "str", "target_document_id": "uuid?", "summary": "str"},
    },
]

_AMOUNT_RE = re.compile(r"(?:CLP|\$|USD|UF)?\s*([-+]?\d[\d\.,]*)", re.IGNORECASE)


def _parse_amount(raw: object) -> float | None:
    if isinstance(raw, (int, float)):
        return float(raw)
    if not isinstance(raw, str):
        return None
    m = _AMOUNT_RE.search(raw)
    if not m:
        return None
    token = m.group(1).strip()
    if not token:
        return None
    # Heuristic: Chilean thousand separator "1.250.000" vs decimal "1250.50"
    if "." in token and "," in token:
        if token.rfind(",") > token.rfind("."):
            token = token.replace(".", "").replace(",", ".")
        else:
            token = token.replace(",", "")
    elif "." in token and re.fullmatch(r"\d{1,3}(?:\.\d{3})+", token):
        token = token.replace(".", "")
    elif "," in token and re.fullmatch(r"\d+(?:,\d{1,2})?", token):
        token = token.replace(",", ".")
    else:
        token = token.replace(",", "")
    try:
        return float(token)
    except ValueError:
        return None


def _base_doc_stmt(
    org_id: uuid.UUID,
    visible_projects: Sequence[uuid.UUID],
    project_id: uuid.UUID | None = None,
    document_ids: Sequence[uuid.UUID] | None = None,
) -> Any:
    stmt = select(Document).where(
        Document.organization_id == org_id,
        Document.deleted_at.is_(None),
    )
    if not visible_projects:
        return stmt.where(Document.id.is_(None))
    if project_id is not None:
        if project_id not in set(visible_projects):
            return stmt.where(Document.id.is_(None))
        stmt = stmt.where(Document.project_id == project_id)
    else:
        stmt = stmt.where(Document.project_id.in_(visible_projects))
    if document_ids is not None:
        if not document_ids:
            return stmt.where(Document.id.is_(None))
        stmt = stmt.where(Document.id.in_(document_ids))
    return stmt


def _doc_pages(db: Session, doc_id: uuid.UUID, limit: int = 40) -> list[DocumentPage]:
    return list(
        db.scalars(
            select(DocumentPage)
            .where(DocumentPage.document_id == doc_id)
            .order_by(DocumentPage.page_number.asc())
            .limit(limit)
        ).all()
    )


def search_documents(
    db: Session,
    org_id: uuid.UUID,
    visible_projects: Sequence[uuid.UUID],
    *,
    query: str = "",
    category: str | None = None,
    project_id: uuid.UUID | None = None,
    document_ids: Sequence[uuid.UUID] | None = None,
    limit: int = 12,
) -> dict[str, Any]:
    stmt = _base_doc_stmt(org_id, visible_projects, project_id=project_id, document_ids=document_ids)
    if category:
        stmt = stmt.where(Document.category == category.strip().lower())
    if query.strip():
        term = f"%{query.strip()}%"
        stmt = stmt.where(Document.filename.ilike(term))
    docs = list(db.scalars(stmt.order_by(Document.created_at.desc()).limit(max(1, min(limit, 30)))).all())
    return {
        "count": len(docs),
        "documents": [
            {
                "document_id": str(d.id),
                "filename": d.filename,
                "category": d.category,
                "pages": d.page_count,
                "project_id": str(d.project_id),
                "created_at": d.created_at.isoformat(),
            }
            for d in docs
        ],
    }


def search_fragments(
    db: Session,
    org_id: uuid.UUID,
    visible_projects: Sequence[uuid.UUID],
    *,
    query: str,
    top_k: int = 6,
    project_id: uuid.UUID | None = None,
    document_ids: Sequence[uuid.UUID] | None = None,
) -> dict[str, Any]:
    if not vector_index.enabled() or not visible_projects or not query.strip():
        return {"fragments": []}
    if project_id is not None and project_id not in set(visible_projects):
        return {"fragments": []}

    allowed_docs: set[str] | None = None
    if document_ids is not None:
        live_rows = db.scalars(
            _base_doc_stmt(org_id, visible_projects, project_id=project_id, document_ids=document_ids)
        ).all()
        allowed_docs = {str(d.id) for d in live_rows}
        if not allowed_docs:
            return {"fragments": []}

    def is_live(document_id: str) -> bool:
        try:
            doc_uuid = uuid.UUID(document_id)
        except ValueError:
            return False
        return (
            db.scalar(
                select(Document.id).where(
                    Document.id == doc_uuid,
                    Document.organization_id == org_id,
                    Document.deleted_at.is_(None),
                    Document.project_id.in_(visible_projects),
                )
            )
            is not None
        )

    hits = retrieve(
        vector_index.get_pipeline(),
        tenant_id=str(org_id),
        question=query,
        top_k=max(1, min(top_k, 12)),
        min_score=0.0,
        is_live=is_live,
        project_id=str(project_id) if project_id is not None else None,
        project_ids=[str(p) for p in visible_projects] if project_id is None else None,
        document_ids=sorted(allowed_docs) if allowed_docs is not None else None,
    )
    safe_hits: list[dict[str, Any]] = []
    for h in hits:
        raw_text = str(h.get("text", ""))
        if has_active_content(raw_text) or detect_prompt_injection(raw_text):
            continue
        clean_text = redact_leaked_secrets(raw_text)
        safe_hits.append(
            {
                "document_id": str(h.get("document_id")),
                "document": str(h.get("source_name") or h.get("document_id")),
                "page": int(h.get("page") or h.get("page_start") or 1),
                "chunk_index": int(h.get("chunk_index") or 0),
                "score": round(float(h.get("score", 0.0)), 4),
                "excerpt": clean_text[:360],
            }
        )
    return {"fragments": safe_hits}


def get_extracted_fields(
    db: Session,
    org_id: uuid.UUID,
    visible_projects: Sequence[uuid.UUID],
    *,
    project_id: uuid.UUID | None = None,
    document_ids: Sequence[uuid.UUID] | None = None,
    limit: int = 30,
    max_documents: int = 15,
) -> dict[str, Any]:
    docs = list(
        db.scalars(
            _base_doc_stmt(org_id, visible_projects, project_id=project_id, document_ids=document_ids)
            .order_by(Document.created_at.desc())
            .limit(max(1, min(max_documents, 200)))
        ).all()
    )
    rows_out: list[dict[str, Any]] = []
    citations: list[dict[str, Any]] = []
    for doc in docs:
        run = db.scalar(
            select(ExtractionRun)
            .where(ExtractionRun.document_id == doc.id, ExtractionRun.organization_id == org_id)
            .order_by(ExtractionRun.created_at.desc())
        )
        if run is None:
            continue
        fields = db.scalars(
            select(ExtractionField)
            .where(ExtractionField.extraction_run_id == run.id)
            .order_by(ExtractionField.name.asc())
        ).all()
        for f in fields:
            val_text = redact_leaked_secrets(str(f.value or ""))
            snippet_text = redact_leaked_secrets(str(f.source_text or ""))
            rows_out.append(
                {
                    "document_id": str(doc.id),
                    "document": doc.filename,
                    "field": f.name,
                    "value": val_text,
                    "page": f.page_number or 1,
                    "manually_verified": f.manually_verified,
                }
            )
            if snippet_text:
                citations.append(
                    {
                        "document_id": str(doc.id),
                        "document": doc.filename,
                        "page": f.page_number or 1,
                        "chunk_index": 0,
                        "score": float(f.confidence or 0.0),
                        "excerpt": snippet_text[:300],
                    }
                )
            if len(rows_out) >= limit:
                break
        if len(rows_out) >= limit:
            break
    return {"fields": rows_out, "citations": citations}


def compare_documents_tool(
    db: Session,
    org_id: uuid.UUID,
    user: User | ApiPrincipal,
    visible_projects: Sequence[uuid.UUID],
    *,
    document_ids: Sequence[uuid.UUID] | None = None,
    project_id: uuid.UUID | None = None,
    topic: str = "",
) -> dict[str, Any]:
    stmt = _base_doc_stmt(org_id, visible_projects, project_id=project_id, document_ids=document_ids)
    docs = list(db.scalars(stmt.order_by(Document.created_at.desc()).limit(5)).all())
    if len(docs) < 2:
        return {"compared": 0, "differences": [], "conflicts": [], "citations": []}

    bundle: list[dict[str, Any]] = []
    for doc in docs:
        require_document(db, org_id, user, doc.id)
        pages = [p.text or "" for p in _doc_pages(db, doc.id, limit=25)]
        run = db.scalar(
            select(ExtractionRun)
            .where(ExtractionRun.document_id == doc.id, ExtractionRun.organization_id == org_id)
            .order_by(ExtractionRun.created_at.desc())
        )
        f_list: list[dict[str, Any]] = []
        if run is not None:
            for f in db.scalars(select(ExtractionField).where(ExtractionField.extraction_run_id == run.id)).all():
                f_list.append(
                    {
                        "name": f.name,
                        "value": f.value,
                        "page": f.page_number,
                        "snippet": f.source_text,
                    }
                )
        bundle.append(
            {
                "document_id": str(doc.id),
                "filename": doc.filename,
                "pages": pages,
                "fields": f_list,
            }
        )
    report = intelligence.compare_documents(bundle, topic=topic)
    diffs = [fc for fc in report["field_comparisons"] if fc["status"] != "identical"]
    citations: list[dict[str, Any]] = []
    for fc in diffs[:6]:
        for v in fc["values"]:
            if v.get("snippet"):
                citations.append(
                    {
                        "document_id": v["document_id"],
                        "document": v["filename"],
                        "page": v.get("page") or 1,
                        "chunk_index": 0,
                        "score": 0.9,
                        "excerpt": str(v["snippet"])[:280],
                    }
                )
    return {
        "compared": len(docs),
        "summary": report["summary"],
        "differences": diffs[:12],
        "conflicts": report["conflicts"],
        "citations": citations[:8],
    }


def aggregate_amounts(
    db: Session,
    org_id: uuid.UUID,
    visible_projects: Sequence[uuid.UUID],
    *,
    category: str | None = None,
    project_id: uuid.UUID | None = None,
    document_ids: Sequence[uuid.UUID] | None = None,
) -> dict[str, Any]:
    stmt = _base_doc_stmt(org_id, visible_projects, project_id=project_id, document_ids=document_ids)
    if category:
        stmt = stmt.where(Document.category == category.strip().lower())
    docs = list(db.scalars(stmt.order_by(Document.created_at.desc()).limit(30)).all())

    entries: list[dict[str, Any]] = []
    citations: list[dict[str, Any]] = []
    iva_total = 0.0
    iva_count = 0
    grand_total = 0.0

    amount_keys = {"total_amount", "monto_total", "total", "amount", "importe", "monto"}
    tax_keys = {"iva", "tax", "impuesto", "vat"}

    for doc in docs:
        run = db.scalar(
            select(ExtractionRun)
            .where(ExtractionRun.document_id == doc.id, ExtractionRun.organization_id == org_id)
            .order_by(ExtractionRun.created_at.desc())
        )
        matched_doc_amount: float | None = None
        matched_field = ""
        matched_page = 1
        matched_snippet = ""

        if run is not None:
            fields = db.scalars(select(ExtractionField).where(ExtractionField.extraction_run_id == run.id)).all()
            for f in fields:
                fname = f.name.lower()
                num = _parse_amount(f.value)
                if num is None:
                    continue
                if any(k in fname for k in tax_keys):
                    iva_total += num
                    iva_count += 1
                    citations.append(
                        {
                            "document_id": str(doc.id),
                            "document": doc.filename,
                            "page": f.page_number or 1,
                            "chunk_index": 0,
                            "score": float(f.confidence or 0.8),
                            "excerpt": str(f.source_text or f"{f.name}: {f.value}")[:280],
                        }
                    )
                elif matched_doc_amount is None and any(k in fname for k in amount_keys):
                    matched_doc_amount = num
                    matched_field = f.name
                    matched_page = f.page_number or 1
                    matched_snippet = str(f.source_text or f"{f.name}: {f.value}")

        if matched_doc_amount is None:
            pages = _doc_pages(db, doc.id, limit=15)
            ents = intelligence.extract_entities([p.text or "" for p in pages], limit_per_kind=10)
            for item in ents.get("amounts", []):
                parsed = _parse_amount(item.get("value"))
                if parsed is not None:
                    matched_doc_amount = parsed
                    matched_field = "monto_detectado"
                    matched_page = int(item.get("page") or 1)
                    matched_snippet = str(item.get("snippet") or item.get("value") or "")
                    break

        if matched_doc_amount is not None:
            grand_total += matched_doc_amount
            entries.append(
                {
                    "document_id": str(doc.id),
                    "document": doc.filename,
                    "field": matched_field,
                    "amount": round(matched_doc_amount, 2),
                    "page": matched_page,
                }
            )
            if matched_snippet:
                citations.append(
                    {
                        "document_id": str(doc.id),
                        "document": doc.filename,
                        "page": matched_page,
                        "chunk_index": 0,
                        "score": 0.85,
                        "excerpt": matched_snippet[:280],
                    }
                )

    return {
        "documents_evaluated": len(docs),
        "documents_with_amounts": len(entries),
        "sum_amounts": round(grand_total, 2),
        "iva_count": iva_count,
        "sum_iva": round(iva_total, 2),
        "entries": entries[:15],
        "citations": citations[:10],
    }


def extract_dates_and_deadlines(
    db: Session,
    org_id: uuid.UUID,
    visible_projects: Sequence[uuid.UUID],
    *,
    project_id: uuid.UUID | None = None,
    document_ids: Sequence[uuid.UUID] | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    docs = list(
        db.scalars(
            _base_doc_stmt(org_id, visible_projects, project_id=project_id, document_ids=document_ids)
            .order_by(Document.created_at.desc())
            .limit(20)
        ).all()
    )
    items: list[dict[str, Any]] = []
    citations: list[dict[str, Any]] = []
    for doc in docs:
        pages = _doc_pages(db, doc.id, limit=20)
        ents = intelligence.extract_entities([p.text or "" for p in pages], limit_per_kind=10)
        for d_item in ents.get("dates", []):
            val = str(d_item.get("value", ""))
            page_no = int(d_item.get("page") or 1)
            snippet = str(d_item.get("snippet") or val)
            items.append(
                {
                    "document_id": str(doc.id),
                    "document": doc.filename,
                    "date": val,
                    "page": page_no,
                }
            )
            citations.append(
                {
                    "document_id": str(doc.id),
                    "document": doc.filename,
                    "page": page_no,
                    "chunk_index": 0,
                    "score": 0.85,
                    "excerpt": snippet[:280],
                }
            )
            if len(items) >= limit:
                break
        if len(items) >= limit:
            break
    return {"dates": items, "citations": citations[:10]}


def dated_entries(
    db: Session,
    org_id: uuid.UUID,
    visible_projects: Sequence[uuid.UUID],
    *,
    project_id: uuid.UUID | None = None,
    document_ids: Sequence[uuid.UUID] | None = None,
    limit: int = 20,
    max_documents: int = 20,
    per_document: int = 10,
) -> list[dict[str, Any]]:
    """Dates written in the documents, each with its type, page and the literal text around it.

    The type (vencimiento, pago, firma, ...) comes only from words next to the date in that same
    text (``app.timeline.type_from_context``); nothing is inferred beyond the fragment. ``iso_date``
    is the calendar date when the written date is complete (``app.timeline.parse_date``), else None.
    Sorted by date, the dates that could not be read as a calendar date last."""
    docs = list(
        db.scalars(
            _base_doc_stmt(org_id, visible_projects, project_id=project_id, document_ids=document_ids)
            .order_by(Document.created_at.desc())
            .limit(max_documents)
        ).all()
    )
    items: list[dict[str, Any]] = []
    for doc in docs:
        pages = _doc_pages(db, doc.id, limit=20)
        ents = intelligence.extract_entities([p.text or "" for p in pages], limit_per_kind=per_document)
        for d_item in ents.get("dates", []):
            value = str(d_item.get("value", ""))
            snippet = str(d_item.get("snippet") or value)
            when = timeline.parse_date(value)
            kind = "otro"
            # The snippet is centred on the date: take the occurrence nearest its middle.
            starts = [m.start() for m in re.finditer(re.escape(value), snippet)]
            if starts:
                at = min(starts, key=lambda st: abs(st + len(value) // 2 - len(snippet) // 2))
                kind = timeline.type_from_context(snippet, at, at + len(value))
            items.append(
                {
                    "document_id": str(doc.id),
                    "document": doc.filename,
                    "date": value,
                    "iso_date": when.isoformat() if when else None,
                    "type": kind,
                    "type_label": timeline.EVENT_TYPES.get(kind, timeline.EVENT_TYPES["otro"]),
                    "page": int(d_item.get("page") or 1),
                    "excerpt": snippet[:280],
                }
            )
            if len(items) >= limit:
                break
        if len(items) >= limit:
            break
    items.sort(key=lambda i: (i["iso_date"] is None, i["iso_date"] or "", i["document"], i["page"]))
    return items


def identify_entities_tool(
    db: Session,
    org_id: uuid.UUID,
    visible_projects: Sequence[uuid.UUID],
    *,
    project_id: uuid.UUID | None = None,
    document_ids: Sequence[uuid.UUID] | None = None,
) -> dict[str, Any]:
    docs = list(
        db.scalars(
            _base_doc_stmt(org_id, visible_projects, project_id=project_id, document_ids=document_ids)
            .order_by(Document.created_at.desc())
            .limit(10)
        ).all()
    )
    tax_ids: list[dict[str, Any]] = []
    citations: list[dict[str, Any]] = []
    for doc in docs:
        pages = _doc_pages(db, doc.id, limit=20)
        ents = intelligence.extract_entities([p.text or "" for p in pages], limit_per_kind=10)
        for tid in ents.get("tax_ids", []):
            val = str(tid.get("value", ""))
            pno = int(tid.get("page") or 1)
            tax_ids.append({"document_id": str(doc.id), "document": doc.filename, "value": val, "page": pno})
            citations.append(
                {
                    "document_id": str(doc.id),
                    "document": doc.filename,
                    "page": pno,
                    "chunk_index": 0,
                    "score": 0.85,
                    "excerpt": str(tid.get("snippet") or val)[:280],
                }
            )
    return {"tax_ids": tax_ids[:20], "citations": citations[:8]}


def summarize_documents_tool(
    db: Session,
    org_id: uuid.UUID,
    visible_projects: Sequence[uuid.UUID],
    *,
    project_id: uuid.UUID | None = None,
    document_ids: Sequence[uuid.UUID] | None = None,
    max_sentences: int = 5,
) -> dict[str, Any]:
    docs = list(
        db.scalars(
            _base_doc_stmt(org_id, visible_projects, project_id=project_id, document_ids=document_ids)
            .order_by(Document.created_at.desc())
            .limit(8)
        ).all()
    )
    bundle = [(str(d.id), d.filename, [p.text or "" for p in _doc_pages(db, d.id, limit=20)]) for d in docs]
    if not bundle or not any(any(p.strip() for p in pages) for _, _, pages in bundle):
        return {"summary": "", "citations": []}
    res = intelligence.summarize_documents(bundle, max_sentences=max_sentences)
    citations = [
        {
            "document_id": str(d.id),
            "document": d.filename,
            "page": 1,
            "chunk_index": 0,
            "score": 0.8,
            "excerpt": next((p[:260] for p in pages if p.strip()), ""),
        }
        for d, (_, _, pages) in zip(docs, bundle, strict=False)
        if any(p.strip() for p in pages)
    ]
    return {"summary": res.get("summary", ""), "citations": citations[:5]}


def get_processing_status(
    db: Session,
    org_id: uuid.UUID,
    visible_projects: Sequence[uuid.UUID],
    *,
    project_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    docs_stmt = _base_doc_stmt(org_id, visible_projects, project_id=project_id)
    docs = list(db.scalars(docs_stmt).all())
    doc_ids = [d.id for d in docs]
    counts: dict[str, int] = {
        "total_documents": len(docs),
        "completed": 0,
        "queued_or_processing": 0,
        "failed": 0,
        "requires_review": 0,
    }
    if not doc_ids:
        return counts

    latest_sub = (
        select(
            ProcessingJob.document_id,
            func.max(ProcessingJob.created_at).label("latest_at"),
        )
        .where(ProcessingJob.document_id.in_(doc_ids))
        .group_by(ProcessingJob.document_id)
        .subquery()
    )
    jobs = db.scalars(
        select(ProcessingJob).join(
            latest_sub,
            (ProcessingJob.document_id == latest_sub.c.document_id)
            & (ProcessingJob.created_at == latest_sub.c.latest_at),
        )
    ).all()
    for j in jobs:
        if j.status == JobStatus.completed:
            counts["completed"] += 1
        elif j.status == JobStatus.failed:
            counts["failed"] += 1
        elif j.status != JobStatus.cancelled:
            counts["queued_or_processing"] += 1

    review_docs = db.scalar(
        select(func.count(func.distinct(ExtractionRun.document_id))).where(
            ExtractionRun.organization_id == org_id,
            ExtractionRun.document_id.in_(doc_ids),
            ExtractionRun.requires_review.is_(True),
            ExtractionRun.reviewed_at.is_(None),
        )
    )
    counts["requires_review"] = int(review_docs or 0)
    return counts


def request_sensitive_action(
    db: Session,
    org_id: uuid.UUID,
    user: User | ApiPrincipal,
    *,
    conversation_id: uuid.UUID | None,
    tool_name: str,
    arguments: dict[str, Any],
    summary: str,
) -> AgentPendingAction:
    if not isinstance(user, User):
        raise HTTPException(403, "SESSION_USER_REQUIRED")
    if tool_name not in SENSITIVE_TOOLS:
        raise HTTPException(422, "UNSUPPORTED_SENSITIVE_TOOL")

    if tool_name == "delete_document":
        raw_doc_id = str(arguments.get("document_id") or "")
        try:
            doc_uuid = uuid.UUID(raw_doc_id)
        except ValueError:
            raise HTTPException(422, "DOCUMENT_ID_REQUIRED") from None
        member = membership(org_id, user, db, Role.member)
        doc = require_document(db, org_id, user, doc_uuid, write=True)
        if doc.protected and (member is None or member.role not in (Role.owner, Role.admin)):
            raise HTTPException(403, "FORBIDDEN")

    pending = AgentPendingAction(
        organization_id=org_id,
        user_id=user.id,
        conversation_id=conversation_id,
        tool_name=tool_name,
        arguments_json=arguments,
        summary=summary[:500],
        status="pending",
        expires_at=utcnow() + timedelta(minutes=15),
    )
    db.add(pending)
    db.flush()
    audit(db, "assistant.action.proposed", "agent_pending_action", str(pending.id), user, org_id)
    return pending
