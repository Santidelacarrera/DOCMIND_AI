"""Automatic alerts (DocuMind 2.0, M12): rules (admins) and each person's own notices.

Every endpoint takes ``organization_id`` and checks membership first, so an outsider gets 403 before any
id is looked up; an id of another organization, or of a project or document the caller cannot see, is a
404. Rules are written by people with the admin role (not API keys) and every change is audited. A
person only ever lists, reads or marks their own notices, and only those about documents they can still
read (``accessible_project_ids`` at read time: a lost grant hides the notice too).
"""

import uuid
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app import alerts, api_support
from app.api_support import audit
from app.core import settings
from app.db import get_db
from app.models import AlertNotification, AlertRule, Document, Role, User, utcnow
from app.project_access import accessible_project_ids, require_document, require_project
from app.rate_limit import enforce
from app.security import membership, require_user

router = APIRouter()

Kind = Literal["field_threshold", "date_due", "low_confidence", "new_document_category", "failed_processing"]
MAX_PAGE = 100


class RuleInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: Kind
    params: dict[str, Any] = Field(default_factory=dict, max_length=8)
    project_id: uuid.UUID | None = None
    active: bool = True


class RuleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    params: dict[str, Any] | None = Field(default=None, max_length=8)
    project_id: uuid.UUID | None = None
    clear_project: bool = False
    active: bool | None = None


class RuleTestInput(BaseModel):
    document_id: uuid.UUID


def _rule_out(rule: AlertRule) -> dict[str, Any]:
    return {
        "id": str(rule.id),
        "name": rule.name,
        "kind": rule.kind,
        "params": rule.params,
        "project_id": str(rule.project_id) if rule.project_id else None,
        "active": rule.active,
        "created_at": rule.created_at.isoformat() if rule.created_at else None,
        "updated_at": rule.updated_at.isoformat() if rule.updated_at else None,
    }


def _notification_out(item: AlertNotification) -> dict[str, Any]:
    return {
        "id": str(item.id),
        "rule_id": str(item.rule_id),
        "document_id": str(item.document_id) if item.document_id else None,
        "title": item.title,
        "body": item.body,
        "payload": item.payload,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "read_at": item.read_at.isoformat() if item.read_at else None,
    }


def _admin(organization_id: str, user: User, db: Session) -> uuid.UUID:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.admin)
    return org_id


def _rule(db: Session, org_id: uuid.UUID, rule_id: uuid.UUID) -> AlertRule:
    rule = db.scalar(select(AlertRule).where(AlertRule.id == rule_id, AlertRule.organization_id == org_id))
    if rule is None:
        raise HTTPException(404, "ALERT_RULE_NOT_FOUND")
    return rule


def _params(kind: str, params: dict[str, Any] | None) -> dict[str, Any]:
    try:
        return alerts.validate_params(kind, params)
    except alerts.InvalidParams as exc:
        raise HTTPException(422, {"code": "ALERT_PARAMS_INVALID", "errors": exc.errors}) from None


def _uuid(value: str, code: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise HTTPException(404, code) from None


@router.get("/api/v1/alerts/rules")
def list_rules(
    organization_id: str,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """The organization's rules. Members who are not admins see only the rules of projects they can read."""
    org_id = api_support.organization_id(organization_id)
    member = membership(org_id, user, db)
    query = select(AlertRule).where(AlertRule.organization_id == org_id)
    if member is None or member.role not in (Role.owner, Role.admin):
        visible = accessible_project_ids(db, org_id, user)
        query = query.where(or_(AlertRule.project_id.is_(None), AlertRule.project_id.in_(visible)))
    rows = db.scalars(query.order_by(AlertRule.created_at, AlertRule.id).limit(alerts.MAX_RULES_PER_ORG)).all()
    return [_rule_out(r) for r in rows]


@router.post("/api/v1/alerts/rules", status_code=201)
def create_rule(
    organization_id: str,
    payload: RuleInput,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    enforce(request, "alerts-write", settings().rate_limit_api)
    org_id = _admin(organization_id, user, db)
    params = _params(payload.kind, payload.params)
    if payload.project_id is not None:
        require_project(db, org_id, user, payload.project_id)
    count = db.scalar(select(func.count()).select_from(AlertRule).where(AlertRule.organization_id == org_id)) or 0
    if count >= alerts.MAX_RULES_PER_ORG:
        raise HTTPException(409, "ALERT_RULE_LIMIT")
    now = utcnow()
    rule = AlertRule(
        organization_id=org_id, project_id=payload.project_id, name=payload.name.strip() or payload.kind,
        kind=payload.kind, params=params, active=payload.active, created_by=user.id,
        created_at=now, updated_at=now,
    )
    db.add(rule)
    db.flush()
    audit(db, "alert_rule.create", "alert_rule", str(rule.id), user, org_id)
    db.commit()
    return _rule_out(rule)


@router.patch("/api/v1/alerts/rules/{rule_id}")
def update_rule(
    rule_id: str,
    organization_id: str,
    payload: RuleUpdate,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    enforce(request, "alerts-write", settings().rate_limit_api)
    org_id = _admin(organization_id, user, db)
    rule = _rule(db, org_id, _uuid(rule_id, "ALERT_RULE_NOT_FOUND"))
    if payload.params is not None:
        rule.params = _params(rule.kind, payload.params)
    if payload.name is not None:
        rule.name = payload.name.strip() or rule.name
    if payload.clear_project:
        rule.project_id = None
    elif payload.project_id is not None:
        require_project(db, org_id, user, payload.project_id)
        rule.project_id = payload.project_id
    if payload.active is not None:
        rule.active = payload.active
    rule.updated_at = utcnow()
    audit(db, "alert_rule.update", "alert_rule", str(rule.id), user, org_id)
    db.commit()
    return _rule_out(rule)


@router.delete("/api/v1/alerts/rules/{rule_id}", status_code=204)
def delete_rule(
    rule_id: str,
    organization_id: str,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> Response:
    enforce(request, "alerts-write", settings().rate_limit_api)
    org_id = _admin(organization_id, user, db)
    rule = _rule(db, org_id, _uuid(rule_id, "ALERT_RULE_NOT_FOUND"))
    # Its notices go with it (the foreign key cascades on PostgreSQL; explicit here for SQLite).
    db.execute(
        delete(AlertNotification).where(
            AlertNotification.organization_id == org_id, AlertNotification.rule_id == rule.id
        )
    )
    db.delete(rule)
    audit(db, "alert_rule.delete", "alert_rule", str(rule.id), user, org_id)
    db.commit()
    return Response(status_code=204)


@router.post("/api/v1/alerts/rules/{rule_id}/test")
def test_rule(
    rule_id: str,
    organization_id: str,
    payload: RuleTestInput,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """What the rule would find in one document the caller can see, now. Nothing is stored or sent."""
    enforce(request, "alerts-test", settings().rate_limit_api)
    org_id = _admin(organization_id, user, db)
    rule = _rule(db, org_id, _uuid(rule_id, "ALERT_RULE_NOT_FOUND"))
    document = require_document(db, org_id, user, payload.document_id)
    findings = alerts.evaluate_rule(db, rule, document)
    return {
        "rule_id": str(rule.id),
        "document_id": str(document.id),
        "would_fire": bool(findings),
        "findings": [
            {"title": f.title, "body": f.body, "evidence": f.evidence, **f.detail} for f in findings
        ],
    }


@router.post("/api/v1/alerts/run-due")
def run_due(
    organization_id: str,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    """Run the date_due pass for this organization now (the scheduler also runs it every hour)."""
    enforce(request, "alerts-run-due", settings().rate_limit_api)
    org_id = _admin(organization_id, user, db)
    run = alerts.Run()
    alerts.run_due(db, org_id, run=run)
    audit(db, "alert_rule.run_due", "organization", str(org_id), user, org_id)
    db.commit()
    return {"notifications": run.created, "limit": alerts.MAX_NOTIFICATIONS_PER_RUN}


def _own(db: Session, org_id: uuid.UUID, user: User) -> list[ColumnElement[bool]]:
    """Filters for the caller's own notices about documents they can still read."""
    visible = accessible_project_ids(db, org_id, user)
    live_visible = select(Document.id).where(
        Document.organization_id == org_id, Document.deleted_at.is_(None), Document.project_id.in_(visible)
    )
    return [
        AlertNotification.organization_id == org_id,
        AlertNotification.user_id == user.id,
        or_(AlertNotification.document_id.is_(None), AlertNotification.document_id.in_(live_visible)),
    ]


@router.get("/api/v1/alerts/notifications")
def list_notifications(
    organization_id: str,
    unread: bool = False,
    limit: int = Query(default=20, ge=1, le=MAX_PAGE),
    offset: int = Query(default=0, ge=0, le=100_000),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db)
    own = _own(db, org_id, user)
    unread_count = db.scalar(
        select(func.count()).select_from(AlertNotification).where(*own, AlertNotification.read_at.is_(None))
    ) or 0
    conditions = [*own, AlertNotification.read_at.is_(None)] if unread else own
    total = db.scalar(select(func.count()).select_from(AlertNotification).where(*conditions)) or 0
    rows = db.scalars(
        select(AlertNotification)
        .where(*conditions)
        .order_by(AlertNotification.created_at.desc(), AlertNotification.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return {
        "items": [_notification_out(n) for n in rows],
        "total": total,
        "unread_count": unread_count,
        "limit": limit,
        "offset": offset,
    }


@router.post("/api/v1/alerts/notifications/read-all")
def read_all(
    organization_id: str,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db)
    ids = select(AlertNotification.id).where(*_own(db, org_id, user), AlertNotification.read_at.is_(None))
    now: datetime = utcnow()
    result = db.execute(
        update(AlertNotification)
        .where(AlertNotification.id.in_(ids))
        .values(read_at=now)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    return {"marked": int(getattr(result, "rowcount", 0) or 0)}


@router.post("/api/v1/alerts/notifications/{notification_id}/read")
def read_one(
    notification_id: str,
    organization_id: str,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db)
    item = db.scalar(
        select(AlertNotification).where(
            AlertNotification.id == _uuid(notification_id, "NOTIFICATION_NOT_FOUND"), *_own(db, org_id, user)
        )
    )
    if item is None:
        raise HTTPException(404, "NOTIFICATION_NOT_FOUND")
    alerts.mark_read(db, item)
    db.commit()
    return _notification_out(item)
