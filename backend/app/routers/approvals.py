"""Multi-step approval workflows (DocuMind 2.0, M13): flows (admins) and requests (members).

Every endpoint takes ``organization_id`` and checks membership first, so an outsider gets 403 before any
id is looked up; an id of another organization, or of a document or project the caller cannot see, is a
404. Only signed-in people use these endpoints (``require_user``): a decision is a person's, so API keys
neither open nor decide requests. Flows are written by admins; every write and every decision is
audited and rate limited. The rules themselves live in :mod:`app.approvals`.
"""

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import api_support, approvals, automations
from app.api_support import audit
from app.core import settings
from app.db import get_db
from app.models import (
    ApprovalDecision,
    ApprovalRequest,
    ApprovalWorkflow,
    Document,
    ExtractionRun,
    OrganizationMember,
    Role,
    User,
    utcnow,
)
from app.project_access import (
    FULL,
    WRITE,
    accessible_project_ids,
    project_level,
    require_document,
    require_project,
)
from app.rate_limit import enforce
from app.routers.documents import sign_off_extraction
from app.security import membership, require_user

router = APIRouter()

MAX_PAGE = 100
# "Waiting for me" is worked out per request (who may decide depends on each request's steps), over at
# most this many pending requests of the projects the caller can read, newest first.
MAX_INBOX_SCAN = 1000
_ADMINS = (Role.owner, Role.admin)


class WorkflowInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    applies_to: str = Field(default=approvals.ANY, min_length=1, max_length=64)
    project_id: uuid.UUID | None = None
    active: bool = True
    separation_of_duties: bool = True
    steps: list[dict[str, Any]] = Field(min_length=1, max_length=approvals.MAX_STEPS)


class WorkflowUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    applies_to: str | None = Field(default=None, min_length=1, max_length=64)
    project_id: uuid.UUID | None = None
    clear_project: bool = False
    active: bool | None = None
    separation_of_duties: bool | None = None
    steps: list[dict[str, Any]] | None = Field(default=None, min_length=1, max_length=approvals.MAX_STEPS)


class RequestInput(BaseModel):
    document_id: uuid.UUID
    workflow_id: uuid.UUID | None = None


class DecisionInput(BaseModel):
    # The step the person saw: a decision is refused if the request has moved on meanwhile.
    step: int = Field(ge=0, lt=approvals.MAX_STEPS)
    decision: Literal["approve", "reject"]
    comment: str | None = Field(default=None, max_length=approvals.MAX_COMMENT)


# ------------------------------------------------------------------------------------------ helpers


def _uuid(value: str, code: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise HTTPException(404, code) from None


def _admin(organization_id: str, user: User, db: Session) -> uuid.UUID:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.admin)
    return org_id


def _invalid(exc: approvals.InvalidWorkflow) -> HTTPException:
    return HTTPException(422, {"code": "APPROVAL_WORKFLOW_INVALID", "errors": exc.errors})


def _steps(db: Session, org_id: uuid.UUID, raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validated steps whose named people are all members (not viewers) of this organization."""
    try:
        steps = approvals.validate_steps(raw)
    except approvals.InvalidWorkflow as exc:
        raise _invalid(exc) from None
    wanted = approvals.step_user_ids(steps)
    if wanted:
        found = set(db.scalars(
            select(OrganizationMember.user_id).where(
                OrganizationMember.organization_id == org_id,
                OrganizationMember.user_id.in_(wanted),
                OrganizationMember.role != Role.viewer,
            )
        ).all())
        if found != wanted:
            raise _invalid(approvals.InvalidWorkflow(
                ["user_ids: cada persona debe ser miembro de la organización con rol miembro o superior"]
            ))
    return steps


def _applies_to(value: str) -> str:
    try:
        return approvals.applies_to(value)
    except approvals.InvalidWorkflow as exc:
        raise _invalid(exc) from None


def _workflow(db: Session, org_id: uuid.UUID, workflow_id: uuid.UUID) -> ApprovalWorkflow:
    item = db.scalar(
        select(ApprovalWorkflow).where(ApprovalWorkflow.id == workflow_id, ApprovalWorkflow.organization_id == org_id)
    )
    if item is None:
        raise HTTPException(404, "APPROVAL_WORKFLOW_NOT_FOUND")
    return item


def _workflow_out(item: ApprovalWorkflow) -> dict[str, Any]:
    return {
        "id": str(item.id),
        "name": item.name,
        "applies_to": item.applies_to,
        "project_id": str(item.project_id) if item.project_id else None,
        "active": item.active,
        "separation_of_duties": item.separation_of_duties,
        "steps": item.steps,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
    }


def _role(db: Session, org_id: uuid.UUID, user: User) -> Role | None:
    return db.scalar(
        select(OrganizationMember.role).where(
            OrganizationMember.organization_id == org_id, OrganizationMember.user_id == user.id
        )
    )


def _load(
    db: Session, org_id: uuid.UUID, user: User, request_id: str, *, lock: bool = False
) -> tuple[ApprovalRequest, Document]:
    """A request of this organization on a live document the caller can read, or 404.

    With ``lock`` the request row is locked (SELECT ... FOR UPDATE) until the transaction ends, so
    decisions on one request run one after the other on PostgreSQL."""
    rid = _uuid(request_id, "APPROVAL_REQUEST_NOT_FOUND")
    query = select(ApprovalRequest).where(ApprovalRequest.id == rid, ApprovalRequest.organization_id == org_id)
    if lock:
        query = query.with_for_update()
    item = db.scalar(query)
    if item is None:
        raise HTTPException(404, "APPROVAL_REQUEST_NOT_FOUND")
    document = require_document(db, org_id, user, item.document_id, not_found="APPROVAL_REQUEST_NOT_FOUND")
    return item, document


def _decisions(db: Session, item: ApprovalRequest) -> list[tuple[ApprovalDecision, str | None]]:
    return [
        (decision, email)
        for decision, email in db.execute(
            select(ApprovalDecision, User.email)
            .outerjoin(User, User.id == ApprovalDecision.user_id)
            .where(ApprovalDecision.organization_id == item.organization_id, ApprovalDecision.request_id == item.id)
            .order_by(ApprovalDecision.created_at, ApprovalDecision.id)
        ).all()
    ]


def _approvals_at(db: Session, item: ApprovalRequest, step: int) -> int:
    return db.scalar(
        select(func.count()).select_from(ApprovalDecision).where(
            ApprovalDecision.organization_id == item.organization_id,
            ApprovalDecision.request_id == item.id,
            ApprovalDecision.step == step,
            ApprovalDecision.decision == "approve",
        )
    ) or 0


def _can_decide(
    db: Session, item: ApprovalRequest, document: Document, user: User, role: Role | None,
    own: list[tuple[int, str]], levels: dict[uuid.UUID, str | None],
) -> bool:
    """Whether ``user`` may decide the current step; ``own`` is the (step, decision) pairs the user
    already recorded on this request."""
    if item.status != approvals.PENDING or item.current_step >= len(item.steps):
        return False
    if approvals.blocked_by_separation(item, user.id) or approvals.already_involved(own, item.current_step):
        return False
    if not approvals.may_decide(item.steps[item.current_step], role, user.id):
        return False
    if document.project_id not in levels:
        levels[document.project_id] = project_level(db, item.organization_id, user, document.project_id)
    return levels[document.project_id] in (FULL, WRITE)


def _own_decisions(
    db: Session, org_id: uuid.UUID, user: User, request_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[tuple[int, str]]]:
    out: dict[uuid.UUID, list[tuple[int, str]]] = {}
    if not request_ids:
        return out
    for request_id, step, decision in db.execute(
        select(ApprovalDecision.request_id, ApprovalDecision.step, ApprovalDecision.decision).where(
            ApprovalDecision.organization_id == org_id,
            ApprovalDecision.user_id == user.id,
            ApprovalDecision.request_id.in_(request_ids),
        )
    ).all():
        out.setdefault(request_id, []).append((step, decision))
    return out


def _request_out(item: ApprovalRequest, document: Document, *, can_decide: bool) -> dict[str, Any]:
    return {
        "id": str(item.id),
        "workflow_id": str(item.workflow_id) if item.workflow_id else None,
        "document_id": str(item.document_id),
        "document_filename": document.filename,
        "project_id": str(document.project_id),
        "extraction_run_id": str(item.extraction_run_id) if item.extraction_run_id else None,
        "status": item.status,
        "current_step": item.current_step,
        "steps": item.steps,
        "separation_of_duties": item.separation_of_duties,
        "created_by": str(item.created_by) if item.created_by else None,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
        "closed_at": item.closed_at.isoformat() if item.closed_at else None,
        "can_decide": can_decide,
    }


def _detail(db: Session, item: ApprovalRequest, document: Document, user: User, role: Role | None) -> dict[str, Any]:
    rows = _decisions(db, item)
    own = [(d.step, d.decision) for d, _ in rows if d.user_id == user.id]
    out = _request_out(item, document, can_decide=_can_decide(db, item, document, user, role, own, {}))
    out["decisions"] = [
        {
            "id": str(d.id),
            "step": d.step,
            "user_id": str(d.user_id) if d.user_id else None,
            "user_email": email,
            "decision": d.decision,
            "comment": d.comment,
            "created_at": d.created_at.isoformat() if d.created_at else None,
        }
        for d, email in rows
    ]
    out["approvals_at_current_step"] = sum(
        1 for d, _ in rows if d.step == item.current_step and d.decision == "approve"
    )
    return out


# ------------------------------------------------------------------------------------------ workflows


@router.get("/api/v1/approvals/workflows")
def list_workflows(
    organization_id: str,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """The organization's flows. Members who are not admins see only those of projects they can read."""
    org_id = api_support.organization_id(organization_id)
    member = membership(org_id, user, db)
    query = select(ApprovalWorkflow).where(ApprovalWorkflow.organization_id == org_id)
    if member is None or member.role not in _ADMINS:
        visible = accessible_project_ids(db, org_id, user)
        query = query.where(ApprovalWorkflow.project_id.is_(None) | ApprovalWorkflow.project_id.in_(visible))
    rows = db.scalars(
        query.order_by(ApprovalWorkflow.created_at, ApprovalWorkflow.id).limit(approvals.MAX_WORKFLOWS_PER_ORG)
    ).all()
    return [_workflow_out(w) for w in rows]


@router.post("/api/v1/approvals/workflows", status_code=201)
def create_workflow(
    organization_id: str,
    payload: WorkflowInput,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    enforce(request, "approvals-write", settings().rate_limit_api)
    org_id = _admin(organization_id, user, db)
    steps = _steps(db, org_id, payload.steps)
    target = _applies_to(payload.applies_to)
    if payload.project_id is not None:
        require_project(db, org_id, user, payload.project_id)
    count = db.scalar(
        select(func.count()).select_from(ApprovalWorkflow).where(ApprovalWorkflow.organization_id == org_id)
    ) or 0
    if count >= approvals.MAX_WORKFLOWS_PER_ORG:
        raise HTTPException(409, "APPROVAL_WORKFLOW_LIMIT")
    now = utcnow()
    item = ApprovalWorkflow(
        organization_id=org_id, project_id=payload.project_id,
        name=approvals.clean_text(payload.name, 120) or "Flujo de aprobación",
        applies_to=target, active=payload.active, separation_of_duties=payload.separation_of_duties,
        steps=steps, created_by=user.id, created_at=now, updated_at=now,
    )
    db.add(item)
    db.flush()
    audit(db, "approval_workflow.create", "approval_workflow", str(item.id), user, org_id)
    db.commit()
    return _workflow_out(item)


@router.patch("/api/v1/approvals/workflows/{workflow_id}")
def update_workflow(
    workflow_id: str,
    organization_id: str,
    payload: WorkflowUpdate,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Change a flow. Requests already open keep the steps they were opened with."""
    enforce(request, "approvals-write", settings().rate_limit_api)
    org_id = _admin(organization_id, user, db)
    item = _workflow(db, org_id, _uuid(workflow_id, "APPROVAL_WORKFLOW_NOT_FOUND"))
    if payload.steps is not None:
        item.steps = _steps(db, org_id, payload.steps)
    if payload.applies_to is not None:
        item.applies_to = _applies_to(payload.applies_to)
    if payload.name is not None:
        item.name = approvals.clean_text(payload.name, 120) or item.name
    if payload.clear_project:
        item.project_id = None
    elif payload.project_id is not None:
        require_project(db, org_id, user, payload.project_id)
        item.project_id = payload.project_id
    if payload.active is not None:
        item.active = payload.active
    if payload.separation_of_duties is not None:
        item.separation_of_duties = payload.separation_of_duties
    item.updated_at = utcnow()
    audit(db, "approval_workflow.update", "approval_workflow", str(item.id), user, org_id)
    db.commit()
    return _workflow_out(item)


@router.delete("/api/v1/approvals/workflows/{workflow_id}", status_code=204)
def delete_workflow(
    workflow_id: str,
    organization_id: str,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> Response:
    """Delete a flow with no pending request (pause it instead while one is open). Closed requests stay."""
    enforce(request, "approvals-write", settings().rate_limit_api)
    org_id = _admin(organization_id, user, db)
    item = _workflow(db, org_id, _uuid(workflow_id, "APPROVAL_WORKFLOW_NOT_FOUND"))
    open_requests = db.scalar(
        select(func.count()).select_from(ApprovalRequest).where(
            ApprovalRequest.organization_id == org_id,
            ApprovalRequest.workflow_id == item.id,
            ApprovalRequest.status == approvals.PENDING,
        )
    ) or 0
    if open_requests:
        raise HTTPException(409, "APPROVAL_WORKFLOW_IN_USE")
    # Closed requests keep their own copy of the steps (the foreign key sets null on PostgreSQL;
    # explicit here for SQLite).
    db.execute(
        update(ApprovalRequest)
        .where(ApprovalRequest.organization_id == org_id, ApprovalRequest.workflow_id == item.id)
        .values(workflow_id=None)
        .execution_options(synchronize_session=False)
    )
    db.delete(item)
    audit(db, "approval_workflow.delete", "approval_workflow", str(item.id), user, org_id)
    db.commit()
    return Response(status_code=204)


# ------------------------------------------------------------------------------------------- requests


@router.post("/api/v1/approvals/requests", status_code=201)
def create_request(
    organization_id: str,
    payload: RequestInput,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Open a request for a document the caller can change.

    The flow is always the one that applies to the document (its project first, then its category, see
    :func:`app.approvals.matching_workflows`). ``workflow_id`` is optional: a member may only name that
    same flow (any other is 422 ``APPROVAL_WORKFLOW_OVERRIDE_DENIED``, so nobody picks a lighter flow);
    an admin may name another flow that applies to the document, and that choice is audited as
    ``approval_request.workflow_override``. The request signs off the newest completed extraction run,
    so a document without one cannot be sent for approval (409 ``EXTRACTION_NOT_FOUND``). A document
    with no category while a flow for a specific category could apply to it is 409
    ``APPROVAL_CATEGORY_REQUIRED`` for everyone: an ``any`` flow must not stand in for the flow its
    category would select (an admin sets the category first, audited). A document whose newest version
    has no completed run yet (it failed to process or is still processing) is 409
    ``APPROVAL_CONTENT_CHANGED``: the newest run holds the previous content's data."""
    enforce(request, "approvals-write", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    member = membership(org_id, user, db, Role.member)
    role = member.role if member else None
    document = require_document(db, org_id, user, payload.document_id, write=True)
    if approvals.category_unsettled(db, org_id, document):
        raise HTTPException(409, "APPROVAL_CATEGORY_REQUIRED")
    candidates = approvals.matching_workflows(db, org_id, document)
    override = False
    if payload.workflow_id is not None:
        workflow = _workflow(db, org_id, payload.workflow_id)
        if not approvals.applies(workflow, document):
            raise HTTPException(422, "APPROVAL_WORKFLOW_NOT_APPLICABLE")
        expected = candidates[0] if candidates else None
        if expected is None or workflow.id != expected.id:
            if role not in _ADMINS:
                raise HTTPException(422, {
                    "code": "APPROVAL_WORKFLOW_OVERRIDE_DENIED",
                    "workflow_id": str(expected.id) if expected else None,
                })
            override = True
    else:
        if not candidates:
            raise HTTPException(409, "NO_APPROVAL_WORKFLOW")
        workflow = candidates[0]
    run_id = approvals.latest_completed_run_id(db, org_id, document.id)
    if run_id is None:
        raise HTTPException(409, "EXTRACTION_NOT_FOUND")
    # The newest completed run predates the document's newest version (that version failed to process or
    # is still processing): its data are the previous content's, which the document no longer shows.
    if approvals.run_superseded(db, org_id, document.id, run_id):
        raise HTTPException(409, "APPROVAL_CONTENT_CHANGED")
    # Only once the new request will be opened: a pending request whose run is no longer the newest (the
    # document was reprocessed) can never be approved, so it is cancelled (audited as
    # approval_request.cancelled_as_stale) in this same transaction and this one replaces it (nota 146).
    approvals.cancel_if_stale(db, org_id, document.id, actor_id=user.id)
    if approvals.pending_request_id(db, org_id, document.id) is not None:
        raise HTTPException(409, "APPROVAL_ALREADY_PENDING")
    now = utcnow()
    item = ApprovalRequest(
        organization_id=org_id, workflow_id=workflow.id, document_id=document.id, extraction_run_id=run_id,
        status=approvals.PENDING, current_step=0, steps=list(workflow.steps),
        separation_of_duties=workflow.separation_of_duties, created_by=user.id, created_at=now, updated_at=now,
    )
    db.add(item)
    try:
        db.flush()
    except IntegrityError:
        # Another request for this document was opened at the same moment (partial unique index).
        db.rollback()
        raise HTTPException(409, "APPROVAL_ALREADY_PENDING") from None
    audit(db, "approval_request.create", "approval_request", str(item.id), user, org_id)
    if override:
        audit(db, "approval_request.workflow_override", "approval_request", str(item.id), user, org_id)
    db.commit()
    return _detail(db, item, document, user, role)


@router.get("/api/v1/approvals/requests")
def list_requests(
    organization_id: str,
    status: Literal["pending", "approved", "rejected", "cancelled"] | None = None,
    awaiting_me: bool = False,
    document_id: uuid.UUID | None = None,
    limit: int = Query(default=20, ge=1, le=MAX_PAGE),
    offset: int = Query(default=0, ge=0, le=100_000),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Requests on live documents of the projects the caller can read, newest first.

    ``awaiting_me`` keeps the pending ones whose current step the caller may decide and has not decided
    yet (and did not open, under separation of duties)."""
    org_id = api_support.organization_id(organization_id)
    member = membership(org_id, user, db)
    role = member.role if member else None
    visible = accessible_project_ids(db, org_id, user)
    query = (
        select(ApprovalRequest, Document)
        .join(Document, Document.id == ApprovalRequest.document_id)
        .where(
            ApprovalRequest.organization_id == org_id,
            Document.organization_id == org_id,
            Document.deleted_at.is_(None),
            Document.project_id.in_(visible),
        )
    )
    if document_id is not None:
        query = query.where(ApprovalRequest.document_id == document_id)
    if awaiting_me:
        query = query.where(ApprovalRequest.status == approvals.PENDING)
    elif status is not None:
        query = query.where(ApprovalRequest.status == status)
    order = (ApprovalRequest.created_at.desc(), ApprovalRequest.id.desc())
    levels: dict[uuid.UUID, str | None] = {}
    if awaiting_me:
        rows = db.execute(query.order_by(*order).limit(MAX_INBOX_SCAN)).all()
        mine = _own_decisions(db, org_id, user, [r.id for r, _ in rows])
        waiting = [(r, d) for r, d in rows if _can_decide(db, r, d, user, role, mine.get(r.id, []), levels)]
        page, total = waiting[offset: offset + limit], len(waiting)
        flags = [True] * len(page)
    else:
        total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
        page = list(db.execute(query.order_by(*order).limit(limit).offset(offset)).all())
        mine = _own_decisions(db, org_id, user, [r.id for r, _ in page])
        flags = [_can_decide(db, r, d, user, role, mine.get(r.id, []), levels) for r, d in page]
    return {
        "items": [_request_out(r, d, can_decide=flag) for (r, d), flag in zip(page, flags, strict=True)],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/api/v1/approvals/requests/{request_id}")
def get_request(
    request_id: str,
    organization_id: str,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    org_id = api_support.organization_id(organization_id)
    member = membership(org_id, user, db)
    item, document = _load(db, org_id, user, request_id)
    return _detail(db, item, document, user, member.role if member else None)


@router.post("/api/v1/approvals/requests/{request_id}/decide")
def decide(
    request_id: str,
    organization_id: str,
    payload: DecisionInput,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Approve or reject the current step. Refused (409) if the request moved on from ``step``, or with
    ``APPROVAL_CONTENT_CHANGED`` if the document got a new version after the request was opened or after
    the extraction run it signs off was made."""
    enforce(request, "approvals-decide", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    member = membership(org_id, user, db, Role.member)
    role = member.role if member else None
    item, document = _load(db, org_id, user, request_id, lock=True)
    if item.status != approvals.PENDING:
        raise HTTPException(409, "APPROVAL_CLOSED")
    if payload.step != item.current_step or item.current_step >= len(item.steps):
        raise HTTPException(409, "APPROVAL_STEP_CHANGED")
    step_index = item.current_step
    step = item.steps[step_index]
    if approvals.blocked_by_separation(item, user.id):
        raise HTTPException(403, "SEPARATION_OF_DUTIES")
    if not approvals.may_decide(step, role, user.id):
        raise HTTPException(403, "APPROVAL_NOT_ALLOWED")
    # Deciding changes the document's state: the same project write access as the one-step approval.
    require_document(db, org_id, user, document.id, write=True, not_found="APPROVAL_REQUEST_NOT_FOUND")
    own = [
        (int(step_no), str(value))
        for step_no, value in db.execute(
            select(ApprovalDecision.step, ApprovalDecision.decision).where(
                ApprovalDecision.organization_id == org_id,
                ApprovalDecision.request_id == item.id,
                ApprovalDecision.user_id == user.id,
            )
        ).all()
    ]
    if any(step_no == step_index for step_no, _ in own):
        raise HTTPException(409, "APPROVAL_ALREADY_DECIDED")
    if approvals.already_involved(own, step_index):
        # Each step is a different person: whoever approved an earlier step does not decide this one.
        raise HTTPException(403, "APPROVAL_SAME_PERSON")
    # A new version replaced the content after the request was opened: nobody decides on content the
    # approvers did not see (approve or reject). Uploading a version already cancels the pending request;
    # this is the second guard, independent of whether the new version processed.
    if approvals.content_changed_since(db, item):
        raise HTTPException(409, "APPROVAL_CONTENT_CHANGED")

    # The request signs off the run that was current when it was opened. A newer completed run (the
    # document was reprocessed) or a run that is gone means the approvers would sign something they did
    # not see: approvals are refused, the request has to be cancelled (or rejected) and opened again.
    stale = item.extraction_run_id is None or approvals.latest_completed_run_id(
        db, org_id, document.id
    ) != item.extraction_run_id
    if payload.decision == "approve" and stale:
        raise HTTPException(409, "APPROVAL_RUN_CHANGED")
    # The same goes for a field whose value a person changed after the request was opened: the steps
    # already approved saw other values. Confirming a value (no change) is not a correction.
    if payload.decision == "approve" and approvals.fields_changed_since(db, org_id, item):
        raise HTTPException(409, "APPROVAL_FIELDS_CHANGED")

    last = step_index == len(item.steps) - 1
    completes = payload.decision == "approve" and _approvals_at(db, item, step_index) + 1 >= int(
        step.get("required_approvals", 1)
    )
    if payload.decision == "approve" and completes and last:
        run = db.scalar(
            select(ExtractionRun).where(
                ExtractionRun.id == item.extraction_run_id, ExtractionRun.organization_id == org_id
            )
        )
        if run is None:
            raise HTTPException(409, "APPROVAL_RUN_CHANGED")
        # The one-step approval function: refuses (and changes nothing) while flagged fields are unverified.
        if run.reviewed_at is None:
            pending = sign_off_extraction(db, org_id, run, user)
            if pending:
                db.rollback()
                raise HTTPException(409, {"code": "REVIEW_INCOMPLETE", "pending_fields": pending})

    db.add(ApprovalDecision(
        organization_id=org_id, request_id=item.id, step=step_index, user_id=user.id,
        decision=payload.decision,
        comment=approvals.clean_text(payload.comment, approvals.MAX_COMMENT) or None,
        created_at=utcnow(),
    ))
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "APPROVAL_ALREADY_DECIDED") from None

    moved = True
    if payload.decision == "reject":
        moved = approvals.move(db, item, step_index, status=approvals.REJECTED)
    elif completes and last:
        moved = approvals.move(db, item, step_index, status=approvals.APPROVED)
    elif completes:
        moved = approvals.move(db, item, step_index, to_step=step_index + 1)
    else:
        # Not complete yet: still make sure nobody moved the request meanwhile.
        moved = approvals.move(db, item, step_index)
    if not moved:
        db.rollback()
        raise HTTPException(409, "APPROVAL_STEP_CHANGED")
    audit(db, f"approval_request.{payload.decision}", "approval_request", str(item.id), user, org_id)
    if item.status == approvals.APPROVED:
        audit(db, "approval_request.approved", "approval_request", str(item.id), user, org_id)
    elif item.status == approvals.REJECTED:
        audit(db, "approval_request.rejected", "approval_request", str(item.id), user, org_id)
    db.commit()
    if item.status in (approvals.APPROVED, approvals.REJECTED):
        # Automations (M18), after the commit, in their own transaction; the decision already stands.
        automations.emit(
            automations.APPROVAL_COMPLETED, org_id, document.id, item.id, approval_outcome=item.status
        )
    return _detail(db, item, document, user, role)


@router.post("/api/v1/approvals/requests/{request_id}/cancel")
def cancel_request(
    request_id: str,
    organization_id: str,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Cancel a pending request: its creator or an admin of the organization."""
    enforce(request, "approvals-write", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    member = membership(org_id, user, db)
    role = member.role if member else None
    item, document = _load(db, org_id, user, request_id, lock=True)
    if item.created_by != user.id and role not in _ADMINS:
        raise HTTPException(403, "APPROVAL_CANCEL_NOT_ALLOWED")
    if item.status != approvals.PENDING or not approvals.move(
        db, item, item.current_step, status=approvals.CANCELLED
    ):
        raise HTTPException(409, "APPROVAL_CLOSED")
    audit(db, "approval_request.cancel", "approval_request", str(item.id), user, org_id)
    db.commit()
    return _detail(db, item, document, user, role)
