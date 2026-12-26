"""Agent plans API (DocuMind 2.0, M8): propose, run, follow, cancel and download the Excel of a plan.

Plans act on behalf of a person (never an API key) and are private to that person, like
conversations. Every step runs with that person's current permissions; see app.agent.plan_runner.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import api_support
from app.agent import plan_runner, planner
from app.api_support import content_disposition
from app.core import settings
from app.db import get_db
from app.models import User
from app.rate_limit import enforce
from app.security import membership, require_user

router = APIRouter()

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class PlanStepInput(BaseModel):
    tool: str = Field(min_length=1, max_length=80)
    arguments: dict[str, Any] = Field(default_factory=dict)


class PlanInput(BaseModel):
    order: str = Field(min_length=2, max_length=2000)
    project_id: uuid.UUID | None = None
    document_ids: list[uuid.UUID] | None = Field(default=None, max_length=plan_runner.MAX_SCOPE_DOCUMENTS)
    # Optional: the person's own (edited) steps instead of the planner's. Validated against the same
    # closed tool list.
    steps: list[PlanStepInput] | None = Field(default=None, max_length=planner.MAX_PLAN_STEPS)


def _enabled() -> None:
    if not settings().feature_agent_enabled:
        raise HTTPException(503, "AGENT_DISABLED")


def _member(organization_id: str, user: User, db: Session) -> uuid.UUID:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    return org_id


@router.get("/api/v1/assistant/plans/tools")
def plan_tools(
    organization_id: str, user: User = Depends(require_user), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    _member(organization_id, user, db)
    return [
        {
            "name": t.name,
            "label": t.label,
            "description": t.description,
            "sensitive": t.sensitive,
            "arguments": {k: a.kind for k, a in t.arguments.items()},
        }
        for t in planner.PLAN_TOOLS.values()
    ]


@router.post("/api/v1/assistant/plans", status_code=201)
def create_plan(
    organization_id: str,
    payload: PlanInput,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    enforce(request, "assistant_plan", settings().rate_limit_api)
    org_id = _member(organization_id, user, db)
    _enabled()
    plan = plan_runner.create_plan(
        db,
        org_id,
        user,
        order=payload.order,
        project_id=payload.project_id,
        document_ids=payload.document_ids,
        steps=[s.model_dump() for s in payload.steps] if payload.steps is not None else None,
    )
    return plan_runner.view(db, org_id, user, plan)


@router.get("/api/v1/assistant/plans")
def list_plans(
    organization_id: str, user: User = Depends(require_user), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    org_id = _member(organization_id, user, db)
    return plan_runner.list_plans(db, org_id, user)


@router.get("/api/v1/assistant/plans/{plan_id}")
def get_plan(
    plan_id: uuid.UUID, organization_id: str, user: User = Depends(require_user), db: Session = Depends(get_db)
) -> dict[str, Any]:
    org_id = _member(organization_id, user, db)
    plan = plan_runner.load_plan(db, org_id, user, plan_id)
    return plan_runner.view(db, org_id, user, plan)


@router.post("/api/v1/assistant/plans/{plan_id}/run")
def run_plan(
    plan_id: uuid.UUID,
    organization_id: str,
    request: Request,
    response: Response,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    enforce(request, "assistant_plan", settings().rate_limit_api)
    org_id = _member(organization_id, user, db)
    _enabled()
    plan = plan_runner.load_plan(db, org_id, user, plan_id)
    plan_runner.start_plan(db, org_id, user, plan)
    plan = plan_runner.load_plan(db, org_id, user, plan_id)
    body = plan_runner.view(db, org_id, user, plan)
    if body["status"] in (plan_runner.QUEUED, plan_runner.RUNNING):
        response.status_code = 202
    return body


@router.post("/api/v1/assistant/plans/{plan_id}/cancel")
def cancel_plan(
    plan_id: uuid.UUID,
    organization_id: str,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    enforce(request, "assistant_plan", settings().rate_limit_api)
    org_id = _member(organization_id, user, db)
    plan = plan_runner.load_plan(db, org_id, user, plan_id)
    plan_runner.cancel_plan(db, org_id, user, plan)
    return plan_runner.view(db, org_id, user, plan_runner.load_plan(db, org_id, user, plan_id))


@router.get("/api/v1/assistant/plans/{plan_id}/excel", response_model=None)
def download_plan_excel(
    plan_id: uuid.UUID,
    organization_id: str,
    request: Request,
    step: int | None = Query(default=None, ge=0, lt=planner.MAX_PLAN_STEPS),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> Response:
    enforce(request, "assistant_plan_excel", settings().rate_limit_api)
    org_id = _member(organization_id, user, db)
    plan = plan_runner.load_plan(db, org_id, user, plan_id)
    content, filename = plan_runner.excel_export(db, org_id, user, plan, step)
    return Response(
        content,
        media_type=XLSX,
        headers={"Content-Disposition": content_disposition(filename), "Cache-Control": "no-store"},
    )
