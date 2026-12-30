"""Event automations (DocuMind 2.0, M18): rules (admins), dry runs and the run history.

Every endpoint takes ``organization_id`` and checks membership first, so an outsider gets 403 before any
id is looked up; an id of another organization, or of a document or project the caller cannot see, is a
404, and a flow or webhook of another organization named in a rule is refused the same way as one that
does not exist. Rules are written by people with the admin role (not API keys); every change is audited
and rate limited. A rule never holds a URL: a webhook action names a webhook already registered in the
organization. The rules themselves live in :mod:`app.automations`.
"""

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app import api_support, automations, plans
from app.api_support import audit
from app.core import settings
from app.db import get_db
from app.models import (
    ApprovalWorkflow,
    AutomationRule,
    AutomationRun,
    Document,
    Role,
    User,
    Webhook,
    utcnow,
)
from app.project_access import accessible_project_ids, require_document, require_project
from app.rate_limit import enforce
from app.security import membership, require_user

router = APIRouter()

Event = Literal[
    "document.processed", "document.failed", "extraction.corrected", "classification.changed",
    "approval.completed",
]
MAX_PAGE = 100
_ADMINS = (Role.owner, Role.admin)


class RuleInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    event: Event
    conditions: list[dict[str, Any]] = Field(default_factory=list, max_length=automations.MAX_CONDITIONS)
    actions: list[dict[str, Any]] = Field(min_length=1, max_length=automations.MAX_ACTIONS)
    project_id: uuid.UUID | None = None
    active: bool = True


class RuleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    event: Event | None = None
    conditions: list[dict[str, Any]] | None = Field(default=None, max_length=automations.MAX_CONDITIONS)
    actions: list[dict[str, Any]] | None = Field(default=None, min_length=1, max_length=automations.MAX_ACTIONS)
    project_id: uuid.UUID | None = None
    clear_project: bool = False
    active: bool | None = None


class RuleTestInput(BaseModel):
    document_id: uuid.UUID
    approval_outcome: Literal["approved", "rejected"] | None = None


def _rule_out(rule: AutomationRule) -> dict[str, Any]:
    return {
        "id": str(rule.id),
        "name": rule.name,
        "event": rule.event,
        "conditions": rule.conditions,
        "actions": rule.actions,
        "project_id": str(rule.project_id) if rule.project_id else None,
        "active": rule.active,
        "created_at": rule.created_at.isoformat() if rule.created_at else None,
        "updated_at": rule.updated_at.isoformat() if rule.updated_at else None,
    }


def _admin(organization_id: str, user: User, db: Session) -> uuid.UUID:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.admin)
    return org_id


def _uuid(value: str, code: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise HTTPException(404, code) from None


def _rule(db: Session, org_id: uuid.UUID, rule_id: str) -> AutomationRule:
    rule = db.scalar(
        select(AutomationRule).where(
            AutomationRule.id == _uuid(rule_id, "AUTOMATION_RULE_NOT_FOUND"), AutomationRule.organization_id == org_id
        )
    )
    if rule is None:
        raise HTTPException(404, "AUTOMATION_RULE_NOT_FOUND")
    return rule


def _validated(
    db: Session, org_id: uuid.UUID, user: User, event: str, conditions: Any, actions: Any
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Shape (app.automations) and references: every project, flow and webhook must be the organization's."""
    try:
        conds, acts = automations.validate_rule(event, conditions, actions)
    except automations.InvalidRule as exc:
        raise HTTPException(422, {"code": "AUTOMATION_RULE_INVALID", "errors": exc.errors}) from None
    refs = automations.references(conds, acts)
    for project_id in refs.projects:
        require_project(db, org_id, user, project_id)
    errors: list[dict[str, Any]] = []
    if refs.workflows:
        found = set(db.scalars(
            select(ApprovalWorkflow.id).where(
                ApprovalWorkflow.organization_id == org_id, ApprovalWorkflow.id.in_(refs.workflows)
            )
        ).all())
        errors.extend({"loc": ["actions", "workflow_id"], "msg": f"unknown approval workflow {w}"}
                      for w in sorted(refs.workflows - found, key=str))
    if refs.webhooks:
        plans.require_feature(db, org_id, "webhooks")
        found = set(db.scalars(
            select(Webhook.id).where(Webhook.organization_id == org_id, Webhook.id.in_(refs.webhooks))
        ).all())
        errors.extend({"loc": ["actions", "webhook_id"], "msg": f"unknown webhook {w}"}
                      for w in sorted(refs.webhooks - found, key=str))
    if errors:
        raise HTTPException(422, {"code": "AUTOMATION_REFERENCE_INVALID", "errors": errors})
    return conds, acts


def _active_count(db: Session, org_id: uuid.UUID, other_than: uuid.UUID | None = None) -> int:
    query = select(func.count()).select_from(AutomationRule).where(
        AutomationRule.organization_id == org_id, AutomationRule.active.is_(True)
    )
    if other_than is not None:
        query = query.where(AutomationRule.id != other_than)
    return int(db.scalar(query) or 0)


@router.get("/api/v1/automations/rules")
def list_rules(
    organization_id: str,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """The organization's rules. Members who are not admins see only rules of projects they can read."""
    org_id = api_support.organization_id(organization_id)
    member = membership(org_id, user, db)
    query = select(AutomationRule).where(AutomationRule.organization_id == org_id)
    if member is None or member.role not in _ADMINS:
        visible = accessible_project_ids(db, org_id, user)
        query = query.where(or_(AutomationRule.project_id.is_(None), AutomationRule.project_id.in_(visible)))
    rows = db.scalars(
        query.order_by(AutomationRule.created_at, AutomationRule.id).limit(automations.MAX_RULES_PER_ORG)
    ).all()
    return {
        "items": [_rule_out(r) for r in rows],
        "limits": {
            "active_rules": automations.MAX_ACTIVE_RULES,
            "rules": automations.MAX_RULES_PER_ORG,
            "actions_per_rule": automations.MAX_ACTIONS,
            "conditions_per_rule": automations.MAX_CONDITIONS,
        },
        "events": list(automations.EVENTS),
        "condition_types": list(automations.CONDITION_TYPES),
        "action_types": list(automations.ACTION_TYPES),
    }


@router.post("/api/v1/automations/rules", status_code=201)
def create_rule(
    organization_id: str,
    payload: RuleInput,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    enforce(request, "automations-write", settings().rate_limit_api)
    org_id = _admin(organization_id, user, db)
    conds, acts = _validated(db, org_id, user, payload.event, payload.conditions, payload.actions)
    if payload.project_id is not None:
        require_project(db, org_id, user, payload.project_id)
    total = db.scalar(
        select(func.count()).select_from(AutomationRule).where(AutomationRule.organization_id == org_id)
    ) or 0
    if total >= automations.MAX_RULES_PER_ORG:
        raise HTTPException(409, "AUTOMATION_RULE_LIMIT")
    if payload.active and _active_count(db, org_id) >= automations.MAX_ACTIVE_RULES:
        raise HTTPException(409, "AUTOMATION_ACTIVE_LIMIT")
    now = utcnow()
    rule = AutomationRule(
        organization_id=org_id, project_id=payload.project_id,
        name=" ".join(payload.name.split())[:120] or "Automatización", event=payload.event,
        conditions=conds, actions=acts, active=payload.active, created_by=user.id, created_at=now, updated_at=now,
    )
    db.add(rule)
    db.flush()
    audit(db, "automation_rule.create", "automation_rule", str(rule.id), user, org_id)
    db.commit()
    return _rule_out(rule)


@router.get("/api/v1/automations/rules/{rule_id}")
def get_rule(
    rule_id: str,
    organization_id: str,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    org_id = api_support.organization_id(organization_id)
    member = membership(org_id, user, db)
    rule = _rule(db, org_id, rule_id)
    restricted = member is None or member.role not in _ADMINS
    if restricted and rule.project_id is not None and rule.project_id not in accessible_project_ids(db, org_id, user):
        raise HTTPException(404, "AUTOMATION_RULE_NOT_FOUND")
    return _rule_out(rule)


@router.patch("/api/v1/automations/rules/{rule_id}")
def update_rule(
    rule_id: str,
    organization_id: str,
    payload: RuleUpdate,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Change a rule. Event, conditions and actions are validated together, as on creation."""
    enforce(request, "automations-write", settings().rate_limit_api)
    org_id = _admin(organization_id, user, db)
    rule = _rule(db, org_id, rule_id)
    if payload.event is not None or payload.conditions is not None or payload.actions is not None:
        event = payload.event or rule.event
        conds, acts = _validated(
            db, org_id, user, event,
            payload.conditions if payload.conditions is not None else rule.conditions,
            payload.actions if payload.actions is not None else rule.actions,
        )
        rule.event, rule.conditions, rule.actions = event, conds, acts
    if payload.name is not None:
        rule.name = " ".join(payload.name.split())[:120] or rule.name
    if payload.clear_project:
        rule.project_id = None
    elif payload.project_id is not None:
        require_project(db, org_id, user, payload.project_id)
        rule.project_id = payload.project_id
    if payload.active is not None:
        if payload.active and not rule.active and _active_count(db, org_id, rule.id) >= automations.MAX_ACTIVE_RULES:
            raise HTTPException(409, "AUTOMATION_ACTIVE_LIMIT")
        rule.active = payload.active
    rule.updated_at = utcnow()
    audit(db, "automation_rule.update", "automation_rule", str(rule.id), user, org_id)
    db.commit()
    return _rule_out(rule)


@router.delete("/api/v1/automations/rules/{rule_id}", status_code=204)
def delete_rule(
    rule_id: str,
    organization_id: str,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> Response:
    """Delete a rule and its run history."""
    enforce(request, "automations-write", settings().rate_limit_api)
    org_id = _admin(organization_id, user, db)
    rule = _rule(db, org_id, rule_id)
    # The history goes with its rule (cascades on PostgreSQL; explicit for SQLite).
    for run in db.scalars(
        select(AutomationRun).where(AutomationRun.organization_id == org_id, AutomationRun.rule_id == rule.id)
    ).all():
        db.delete(run)
    db.delete(rule)
    audit(db, "automation_rule.delete", "automation_rule", str(rule.id), user, org_id)
    db.commit()
    return Response(status_code=204)


@router.post("/api/v1/automations/rules/{rule_id}/test")
def test_rule(
    rule_id: str,
    organization_id: str,
    payload: RuleTestInput,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Dry run: which conditions hold for a document the caller can see, and what would run. Saves nothing."""
    enforce(request, "automations-test", settings().rate_limit_api)
    org_id = _admin(organization_id, user, db)
    rule = _rule(db, org_id, rule_id)
    document = require_document(db, org_id, user, payload.document_id)
    event = automations.Event(
        rule.event, org_id, document.id, "dry-run", approval_outcome=payload.approval_outcome
    )
    in_scope = automations.applies(rule, document)
    checks = automations.check_conditions(db, rule, document, event)
    would_run = in_scope and all(c.matched for c in checks)
    db.rollback()  # nothing of a dry run is ever written
    return {
        "rule_id": str(rule.id),
        "document_id": str(document.id),
        "event": rule.event,
        "active": rule.active,
        "in_scope": in_scope,
        "conditions": [c.as_dict() for c in checks],
        "would_run": would_run,
        "actions": automations.describe_actions(rule) if would_run else [],
    }


@router.get("/api/v1/automations/runs")
def list_runs(
    organization_id: str,
    rule_id: str | None = None,
    status: Literal["ok", "skipped", "failed"] | None = None,
    limit: int = Query(default=20, ge=1, le=MAX_PAGE),
    offset: int = Query(default=0, ge=0, le=100_000),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Runs on live documents of the projects the caller can read, newest first."""
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db)
    visible = accessible_project_ids(db, org_id, user)
    empty = {"items": [], "total": 0, "limit": limit, "offset": offset, "next_offset": None}
    if not visible:
        return empty
    conditions = [
        AutomationRun.organization_id == org_id,
        Document.organization_id == org_id,
        Document.project_id.in_(visible),
        Document.deleted_at.is_(None),
    ]
    if rule_id is not None:
        conditions.append(AutomationRun.rule_id == _uuid(rule_id, "AUTOMATION_RULE_NOT_FOUND"))
    if status is not None:
        conditions.append(AutomationRun.status == status)
    base = (
        select(AutomationRun, Document.filename, AutomationRule.name)
        .join(Document, Document.id == AutomationRun.document_id)
        .join(AutomationRule, AutomationRule.id == AutomationRun.rule_id)
        .where(*conditions, AutomationRule.organization_id == org_id)
    )
    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    rows = db.execute(
        base.order_by(AutomationRun.created_at.desc(), AutomationRun.id.asc()).offset(offset).limit(limit)
    ).all()
    items = [
        {
            "id": str(run.id),
            "rule_id": str(run.rule_id),
            "rule_name": rule_name,
            "document_id": str(run.document_id) if run.document_id else None,
            "filename": filename,
            "event": run.event,
            "status": run.status,
            "detail": run.detail,
            "created_at": run.created_at.isoformat() if run.created_at else None,
        }
        for run, filename, rule_name in rows
    ]
    next_offset = offset + len(items) if offset + len(items) < total else None
    return {"items": items, "total": total, "limit": limit, "offset": offset, "next_offset": next_offset}
