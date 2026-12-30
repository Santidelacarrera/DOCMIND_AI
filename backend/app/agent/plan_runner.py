"""Plans of the autonomous agent (DocuMind 2.0, M8): storage, step-by-step execution, progress,
cancellation, resumption and the Excel download.

Storage (no migration): a plan is one ``agent_pending_actions`` row with ``tool_name="agent_plan"``,
owned by its person and organization (RLS tenant table). ``status`` is the authority on the plan's
life cycle; ``arguments_json`` holds the steps and their results. The order and every step result are
AES-GCM sealed with the organization's conversation key when one is configured (as conversation
turns are), bound to the plan id and the step position.

Execution: every step re-checks membership, the projects the person may see now, the query quota and
the AI budget, and records its own usage and cost. A step's result, its status and its usage are
written in ONE transaction, guarded by a conditional update on ``status = "running:<token>"``: a
crash before that commit leaves no trace (the step runs again on resumption), a crash after it never
runs the step twice, and a worker whose lease was taken over (or a cancelled plan) cannot write.

A sensitive step (``delete_document``) only creates an ``AgentPendingAction`` -- in the same
transaction that records its id on the step -- and stops the plan until the person confirms it
through ``POST /assistant/confirm/{id}``. Nothing a document or a tool returns can change the steps:
results are stored as data and never read back as instructions.
"""

from __future__ import annotations

import base64
import copy
import json
import logging
import re
import secrets
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from app import conversations, plans, vector_index
from app.agent import cost, planner, tools
from app.agent.excel import build_xlsx
from app.api_support import audit
from app.core import settings
from app.db import SessionLocal, SystemSessionLocal
from app.models import AgentPendingAction, Document, OrganizationMember, User, as_aware_utc, utcnow
from app.project_access import accessible_project_ids, require_project
from app.security import membership

logger = logging.getLogger("docmind.agent.plans")

PLAN_TOOL = "agent_plan"
PROPOSED = "proposed"
QUEUED = "queued"
RUNNING = "running"
AWAITING = "awaiting_confirmation"
COMPLETED = "completed"
CANCELLED = "cancelled"
FAILED = "failed"
REJECTED = "rejected"
TERMINAL = frozenset({COMPLETED, CANCELLED, FAILED, REJECTED})

# A plan runs in the background (Celery) when it is long or covers many documents.
ASYNC_STEP_THRESHOLD = 3
ASYNC_DOCUMENT_THRESHOLD = 25
ACTIVE_STATUSES = (QUEUED, AWAITING)  # plus any "running:<token>"
MAX_TABLE_ROWS = 50
MAX_EXCEL_ROWS = 1000
MAX_SCOPE_DOCUMENTS = 50
_SEAL_ROLE = "agent_plan"


def public_status(raw: str) -> str:
    return RUNNING if raw.startswith(RUNNING + ":") else raw


def _now_iso() -> str:
    return utcnow().isoformat()


# ------------------------------------------------------------------------------------------- sealing
def _seal(org_id: uuid.UUID, plan_id: uuid.UUID, seq: int, value: Any) -> dict[str, Any]:
    if conversations.enabled():
        blob = conversations.seal(org_id, plan_id, seq, _SEAL_ROLE, {"v": value})
        return {"sealed": base64.b64encode(blob).decode("ascii")}
    return {"plain": value}


def _open(org_id: uuid.UUID, plan_id: uuid.UUID, seq: int, box: Any) -> Any:
    if not isinstance(box, dict):
        return None
    if "sealed" in box:
        try:
            data = conversations.open_turn(org_id, plan_id, seq, _SEAL_ROLE, base64.b64decode(box["sealed"]))
        except (conversations.ConversationIntegrityError, ValueError):
            logger.warning("agent plan payload could not be opened", extra={"plan_id": str(plan_id)})
            return None
        return data.get("v")
    return box.get("plain")


# ------------------------------------------------------------------------------------- persistence
def _load(db: Session, org_id: uuid.UUID, plan_id: uuid.UUID, user_id: uuid.UUID | None = None) -> AgentPendingAction | None:
    stmt = select(AgentPendingAction).where(
        AgentPendingAction.id == plan_id,
        AgentPendingAction.organization_id == org_id,
        AgentPendingAction.tool_name == PLAN_TOOL,
    )
    if user_id is not None:
        stmt = stmt.where(AgentPendingAction.user_id == user_id)
    return db.scalar(stmt.execution_options(populate_existing=True))


def load_plan(db: Session, org_id: uuid.UUID, user: User, plan_id: uuid.UUID) -> AgentPendingAction:
    """The person's own plan in this organization; anyone else's (an admin's included) is a 404."""
    plan = _load(db, org_id, plan_id, user.id)
    if plan is None:
        raise HTTPException(404, "PLAN_NOT_FOUND")
    return plan


def _state(plan: AgentPendingAction) -> dict[str, Any]:
    return copy.deepcopy(dict(plan.arguments_json or {}))


def _transition(db: Session, plan_id: uuid.UUID, expected: str, new_status: str, state: dict[str, Any] | None) -> bool:
    """Compare-and-set on the plan's status (the lease); writes the state only when it wins."""
    values: dict[str, Any] = {"status": new_status}
    if state is not None:
        state["updated_at"] = _now_iso()
        values["arguments_json"] = state
    if new_status in TERMINAL:
        values["resolved_at"] = utcnow()
    result = db.execute(
        update(AgentPendingAction)
        .where(
            AgentPendingAction.id == plan_id,
            AgentPendingAction.status == expected,
            AgentPendingAction.tool_name == PLAN_TOOL,
        )
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    return int(getattr(result, "rowcount", 0) or 0) == 1


# --------------------------------------------------------------------------------------------- scope
def _scope_documents(
    db: Session, org_id: uuid.UUID, visible: list[uuid.UUID], project_id: uuid.UUID | None, ids: list[uuid.UUID]
) -> list[uuid.UUID]:
    if not ids or not visible:
        return []
    stmt = select(Document.id).where(
        Document.id.in_(ids),
        Document.organization_id == org_id,
        Document.deleted_at.is_(None),
        Document.project_id.in_(visible),
    )
    if project_id is not None:
        stmt = stmt.where(Document.project_id == project_id)
    found = set(db.scalars(stmt).all())
    return [i for i in ids if i in found]


def _count_scope(db: Session, org_id: uuid.UUID, visible: list[uuid.UUID], project_id: uuid.UUID | None) -> int:
    if not visible:
        return 0
    stmt = select(func.count(Document.id)).where(
        Document.organization_id == org_id,
        Document.deleted_at.is_(None),
        Document.project_id.in_([project_id] if project_id is not None else visible),
    )
    return int(db.scalar(stmt) or 0)


def _visible_live(db: Session, org_id: uuid.UUID, user: User, ids: set[str]) -> set[str]:
    """Which of these document ids the person may still see (live, in a visible project)."""
    uuids: list[uuid.UUID] = []
    for raw in ids:
        try:
            uuids.append(uuid.UUID(raw))
        except ValueError:
            continue
    visible = accessible_project_ids(db, org_id, user)
    if not uuids or not visible:
        return set()
    found = db.scalars(
        select(Document.id).where(
            Document.id.in_(uuids),
            Document.organization_id == org_id,
            Document.deleted_at.is_(None),
            Document.project_id.in_(visible),
        )
    ).all()
    return {str(d) for d in found}


# ------------------------------------------------------------------------------------------ creation
def _check_plan_feature(db: Session, org_id: uuid.UUID, tool: str) -> None:
    if feature := tools.TOOL_FEATURES.get(tool):
        plans.require_feature(db, org_id, feature)


def create_plan(
    db: Session,
    org_id: uuid.UUID,
    user: User,
    *,
    order: str,
    project_id: uuid.UUID | None,
    document_ids: list[uuid.UUID] | None,
    steps: list[dict[str, Any]] | None,
) -> AgentPendingAction:
    visible = accessible_project_ids(db, org_id, user)
    if project_id is not None:
        require_project(db, org_id, user, project_id)
    scope_ids: list[uuid.UUID] | None = None
    if document_ids:
        wanted = list(dict.fromkeys(document_ids))
        if len(wanted) > MAX_SCOPE_DOCUMENTS:
            raise HTTPException(422, "PLAN_TOO_MANY_DOCUMENTS")
        scope_ids = _scope_documents(db, org_id, visible, project_id, wanted)
        if len(scope_ids) != len(wanted):
            raise HTTPException(404, "DOCUMENT_NOT_FOUND")
    plans.check_query_quota(db, org_id)
    cost.enforce_ai_budget(db, org_id)

    cfg = settings()
    provider = cfg.llm_provider or "mock"
    if steps is not None:
        proposal = planner.ProposedPlan(planner.validate_steps(steps, scope_ids), "manual")
    else:
        proposal = planner.propose(order, scope_ids, provider)
    if proposal.planner == "llm":
        model = cfg.gemini_model if provider in ("gemini", "vertex") else (cfg.openai_model if provider == "openai" else provider)
        cost.record_ai_usage(
            db, org_id=org_id, user_id=user.id, provider=provider, model=model, operation="agent_plan",
            prompt_tokens=proposal.prompt_tokens, completion_tokens=proposal.completion_tokens,
        )
        plans.record_query_usage(db, org_id, tokens=proposal.prompt_tokens + proposal.completion_tokens)
    try:
        for step in proposal.steps:
            _check_plan_feature(db, org_id, step.tool)
    except plans.PlanFeatureNotIncluded:
        db.commit()  # the model was already paid for: its usage counts even though the order is refused
        raise

    plan_id = uuid.uuid4()
    state: dict[str, Any] = {
        "version": 1,
        "order": _seal(org_id, plan_id, 0, order),
        "project_id": str(project_id) if project_id else None,
        "document_ids": [str(d) for d in scope_ids] if scope_ids is not None else None,
        "planner": proposal.planner,
        "warnings": proposal.warnings,
        "mode": None,
        "current_step": 0,
        "error": None,
        "recoveries": 0,
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
        "steps": [
            {"index": i, "tool": s.tool, "arguments": s.arguments, "status": "pending", "result": None,
             "pending_action_id": None, "error": None, "finished_at": None}
            for i, s in enumerate(proposal.steps)
        ],
    }
    plan = AgentPendingAction(
        id=plan_id,
        organization_id=org_id,
        user_id=user.id,
        conversation_id=None,
        tool_name=PLAN_TOOL,
        arguments_json=state,
        summary=f"Plan del agente ({len(proposal.steps)} pasos)",
        status=PROPOSED,
        expires_at=utcnow() + timedelta(days=cfg.plan_retention_days),
    )
    db.add(plan)
    audit(db, "assistant.plan.created", "agent_plan", str(plan_id), user, org_id)
    db.commit()
    return plan


# ------------------------------------------------------------------------------------------ dispatch
def _should_run_async(db: Session, org_id: uuid.UUID, user: User, state: dict[str, Any]) -> bool:
    remaining = sum(1 for s in state["steps"] if s["status"] != "done")
    if remaining > ASYNC_STEP_THRESHOLD:
        return True
    if state.get("document_ids") is not None:
        return len(state["document_ids"]) > ASYNC_DOCUMENT_THRESHOLD
    visible = accessible_project_ids(db, org_id, user)
    project = uuid.UUID(state["project_id"]) if state.get("project_id") else None
    return _count_scope(db, org_id, visible, project) > ASYNC_DOCUMENT_THRESHOLD


def _enqueue(org_id: uuid.UUID, plan_id: uuid.UUID) -> None:
    from app import worker

    try:
        worker.run_agent_plan.delay(str(org_id), str(plan_id))
    except Exception:
        # The plan stays QUEUED; recover_stuck_plans re-enqueues it.
        logger.warning("could not enqueue agent plan", extra={"plan_id": str(plan_id)})


def _dispatch(
    db: Session, org_id: uuid.UUID, user: User, plan_id: uuid.UUID, expected: str, state: dict[str, Any]
) -> None:
    if _should_run_async(db, org_id, user, state):
        state["mode"] = "async"
        state["enqueued_at"] = _now_iso()
        if not _transition(db, plan_id, expected, QUEUED, state):
            db.rollback()
            raise HTTPException(409, "PLAN_NOT_RUNNABLE")
        db.commit()
        _enqueue(org_id, plan_id)
        return
    token = secrets.token_hex(4)
    state["mode"] = "sync"
    state["heartbeat_at"] = _now_iso()
    if not _transition(db, plan_id, expected, f"{RUNNING}:{token}", state):
        db.rollback()
        raise HTTPException(409, "PLAN_NOT_RUNNABLE")
    db.commit()
    execute(db, org_id, plan_id, token)


def _active_filter() -> Any:
    return or_(AgentPendingAction.status.in_(ACTIVE_STATUSES), AgentPendingAction.status.like(f"{RUNNING}:%"))


def count_active(db: Session, org_id: uuid.UUID, user_id: uuid.UUID) -> int:
    """Plans of this person in this organization that are queued, running or waiting for a confirmation."""
    return int(
        db.scalar(
            select(func.count(AgentPendingAction.id)).where(
                AgentPendingAction.organization_id == org_id,
                AgentPendingAction.user_id == user_id,
                AgentPendingAction.tool_name == PLAN_TOOL,
                _active_filter(),
            )
        )
        or 0
    )


def _enforce_active_limit(db: Session, org_id: uuid.UUID, user: User) -> None:
    """At most AGENT_MAX_ACTIVE_PLANS plans in progress per person and organization (429 PLAN_ACTIVE_LIMIT).

    The person's membership row is locked first (PostgreSQL), so two simultaneous starts cannot both
    pass the count; the lock lasts until the start commits its status change."""
    db.execute(
        select(OrganizationMember.user_id)
        .where(OrganizationMember.organization_id == org_id, OrganizationMember.user_id == user.id)
        .with_for_update()
    )
    if count_active(db, org_id, user.id) >= settings().agent_max_active_plans:
        db.rollback()
        raise HTTPException(429, "PLAN_ACTIVE_LIMIT")


def start_plan(db: Session, org_id: uuid.UUID, user: User, plan: AgentPendingAction) -> None:
    if plan.status != PROPOSED:
        raise HTTPException(409, "PLAN_NOT_RUNNABLE")
    _enforce_active_limit(db, org_id, user)
    audit(db, "assistant.plan.started", "agent_plan", str(plan.id), user, org_id)
    _dispatch(db, org_id, user, plan.id, PROPOSED, _state(plan))


def cancel_plan(db: Session, org_id: uuid.UUID, user: User, plan: AgentPendingAction) -> None:
    raw = plan.status
    if public_status(raw) in TERMINAL:
        raise HTTPException(409, "PLAN_ALREADY_FINISHED")
    # Only the status changes: a running worker's next conditional write fails and it stops.
    if not _transition(db, plan.id, raw, CANCELLED, None):
        db.rollback()
        raise HTTPException(409, "PLAN_STATE_CHANGED")
    for step in (plan.arguments_json or {}).get("steps", []):
        action_id = step.get("pending_action_id")
        if not action_id:
            continue
        action = db.scalar(
            select(AgentPendingAction).where(
                AgentPendingAction.id == uuid.UUID(action_id),
                AgentPendingAction.organization_id == org_id,
                AgentPendingAction.status == "pending",
            )
        )
        if action is not None:
            action.status = "cancelled"
            action.resolved_at = utcnow()
    audit(db, "assistant.plan.cancelled", "agent_plan", str(plan.id), user, org_id)
    db.commit()


# ------------------------------------------------------------------------------------------ executors
@dataclass
class _Ctx:
    db: Session
    org_id: uuid.UUID
    user: User
    visible: list[uuid.UUID]
    project_id: uuid.UUID | None
    document_ids: list[uuid.UUID] | None
    order: str


@dataclass
class StepOutput:
    summary: str
    table: dict[str, Any] | None = None
    citations: list[dict[str, Any]] = field(default_factory=list)
    document_ids: list[str] = field(default_factory=list)
    data: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return _without_surrogates(
            {
                "summary": self.summary,
                "table": self.table,
                "citations": self.citations[:10],
                "document_ids": sorted(set(self.document_ids)),
                "data": self.data,
            }
        )


_SURROGATE = re.compile("[\ud800-\udfff]")


def _without_surrogates(value: Any) -> Any:
    """A step result without lone surrogates: they cannot be encoded as UTF-8, so a document value
    holding one would make sealing (or the JSON column) fail and stop the plan."""
    if isinstance(value, str):
        return _SURROGATE.sub("", value)
    if isinstance(value, dict):
        return {k: _without_surrogates(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_without_surrogates(v) for v in value]
    return value


def _table(title: str, columns: list[str], rows: list[list[Any]]) -> dict[str, Any]:
    return {
        "title": title,
        "columns": columns,
        "rows": [[str(c) for c in r] for r in rows[:MAX_TABLE_ROWS]],
        "total_rows": len(rows),
    }


def _ids(items: list[dict[str, Any]], key: str = "document_id") -> list[str]:
    return [str(i[key]) for i in items if i.get(key)]


def _ex_search_documents(ctx: _Ctx, args: dict[str, Any]) -> StepOutput:
    res = tools.search_documents(
        ctx.db, ctx.org_id, ctx.visible, query=args.get("query", ""), category=args.get("category"),
        project_id=ctx.project_id, document_ids=ctx.document_ids, limit=30,
    )
    docs = res["documents"]
    rows = [[d["filename"], d["category"] or "", d["pages"] or "", d["created_at"][:10]] for d in docs]
    return StepOutput(
        f"{res['count']} documento(s) encontrados.",
        _table("Documentos", ["Documento", "Categoría", "Páginas", "Creado"], rows),
        document_ids=_ids(docs),
    )


def _ex_search_fragments(ctx: _Ctx, args: dict[str, Any]) -> StepOutput:
    if not vector_index.enabled():
        return StepOutput("La búsqueda en el contenido no está disponible: el índice vectorial está desactivado.")
    res = tools.search_fragments(
        ctx.db, ctx.org_id, ctx.visible, query=args.get("query") or ctx.order, top_k=int(args.get("top_k", 6)),
        project_id=ctx.project_id, document_ids=ctx.document_ids,
    )
    frags = res["fragments"]
    rows = [[f["document"], f["page"], f["score"], f["excerpt"][:240]] for f in frags]
    return StepOutput(
        f"{len(frags)} fragmento(s) relevantes.",
        _table("Fragmentos", ["Documento", "Página", "Puntaje", "Fragmento"], rows),
        frags,
        _ids(frags),
    )


def _field_rows(ctx: _Ctx, limit: int, max_documents: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    res = tools.get_extracted_fields(
        ctx.db, ctx.org_id, ctx.visible, project_id=ctx.project_id, document_ids=ctx.document_ids,
        limit=limit, max_documents=max_documents,
    )
    return res["fields"], res["citations"]


def _ex_get_extracted_fields(ctx: _Ctx, args: dict[str, Any]) -> StepOutput:
    fields, citations = _field_rows(ctx, int(args.get("limit", 50)), 15)
    rows = [[f["document"], f["field"], f["value"], f["page"], "sí" if f["manually_verified"] else "no"] for f in fields]
    return StepOutput(
        f"{len(fields)} campo(s) extraídos.",
        _table("Campos extraídos", ["Documento", "Campo", "Valor", "Página", "Verificado"], rows),
        citations,
        _ids(fields),
    )


def _ex_compare_documents(ctx: _Ctx, args: dict[str, Any]) -> StepOutput:
    res = tools.compare_documents_tool(
        ctx.db, ctx.org_id, ctx.user, ctx.visible, document_ids=ctx.document_ids,
        project_id=ctx.project_id, topic=args.get("topic", ""),
    )
    if res["compared"] < 2:
        return StepOutput("Se necesitan al menos 2 documentos en el alcance para comparar.")
    rows: list[list[Any]] = []
    doc_ids: list[str] = []
    for diff in res["differences"]:
        values = diff.get("values", [])
        doc_ids.extend(_ids(values))
        rows.append([diff["field"], diff["status"], "; ".join(f"{v['filename']}: {v['value']}" for v in values)[:300]])
    doc_ids.extend(_ids(res["citations"]))
    return StepOutput(
        f"Se compararon {res['compared']} documento(s): {len(res['differences'])} campo(s) con diferencias.",
        _table("Comparación", ["Campo", "Estado", "Valores"], rows),
        res["citations"],
        doc_ids,
    )


def _ex_aggregate_amounts(ctx: _Ctx, args: dict[str, Any]) -> StepOutput:
    res = tools.aggregate_amounts(
        ctx.db, ctx.org_id, ctx.visible, category=args.get("category"), project_id=ctx.project_id,
        document_ids=ctx.document_ids,
    )
    rows = [[e["document"], e["field"], f"{e['amount']:,.2f}", e["page"]] for e in res["entries"]]
    return StepOutput(
        f"Montos en {res['documents_with_amounts']} documento(s); suma {res['sum_amounts']:,.2f}"
        + (f" (IVA {res['sum_iva']:,.2f})." if res["iva_count"] else "."),
        _table("Montos", ["Documento", "Campo", "Monto", "Página"], rows),
        res["citations"],
        _ids(res["entries"]) + _ids(res["citations"]),
    )


def _date_rows(ctx: _Ctx, limit: int, max_documents: int) -> list[dict[str, Any]]:
    return tools.dated_entries(
        ctx.db, ctx.org_id, ctx.visible, project_id=ctx.project_id, document_ids=ctx.document_ids,
        limit=limit, max_documents=max_documents,
        per_document=50 if limit > 50 else 10,
    )


def _date_citation(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "document_id": item["document_id"], "document": item["document"], "page": item["page"],
        "chunk_index": 0, "score": 0.85, "excerpt": item["excerpt"],
    }


def _ex_extract_dates(ctx: _Ctx, args: dict[str, Any]) -> StepOutput:
    items = _date_rows(ctx, int(args.get("limit", 20)), 20)
    rows = [[d["document"], d["iso_date"] or d["date"], d["type_label"], d["page"]] for d in items]
    return StepOutput(
        f"{len(items)} fecha(s) detectadas.",
        _table("Fechas y vencimientos", ["Documento", "Fecha", "Tipo", "Página"], rows),
        [_date_citation(d) for d in items],
        _ids(items),
    )


def _ex_identify_entities(ctx: _Ctx, args: dict[str, Any]) -> StepOutput:
    res = tools.identify_entities_tool(
        ctx.db, ctx.org_id, ctx.visible, project_id=ctx.project_id, document_ids=ctx.document_ids
    )
    rows = [[t["document"], t["value"], t["page"]] for t in res["tax_ids"]]
    return StepOutput(
        f"{len(res['tax_ids'])} identificador(es) detectados.",
        _table("RUT e identificadores", ["Documento", "Valor", "Página"], rows),
        res["citations"],
        _ids(res["tax_ids"]) + _ids(res["citations"]),
    )


def _ex_summarize(ctx: _Ctx, args: dict[str, Any]) -> StepOutput:
    res = tools.summarize_documents_tool(
        ctx.db, ctx.org_id, ctx.visible, project_id=ctx.project_id, document_ids=ctx.document_ids,
        max_sentences=int(args.get("max_sentences", 5)),
    )
    if not res["summary"]:
        return StepOutput("No hay texto procesado para resumir en el alcance.")
    return StepOutput(str(res["summary"]), None, res["citations"], _ids(res["citations"]))


def _ex_status(ctx: _Ctx, args: dict[str, Any]) -> StepOutput:
    st = tools.get_processing_status(ctx.db, ctx.org_id, ctx.visible, project_id=ctx.project_id)
    rows = [
        ["Documentos activos", st["total_documents"]], ["Procesados", st["completed"]],
        ["En curso / cola", st["queued_or_processing"]], ["Con error", st["failed"]],
        ["Requieren revisión humana", st["requires_review"]],
    ]
    return StepOutput(
        f"{st['total_documents']} documento(s): {st['completed']} procesado(s), {st['failed']} con error.",
        _table("Estado del procesamiento", ["Indicador", "Cantidad"], rows),
    )


def _ex_generate_excel(ctx: _Ctx, args: dict[str, Any]) -> StepOutput:
    rows: list[dict[str, Any]] = []
    if args.get("source") == "dates":
        # One row per date written in the documents: the date itself, its type read from the words
        # next to it, the page and the literal text that shows it (so every row can be checked).
        title = "Fechas y vencimientos"
        columns = ["Documento", "Fecha", "Fecha en el texto", "Tipo", "Página", "Texto"]
        rows = [
            {"d": d["document_id"], "c": [d["document"], d["iso_date"] or "", d["date"], d["type_label"], d["page"], d["excerpt"]]}
            for d in _date_rows(ctx, MAX_EXCEL_ROWS, 200)
        ]
    elif args.get("source") == "search":
        title = "Resultados de búsqueda"
        columns = ["Documento", "Página", "Puntaje", "Fragmento"]
        frags: list[dict[str, Any]] = []
        if vector_index.enabled():
            frags = tools.search_fragments(
                ctx.db, ctx.org_id, ctx.visible, query=args.get("query") or ctx.order, top_k=12,
                project_id=ctx.project_id, document_ids=ctx.document_ids,
            )["fragments"]
        if frags:
            rows = [{"d": f["document_id"], "c": [f["document"], f["page"], f["score"], f["excerpt"]]} for f in frags]
        else:
            columns = ["Documento", "Categoría", "Páginas", "Creado"]
            docs = tools.search_documents(
                ctx.db, ctx.org_id, ctx.visible, query=args.get("query", "") if vector_index.enabled() else "",
                project_id=ctx.project_id, document_ids=ctx.document_ids, limit=30,
            )["documents"]
            rows = [
                {"d": d["document_id"], "c": [d["filename"], d["category"] or "", d["pages"] or "", d["created_at"][:10]]}
                for d in docs
            ]
    else:
        title = "Campos extraídos"
        columns = ["Documento", "Campo", "Valor", "Página", "Verificado"]
        fields, _ = _field_rows(ctx, MAX_EXCEL_ROWS, 200)
        rows = [
            {"d": f["document_id"], "c": [f["document"], f["field"], f["value"], f["page"], bool(f["manually_verified"])]}
            for f in fields
        ]
    rows = rows[:MAX_EXCEL_ROWS]
    preview = [r["c"] for r in rows[:10]]
    return StepOutput(
        f"Excel listo con {len(rows)} fila(s).",
        _table(f"{title} (vista previa)", columns, preview),
        document_ids=[r["d"] for r in rows],
        data={"title": title, "columns": columns, "rows": rows},
    )


EXECUTORS: dict[str, Callable[[_Ctx, dict[str, Any]], StepOutput]] = {
    "search_documents": _ex_search_documents,
    "search_fragments": _ex_search_fragments,
    "get_extracted_fields": _ex_get_extracted_fields,
    "compare_documents": _ex_compare_documents,
    "aggregate_amounts": _ex_aggregate_amounts,
    "extract_dates_and_deadlines": _ex_extract_dates,
    "identify_entities": _ex_identify_entities,
    "summarize_document": _ex_summarize,
    "get_processing_status": _ex_status,
    "generate_excel": _ex_generate_excel,
}


# ---------------------------------------------------------------------------------------- execution
def _context(db: Session, org_id: uuid.UUID, user: User, plan_id: uuid.UUID, state: dict[str, Any]) -> _Ctx:
    """The same checks as an assistant turn, again before every step: permissions may change mid-plan."""
    membership(org_id, user, db, scope="documents:read")
    visible = accessible_project_ids(db, org_id, user)
    project = uuid.UUID(state["project_id"]) if state.get("project_id") else None
    if project is not None and project not in set(visible):
        raise HTTPException(403, "FORBIDDEN")
    doc_ids: list[uuid.UUID] | None = None
    if state.get("document_ids") is not None:
        doc_ids = _scope_documents(db, org_id, visible, project, [uuid.UUID(d) for d in state["document_ids"]])
    plans.check_query_quota(db, org_id)
    cost.enforce_ai_budget(db, org_id)
    order = _open(org_id, plan_id, 0, state.get("order")) or ""
    return _Ctx(db, org_id, user, visible, project, doc_ids, str(order))


def _active_owner(db: Session, org_id: uuid.UUID, user_id: uuid.UUID) -> User:
    """The plan's owner, still active and still a member of the organization, or USER_INACTIVE.

    Checked before every step (a resumed plan included): a person who was deactivated or left the
    organization mid-plan stops the plan as failed, and no further step runs on their behalf."""
    user = db.scalar(select(User).where(User.id == user_id).execution_options(populate_existing=True))
    if user is None or not user.is_active:
        raise HTTPException(403, "USER_INACTIVE")
    member = db.scalar(
        select(OrganizationMember.user_id).where(
            OrganizationMember.organization_id == org_id, OrganizationMember.user_id == user_id
        )
    )
    if member is None:
        raise HTTPException(403, "USER_INACTIVE")
    return user


def _propose_sensitive(ctx: _Ctx, plan_id: uuid.UUID, index: int, step: dict[str, Any]) -> AgentPendingAction:
    target = uuid.UUID(step["arguments"]["document_id"])
    if ctx.document_ids is None or target not in set(ctx.document_ids):
        raise HTTPException(404, "DOCUMENT_NOT_FOUND")
    doc = ctx.db.get(Document, target)
    name = doc.filename if doc is not None else str(target)
    return tools.request_sensitive_action(
        ctx.db, ctx.org_id, ctx.user, conversation_id=None, tool_name="delete_document",
        arguments={"document_id": str(target), "plan_id": str(plan_id), "step_index": index},
        summary=f"Eliminar el documento '{name}' (paso {index + 1} del plan).",
    )


def _record_step_usage(ctx: _Ctx, tool_name: str, args: dict[str, Any], result: dict[str, Any]) -> None:
    # No language model reads a step's output: the cost is the tool's own, priced per tool through
    # AI_PRICING_JSON ("tool:<name>"; zero when unpriced). The query quota counts one query per step.
    prompt_tokens = max(1, len(json.dumps(args, ensure_ascii=False)) // 4)
    completion_tokens = max(1, len(json.dumps(result, ensure_ascii=False, default=str)) // 4)
    cost.record_ai_usage(
        ctx.db, org_id=ctx.org_id, user_id=ctx.user.id, provider="internal", model=f"tool:{tool_name}",
        operation="agent_plan_step", prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
    )
    plans.record_query_usage(ctx.db, ctx.org_id)


def _fail(db: Session, org_id: uuid.UUID, plan_id: uuid.UUID, expected: str, code: str, index: int | None) -> None:
    try:
        plan = _load(db, org_id, plan_id)
        if plan is None or plan.status != expected:
            db.rollback()
            return
        state = _state(plan)
        state["error"] = code[:80]
        if index is not None:
            state["steps"][index]["status"] = "failed"
            state["steps"][index]["error"] = code[:80]
        if _transition(db, plan_id, expected, FAILED, state):
            db.commit()
        else:
            db.rollback()
    except Exception:
        db.rollback()
        logger.exception("could not record agent plan failure", extra={"plan_id": str(plan_id)})


def execute(db: Session, org_id: uuid.UUID, plan_id: uuid.UUID, token: str) -> None:
    """Run the remaining steps of a plan this caller holds the lease of (``running:<token>``)."""
    lease = f"{RUNNING}:{token}"
    while True:
        plan = _load(db, org_id, plan_id)
        if plan is None or plan.status != lease:
            db.rollback()
            return
        state = _state(plan)
        steps = state["steps"]
        index = next((i for i, s in enumerate(steps) if s["status"] != "done"), None)
        if index is None:
            state["current_step"] = len(steps)
            if _transition(db, plan_id, lease, COMPLETED, state):
                audit(db, "assistant.plan.completed", "agent_plan", str(plan_id), None, org_id)
                db.commit()
            else:
                db.rollback()
            return
        step = steps[index]
        try:
            user = _active_owner(db, org_id, plan.user_id)
            ctx = _context(db, org_id, user, plan_id, state)
            _check_plan_feature(db, org_id, step["tool"])  # the subscription may have changed since
            if step["tool"] in planner.SENSITIVE_PLAN_TOOLS:
                pending = _propose_sensitive(ctx, plan_id, index, step)
                step["status"] = "awaiting_confirmation"
                step["pending_action_id"] = str(pending.id)
                state["current_step"] = index
                state["heartbeat_at"] = _now_iso()
                if _transition(db, plan_id, lease, AWAITING, state):
                    db.commit()
                else:
                    db.rollback()
                return
            output = EXECUTORS[step["tool"]](ctx, step["arguments"]).as_dict()
            step["status"] = "done"
            step["result"] = _seal(org_id, plan_id, index + 1, output)
            step["finished_at"] = _now_iso()
            state["current_step"] = index + 1
            state["heartbeat_at"] = _now_iso()
            _record_step_usage(ctx, step["tool"], step["arguments"], output)
            if not _transition(db, plan_id, lease, lease, state):
                db.rollback()  # cancelled or taken over meanwhile: nothing of this step is kept
                return
            db.commit()
        except HTTPException as exc:
            db.rollback()
            _fail(db, org_id, plan_id, lease, str(exc.detail), index)
            return
        except Exception:
            logger.exception("agent plan step failed", extra={"plan_id": str(plan_id), "tool": step["tool"]})
            db.rollback()
            _fail(db, org_id, plan_id, lease, "PLAN_STEP_FAILED", index)
            return


def claim_queued(db: Session, org_id: uuid.UUID, plan_id: uuid.UUID) -> str | None:
    plan = _load(db, org_id, plan_id)
    if plan is None or plan.status != QUEUED:
        db.rollback()
        return None
    token = secrets.token_hex(4)
    state = _state(plan)
    state["heartbeat_at"] = _now_iso()
    if not _transition(db, plan_id, QUEUED, f"{RUNNING}:{token}", state):
        db.rollback()
        return None
    db.commit()
    return token


def run_queued(organization_id: str, plan_id: str) -> str:
    """Celery entry point (``app.worker.run_agent_plan``): claim a queued plan and run it."""
    try:
        org_id, pid = uuid.UUID(organization_id), uuid.UUID(plan_id)
    except ValueError:
        return "invalid"
    with SessionLocal() as db:
        token = claim_queued(db, org_id, pid)
        if token is None:
            return "skipped"
        execute(db, org_id, pid, token)
        plan = _load(db, org_id, pid)
        return public_status(plan.status) if plan is not None else "missing"


def recover_stuck() -> int:
    """Re-enqueue plans whose worker died (stale heartbeat) or whose broker message was lost.

    Resumption starts at the first step not marked done: finished steps are never run again.
    After ``max_job_recoveries`` the plan fails with ``PLAN_TIMEOUT``.
    """
    cfg = settings()
    now = utcnow()
    running_cutoff = now - timedelta(seconds=cfg.stuck_job_seconds)
    queued_cutoff = now - timedelta(seconds=cfg.queued_stuck_seconds)
    requeue: list[tuple[uuid.UUID, uuid.UUID]] = []
    failed = 0
    with SystemSessionLocal.begin() as db:
        rows = db.scalars(
            select(AgentPendingAction)
            .where(
                AgentPendingAction.tool_name == PLAN_TOOL,
                or_(AgentPendingAction.status == QUEUED, AgentPendingAction.status.like(f"{RUNNING}:%")),
            )
            .limit(500)
            .with_for_update(skip_locked=True)
        ).all()
        for plan in rows:
            state = _state(plan)
            marker = state.get("heartbeat_at") if plan.status != QUEUED else state.get("enqueued_at")
            cutoff = queued_cutoff if plan.status == QUEUED else running_cutoff
            try:
                last = as_aware_utc(datetime.fromisoformat(marker)) if marker else None
            except ValueError:
                last = None
            if last is not None and last >= cutoff:
                continue
            state["updated_at"] = _now_iso()
            if int(state.get("recoveries", 0)) >= cfg.max_job_recoveries:
                state["error"] = "PLAN_TIMEOUT"
                plan.status = FAILED
                plan.resolved_at = now
                failed += 1
            else:
                state["recoveries"] = int(state.get("recoveries", 0)) + 1
                state["enqueued_at"] = _now_iso()
                state["mode"] = "async"
                plan.status = QUEUED
                requeue.append((plan.organization_id, plan.id))
            plan.arguments_json = state
    for org_id, plan_id in requeue:
        _enqueue(org_id, plan_id)
    return len(requeue) + failed


# ------------------------------------------------------------------------------ confirmation hook
def after_action_resolved(db: Session, org_id: uuid.UUID, user: User, action: AgentPendingAction) -> dict[str, Any] | None:
    """Continue (approved) or stop (rejected) the plan a confirmed sensitive action belongs to."""
    raw_plan = (action.arguments_json or {}).get("plan_id")
    if not raw_plan:
        return None
    try:
        plan_id = uuid.UUID(str(raw_plan))
    except ValueError:
        return None
    plan = _load(db, org_id, plan_id, user.id)
    if plan is None:
        return None
    if plan.status != AWAITING:
        return {"plan_id": str(plan.id), "plan_status": public_status(plan.status)}
    state = _state(plan)
    index = next(
        (i for i, s in enumerate(state["steps"]) if s.get("pending_action_id") == str(action.id)), None
    )
    if index is None:
        return {"plan_id": str(plan.id), "plan_status": AWAITING}
    step = state["steps"][index]
    if action.status == "executed":
        step["status"] = "done"
        step["finished_at"] = _now_iso()
        step["result"] = _seal(
            org_id, plan_id, index + 1,
            StepOutput("Documento eliminado tras tu confirmación.").as_dict(),
        )
        state["current_step"] = index + 1
        try:
            _dispatch(db, org_id, user, plan_id, AWAITING, state)
        except HTTPException:
            pass
    else:
        step["status"] = "rejected"
        state["error"] = "ACTION_REJECTED"
        if _transition(db, plan_id, AWAITING, REJECTED, state):
            audit(db, "assistant.plan.rejected", "agent_plan", str(plan.id), user, org_id)
            db.commit()
        else:
            db.rollback()
    refreshed = _load(db, org_id, plan_id)
    return {"plan_id": str(plan_id), "plan_status": public_status(refreshed.status) if refreshed else None}


def _expire_waiting(db: Session, org_id: uuid.UUID, plan: AgentPendingAction) -> None:
    """A plan waiting on an action that expired (or was resolved without the hook) stops as failed."""
    state = _state(plan)
    step = next((s for s in state["steps"] if s["status"] == "awaiting_confirmation"), None)
    action = None
    if step is not None and step.get("pending_action_id"):
        action = db.scalar(
            select(AgentPendingAction).where(
                AgentPendingAction.id == uuid.UUID(step["pending_action_id"]),
                AgentPendingAction.organization_id == org_id,
            )
        )
    if action is not None and action.status == "pending" and as_aware_utc(action.expires_at) >= utcnow():
        return
    if action is not None and action.status == "pending":
        action.status = "expired"
        action.resolved_at = utcnow()
    code = "ACTION_EXPIRED" if action is None or action.status == "expired" else "ACTION_NOT_CONFIRMED"
    state["error"] = code
    if step is not None:
        step["status"] = "failed"
        step["error"] = code
    if _transition(db, plan.id, AWAITING, FAILED, state):
        db.commit()
    else:
        db.rollback()


# ------------------------------------------------------------------------------------------- views
def view(db: Session, org_id: uuid.UUID, user: User, plan: AgentPendingAction) -> dict[str, Any]:
    if plan.status == AWAITING:
        _expire_waiting(db, org_id, plan)
        plan = load_plan(db, org_id, user, plan.id)
    state = _state(plan)
    status = public_status(plan.status)
    results: dict[int, Any] = {}
    referenced: set[str] = set()
    for step in state["steps"]:
        if step.get("result") is not None:
            opened = _open(org_id, plan.id, step["index"] + 1, step["result"])
            results[step["index"]] = opened
            if isinstance(opened, dict):
                referenced.update(opened.get("document_ids") or [])
    live = _visible_live(db, org_id, user, referenced) if referenced else set()
    pending_ids = [uuid.UUID(s["pending_action_id"]) for s in state["steps"] if s.get("pending_action_id")]
    actions = {
        str(a.id): a
        for a in db.scalars(
            select(AgentPendingAction).where(
                AgentPendingAction.id.in_(pending_ids), AgentPendingAction.organization_id == org_id
            )
        ).all()
    } if pending_ids else {}

    steps_out: list[dict[str, Any]] = []
    for step in state["steps"]:
        spec = planner.PLAN_TOOLS.get(step["tool"])
        step_status = step["status"]
        if status == CANCELLED and step_status not in ("done", "failed", "rejected"):
            step_status = "cancelled"
        elif status in (FAILED, REJECTED) and step_status == "pending":
            step_status = "skipped"
        out: dict[str, Any] = {
            "index": step["index"],
            "tool": step["tool"],
            "label": spec.label if spec else step["tool"],
            "sensitive": bool(spec and spec.sensitive),
            "arguments": step["arguments"],
            "status": step_status,
            "error": step.get("error"),
            "finished_at": step.get("finished_at"),
            "summary": None,
            "table": None,
            "citations": [],
            "hidden": False,
            "excel_available": False,
            "pending_action": None,
        }
        result = results.get(step["index"])
        if isinstance(result, dict):
            ids = set(result.get("document_ids") or [])
            if ids - live:
                out["hidden"] = True
                out["summary"] = "Uno o más documentos de este resultado ya no están disponibles para ti."
            else:
                out["summary"] = result.get("summary")
                out["table"] = result.get("table")
                out["citations"] = result.get("citations") or []
            out["excel_available"] = step["tool"] == "generate_excel" and step["status"] == "done"
        action = actions.get(step.get("pending_action_id") or "")
        if action is not None:
            out["pending_action"] = {
                "id": str(action.id),
                "status": action.status,
                "summary": action.summary,
                "expires_at": as_aware_utc(action.expires_at).isoformat(),
            }
        steps_out.append(out)
    done = sum(1 for s in state["steps"] if s["status"] == "done")
    return {
        "id": str(plan.id),
        "status": status,
        "order": _open(org_id, plan.id, 0, state.get("order")),
        "planner": state.get("planner"),
        "mode": state.get("mode"),
        "warnings": state.get("warnings") or [],
        "error": state.get("error"),
        "project_id": state.get("project_id"),
        "document_ids": state.get("document_ids"),
        "current_step": min(int(state.get("current_step", 0)), len(state["steps"])),
        "progress": {"done": done, "total": len(state["steps"])},
        "steps": steps_out,
        "created_at": as_aware_utc(plan.created_at).isoformat(),
        "updated_at": state.get("updated_at"),
    }


def list_plans(db: Session, org_id: uuid.UUID, user: User, limit: int = 20) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(AgentPendingAction)
        .where(
            AgentPendingAction.organization_id == org_id,
            AgentPendingAction.user_id == user.id,
            AgentPendingAction.tool_name == PLAN_TOOL,
        )
        .order_by(AgentPendingAction.created_at.desc())
        .limit(max(1, min(limit, 50)))
    ).all()
    out = []
    for plan in rows:
        state = plan.arguments_json or {}
        steps = state.get("steps", [])
        order = _open(org_id, plan.id, 0, state.get("order"))
        out.append(
            {
                "id": str(plan.id),
                "status": public_status(plan.status),
                "order_preview": str(order or "")[:140],
                "progress": {"done": sum(1 for s in steps if s.get("status") == "done"), "total": len(steps)},
                "error": state.get("error"),
                "created_at": as_aware_utc(plan.created_at).isoformat(),
            }
        )
    return out


def excel_export(
    db: Session, org_id: uuid.UUID, user: User, plan: AgentPendingAction, step_index: int | None
) -> tuple[bytes, str]:
    state = _state(plan)
    candidates = [
        s for s in state["steps"] if s["tool"] == "generate_excel" and s["status"] == "done" and s.get("result")
    ]
    if step_index is not None:
        candidates = [s for s in candidates if s["index"] == step_index]
    if not candidates:
        raise HTTPException(404, "EXCEL_NOT_AVAILABLE")
    step = candidates[-1]
    result = _open(org_id, plan.id, step["index"] + 1, step["result"])
    data = result.get("data") if isinstance(result, dict) else None
    if not isinstance(data, dict):
        raise HTTPException(404, "EXCEL_NOT_AVAILABLE")
    rows = data.get("rows") or []
    live = _visible_live(db, org_id, user, {str(r.get("d")) for r in rows})
    kept = [r["c"] for r in rows if str(r.get("d")) in live]
    content = build_xlsx(
        str(data.get("title") or "Resultados"),
        list(data.get("columns") or []),
        kept,
        generated_at=utcnow(),
        note="Datos tomados de documentos de DocuMind. Revísalos contra el documento original.",
    )
    audit(db, "assistant.plan.excel_downloaded", "agent_plan", str(plan.id), user, org_id)
    db.commit()
    return content, f"docmind-plan-{str(plan.id)[:8]}-paso-{step['index'] + 1}.xlsx"


# --------------------------------------------------------------------------- retention and privacy
def _linked_action_ids(plan: AgentPendingAction) -> list[uuid.UUID]:
    out: list[uuid.UUID] = []
    for step in (plan.arguments_json or {}).get("steps", []):
        raw = step.get("pending_action_id")
        if not raw:
            continue
        try:
            out.append(uuid.UUID(str(raw)))
        except ValueError:
            continue
    return out


def delete_plans(db: Session, plans_to_delete: list[AgentPendingAction]) -> int:
    """Hard-delete plans (order, steps, sealed results) and the confirmations their steps proposed.

    A worker still running one of them finds no row at its next conditional write and stops."""
    if not plans_to_delete:
        return 0
    by_org: dict[uuid.UUID, list[uuid.UUID]] = {}
    for plan in plans_to_delete:
        by_org.setdefault(plan.organization_id, []).extend(_linked_action_ids(plan))
    for org_id, action_ids in by_org.items():
        if action_ids:
            db.execute(
                delete(AgentPendingAction).where(
                    AgentPendingAction.id.in_(action_ids),
                    AgentPendingAction.organization_id == org_id,
                    AgentPendingAction.tool_name != PLAN_TOOL,
                ).execution_options(synchronize_session=False)
            )
    ids = [p.id for p in plans_to_delete]
    db.execute(
        delete(AgentPendingAction)
        .where(AgentPendingAction.id.in_(ids), AgentPendingAction.tool_name == PLAN_TOOL)
        .execution_options(synchronize_session=False)
    )
    return len(ids)


def purge_older_than(db: Session, cutoff: datetime, batch: int = 500) -> int:
    """Retention (PLAN_RETENTION_DAYS): every plan created before ``cutoff``, whatever its status."""
    total = 0
    while True:
        rows = list(
            db.scalars(
                select(AgentPendingAction)
                .where(AgentPendingAction.tool_name == PLAN_TOOL, AgentPendingAction.created_at < cutoff)
                .limit(batch)
            ).all()
        )
        if not rows:
            return total
        total += delete_plans(db, rows)
        if len(rows) < batch:
            return total


def erase_for_user(db: Session, org_id: uuid.UUID, user_id: uuid.UUID) -> int:
    """Right of erasure (DELETE /privacy/me/history): all of this person's plans in this organization."""
    rows = list(
        db.scalars(
            select(AgentPendingAction).where(
                AgentPendingAction.organization_id == org_id,
                AgentPendingAction.user_id == user_id,
                AgentPendingAction.tool_name == PLAN_TOOL,
            )
        ).all()
    )
    return delete_plans(db, rows)


def export_for_user(db: Session, org_id: uuid.UUID, user: User, limit: int = 200) -> list[dict[str, Any]]:
    """Right of access (GET /privacy/me/export): this person's plans, read-only.

    Each plan carries its order and its steps (tool, arguments, status, error, summary). A step's
    summary is left out when it refers to a document the person can no longer see, as in the plan
    view; tables and citations stay with the documents themselves."""
    rows = db.scalars(
        select(AgentPendingAction)
        .where(
            AgentPendingAction.organization_id == org_id,
            AgentPendingAction.user_id == user.id,
            AgentPendingAction.tool_name == PLAN_TOOL,
        )
        .order_by(AgentPendingAction.created_at.desc())
        .limit(limit)
    ).all()
    opened: list[tuple[AgentPendingAction, dict[str, Any], dict[int, Any]]] = []
    referenced: set[str] = set()
    for plan in rows:
        state = plan.arguments_json or {}
        results: dict[int, Any] = {}
        for step in state.get("steps", []):
            if step.get("result") is not None:
                value = _open(org_id, plan.id, int(step["index"]) + 1, step["result"])
                results[int(step["index"])] = value
                if isinstance(value, dict):
                    referenced.update(value.get("document_ids") or [])
        opened.append((plan, state, results))
    live = _visible_live(db, org_id, user, referenced) if referenced else set()
    out: list[dict[str, Any]] = []
    for plan, state, results in opened:
        steps_out = []
        for step in state.get("steps", []):
            result = results.get(int(step["index"]))
            summary = None
            if isinstance(result, dict) and not set(result.get("document_ids") or []) - live:
                summary = result.get("summary")
            steps_out.append(
                {
                    "index": step["index"],
                    "tool": step["tool"],
                    "arguments": step.get("arguments") or {},
                    "status": step.get("status"),
                    "error": step.get("error"),
                    "finished_at": step.get("finished_at"),
                    "summary": summary,
                }
            )
        out.append(
            {
                "id": str(plan.id),
                "status": public_status(plan.status),
                "order": _open(org_id, plan.id, 0, state.get("order")),
                "error": state.get("error"),
                "created_at": as_aware_utc(plan.created_at).isoformat(),
                "resolved_at": as_aware_utc(plan.resolved_at).isoformat() if plan.resolved_at else None,
                "steps": steps_out,
            }
        )
    return out
