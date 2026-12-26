"""DocMind Assistant API routes: tools, chat, SSE streaming, human confirmation and cost telemetry."""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Iterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import api_support, vector_index
from app.agent import cost, orchestrator, plan_runner, tools
from app.api_support import audit
from app.core import settings
from app.db import get_db
from app.models import (
    AgentPendingAction,
    Role,
    User,
    VectorDeletion,
    utcnow,
)
from app.project_access import require_document
from app.rate_limit import enforce
from app.security import ApiPrincipal, current_user, membership, require_user

logger = logging.getLogger("docmind.assistant")
router = APIRouter()


class AssistantChatInput(BaseModel):
    question: str = Field(min_length=2, max_length=4000)
    conversation_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    document_ids: list[uuid.UUID] | None = Field(default=None, max_length=25)
    top_k: int = Field(default=6, ge=1, le=12)


class ConfirmActionInput(BaseModel):
    approved: bool = True


def _format_result(res: orchestrator.AgentResult) -> dict[str, Any]:
    return {
        "conversation_id": res.conversation_id,
        "seq": res.seq,
        "answer": res.answer,
        "abstained": res.abstained,
        "mode": res.mode,
        "citations": res.citations,
        "conflicts": res.conflicts,
        "tool_calls": res.tool_calls,
        "tables": res.tables,
        "pending_action": res.pending_action,
        "usage": {
            "prompt_tokens": res.prompt_tokens,
            "completion_tokens": res.completion_tokens,
            "estimated_cost_usd": res.estimated_cost_usd,
        },
    }


@router.get("/api/v1/assistant/tools")
def list_assistant_tools(
    organization_id: str,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    return tools.TOOL_CATALOG


@router.post("/api/v1/assistant/chat")
def assistant_chat(
    organization_id: str,
    payload: AssistantChatInput,
    request: Request,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    enforce(request, "assistant_chat", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    res = orchestrator.run_assistant_turn(
        db,
        org_id,
        user,
        question=payload.question,
        conversation_id=payload.conversation_id,
        project_id=payload.project_id,
        document_ids=payload.document_ids,
        top_k=payload.top_k,
    )
    return _format_result(res)


@router.post("/api/v1/assistant/chat/stream")
def assistant_chat_stream(
    organization_id: str,
    payload: AssistantChatInput,
    request: Request,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    enforce(request, "assistant_chat_stream", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    res = orchestrator.run_assistant_turn(
        db,
        org_id,
        user,
        question=payload.question,
        conversation_id=payload.conversation_id,
        project_id=payload.project_id,
        document_ids=payload.document_ids,
        top_k=payload.top_k,
    )
    body = _format_result(res)

    def _sse() -> Iterator[str]:
        yield f"event: status\ndata: {json.dumps({'stage': 'grounded_retrieval'})}\n\n"
        for tc in res.tool_calls:
            yield f"event: tool\ndata: {json.dumps(tc, default=str)}\n\n"
        words = res.answer.split(" ")
        chunk_size = max(4, len(words) // 6 or 1)
        for idx in range(0, len(words), chunk_size):
            part = " ".join(words[idx : idx + chunk_size])
            suffix = " " if idx + chunk_size < len(words) else ""
            yield f"event: delta\ndata: {json.dumps({'text': part + suffix})}\n\n"
        yield f"event: done\ndata: {json.dumps(body, default=str)}\n\n"

    return StreamingResponse(
        _sse(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/api/v1/assistant/confirm/{action_id}")
def confirm_sensitive_action(
    action_id: uuid.UUID,
    organization_id: str,
    payload: ConfirmActionInput,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    org_id = api_support.organization_id(organization_id)
    member = membership(org_id, user, db, Role.member)

    action = db.scalar(
        select(AgentPendingAction).where(
            AgentPendingAction.id == action_id,
            AgentPendingAction.organization_id == org_id,
            AgentPendingAction.user_id == user.id,
            # Plans share the table (app.agent.plan_runner) but are never confirmable actions.
            AgentPendingAction.tool_name != plan_runner.PLAN_TOOL,
        )
    )
    if action is None:
        raise HTTPException(404, "ACTION_NOT_FOUND")
    if action.status != "pending":
        raise HTTPException(409, "ACTION_ALREADY_RESOLVED")
    now = utcnow()
    expires = action.expires_at
    if expires.tzinfo is None:
        now = now.replace(tzinfo=None)
    if expires < now:
        action.status = "expired"
        action.resolved_at = utcnow()
        db.commit()
        raise HTTPException(409, "ACTION_EXPIRED")

    if not payload.approved:
        action.status = "rejected"
        action.resolved_at = utcnow()
        audit(db, "assistant.action.rejected", "agent_pending_action", str(action.id), user, org_id)
        db.commit()
        rejected: dict[str, Any] = {"id": str(action.id), "status": action.status, "executed": False}
        plan_info = plan_runner.after_action_resolved(db, org_id, user, action)
        if plan_info:
            rejected.update(plan_info)
        return rejected

    executed_detail: dict[str, Any] = {}
    if action.tool_name == "delete_document":
        doc_uuid = uuid.UUID(str(action.arguments_json.get("document_id")))
        doc = require_document(db, org_id, user, doc_uuid, write=True)
        if doc.protected and (member is None or member.role not in (Role.owner, Role.admin)):
            raise HTTPException(403, "FORBIDDEN")
        doc.deleted_at = utcnow()
        db.add(VectorDeletion(organization_id=org_id, document_id=doc.id))
        if vector_index.enabled():
            try:
                vector_index.get_store().delete_document(str(org_id), str(doc.id))
            except Exception as exc:
                logger.warning("immediate vector delete failed", extra={"error": type(exc).__name__})
        executed_detail = {"document_id": str(doc.id), "deleted": True}
    elif action.tool_name == "bulk_export":
        executed_detail = {"status": "authorized"}
    else:
        executed_detail = {"status": "recorded"}

    action.status = "executed"
    action.resolved_at = utcnow()
    audit(db, "assistant.action.executed", "agent_pending_action", str(action.id), user, org_id)
    db.commit()
    body: dict[str, Any] = {
        "id": str(action.id),
        "status": action.status,
        "tool_name": action.tool_name,
        "executed": True,
        "detail": executed_detail,
    }
    # A plan step waiting on this action continues (or, when rejected above, stops) here.
    plan_info = plan_runner.after_action_resolved(db, org_id, user, action)
    if plan_info:
        body.update(plan_info)
    return body


@router.get("/api/v1/assistant/usage")
def assistant_usage(
    organization_id: str,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.admin, scope="usage:read")
    return cost.usage_breakdown(db, org_id)
