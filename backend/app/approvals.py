"""Multi-step approval workflows (DocuMind 2.0, M13): the rules, independent of HTTP.

A flow (``ApprovalWorkflow``) has 1-6 steps. Each step names who may decide it, either a minimum
organization role (``member`` or ``admin``; owners count as admins) or a list of member ``user_ids``,
and how many approvals it needs (1-5). A request (``ApprovalRequest``) walks one document through the
steps of a copy of its flow:

* a person decides a step at most once (unique request + step + user), and someone who approved an
  earlier step does not decide a later one (each step is a different pair of eyes);
* with ``separation_of_duties`` the person who opened the request never decides it;
* the flow is always the one that applies to the document (:func:`matching_workflows`, first entry);
  only an admin may open a request on another applicable flow;
* a request signs off the extraction run that was current when it was opened: if a newer completed run
  appears (or that run is gone) approvals are refused and the request has to be cancelled and reopened;
* while a request is pending, or an active flow applies, the one-step approval
  (``/documents/{id}/review/approve``) is refused for everyone: only the flow signs off;
* one reject closes the request as ``rejected``;
* when a step has its approvals the request moves to the next one, and after the last it is
  ``approved`` (the router then signs off the extraction with the one-step approval function);
* ``current_step`` and ``status`` only change through :func:`move`, an UPDATE conditioned on the step
  and status the decision was taken on, so two simultaneous decisions can never skip a step or reopen a
  closed request (the router also locks the row with SELECT ... FOR UPDATE on PostgreSQL).

Nothing here reads the text of a document: the category a flow applies to is the document's stored
``category`` and is only compared for equality.
"""

import re
import unicodedata
import uuid
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.models import (
    ApprovalRequest,
    ApprovalWorkflow,
    Document,
    ExtractionRun,
    Role,
    RunStatus,
    utcnow,
)

MAX_STEPS = 6
MAX_REQUIRED = 5
MAX_USERS_PER_STEP = 20
MAX_WORKFLOWS_PER_ORG = 50
MAX_COMMENT = 500
MAX_STEP_NAME = 80
ANY = "any"
PENDING, APPROVED, REJECTED, CANCELLED = "pending", "approved", "rejected", "cancelled"
STATUSES = (PENDING, APPROVED, REJECTED, CANCELLED)
DECISIONS = ("approve", "reject")
STEP_ROLES = ("member", "admin")

_CATEGORY = re.compile(r"^[a-z0-9_\-áéíóúñü]{1,64}$")
_DROP_CATEGORIES = {"Cc", "Cf", "Co", "Cs", "Zl", "Zp"}
_LEVEL = {Role.viewer: 0, Role.member: 1, Role.admin: 2, Role.owner: 3}
_STEP_LEVEL = {"member": 1, "admin": 2}


class InvalidWorkflow(ValueError):
    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


def clean_text(value: Any, limit: int) -> str:
    """User text reduced to one line of plain text: no control, format or private-use characters."""
    text = unicodedata.normalize("NFKC", "" if value is None else str(value))
    text = "".join(" " if unicodedata.category(ch) in _DROP_CATEGORIES else ch for ch in text)
    return " ".join(text.split())[:limit]


def applies_to(value: str) -> str:
    """``any`` or a document category (the shape app.classification stores)."""
    text = value.strip().lower()
    if text == ANY or _CATEGORY.fullmatch(text):
        return text
    raise InvalidWorkflow(["applies_to: usa 'any' o una categoría (letras, números, '_' o '-')"])


def validate_steps(raw: Any) -> list[dict[str, Any]]:
    """The steps of a flow in their stored shape, or :class:`InvalidWorkflow` listing every problem.

    Checks the shape only; that each user id is a member of the organization is the caller's job
    (:func:`check_members`), since it needs the database."""
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_STEPS:
        raise InvalidWorkflow([f"steps: entre 1 y {MAX_STEPS} etapas"])
    errors: list[str] = []
    steps: list[dict[str, Any]] = []
    for index, item in enumerate(raw):
        where = f"steps[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{where}: debe ser un objeto")
            continue
        unknown = set(item) - {"name", "min_role", "user_ids", "required_approvals"}
        if unknown:
            errors.append(f"{where}: campos desconocidos {sorted(unknown)}")
        name = clean_text(item.get("name"), MAX_STEP_NAME + 1)
        if not 1 <= len(name) <= MAX_STEP_NAME:
            errors.append(f"{where}.name: entre 1 y {MAX_STEP_NAME} caracteres")
        required = item.get("required_approvals", 1)
        if isinstance(required, bool) or not isinstance(required, int) or not 1 <= required <= MAX_REQUIRED:
            errors.append(f"{where}.required_approvals: entero entre 1 y {MAX_REQUIRED}")
            required = 1
        min_role = item.get("min_role")
        user_ids = item.get("user_ids")
        if (min_role is None) == (user_ids is None):
            errors.append(f"{where}: indica min_role o user_ids (uno de los dos)")
            continue
        step: dict[str, Any] = {"name": name, "required_approvals": required, "min_role": None, "user_ids": None}
        if min_role is not None:
            if min_role not in STEP_ROLES:
                errors.append(f"{where}.min_role: 'member' o 'admin'")
            step["min_role"] = min_role
        else:
            ids = _user_ids(user_ids)
            if ids is None:
                errors.append(f"{where}.user_ids: lista de 1 a {MAX_USERS_PER_STEP} ids de usuario distintos")
            elif len(ids) < required:
                errors.append(f"{where}: required_approvals no puede superar la cantidad de user_ids")
            else:
                step["user_ids"] = ids
        steps.append(step)
    if errors:
        raise InvalidWorkflow(errors)
    return steps


def _user_ids(raw: Any) -> list[str] | None:
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_USERS_PER_STEP:
        return None
    out: list[str] = []
    for value in raw:
        try:
            parsed = str(uuid.UUID(str(value)))
        except ValueError:
            return None
        if parsed in out:
            return None
        out.append(parsed)
    return out


def step_user_ids(steps: list[dict[str, Any]]) -> set[uuid.UUID]:
    return {uuid.UUID(u) for step in steps for u in (step.get("user_ids") or [])}


def may_decide(step: dict[str, Any], role: Role | None, user_id: uuid.UUID) -> bool:
    """Whether a member with ``role`` may decide ``step``. Viewers never decide."""
    if role is None or _LEVEL[role] < _LEVEL[Role.member]:
        return False
    if step.get("user_ids"):
        return str(user_id) in step["user_ids"]
    return _LEVEL[role] >= _STEP_LEVEL.get(str(step.get("min_role")), 99)


def already_involved(own: list[tuple[int, str]], step: int) -> bool:
    """Whether a person with these (step, decision) pairs on a request may not decide ``step``: they
    already decided it, or approved an earlier step (each step needs a different person)."""
    return any(s == step or (s < step and decision == "approve") for s, decision in own)


def blocked_by_separation(request: ApprovalRequest, user_id: uuid.UUID) -> bool:
    return bool(request.separation_of_duties) and request.created_by == user_id


def matching_workflows(db: Session, org_id: uuid.UUID, document: Document) -> list[ApprovalWorkflow]:
    """Active flows of the organization that apply to this document, most specific first.

    A flow of the document's own project beats an organization-wide one; a flow for the document's
    category beats one for ``any``; older first after that."""
    category = (document.category or "").lower()
    rows = db.scalars(
        select(ApprovalWorkflow)
        .where(
            ApprovalWorkflow.organization_id == org_id,
            ApprovalWorkflow.active.is_(True),
            or_(ApprovalWorkflow.project_id.is_(None), ApprovalWorkflow.project_id == document.project_id),
            or_(ApprovalWorkflow.applies_to == ANY, ApprovalWorkflow.applies_to == category),
        )
        .order_by(ApprovalWorkflow.created_at, ApprovalWorkflow.id)
    ).all()
    return sorted(rows, key=lambda w: (w.project_id is None, w.applies_to == ANY))


def applies(workflow: ApprovalWorkflow, document: Document) -> bool:
    return bool(workflow.active) and (
        workflow.project_id is None or workflow.project_id == document.project_id
    ) and workflow.applies_to in (ANY, (document.category or "").lower())


def pending_request_id(db: Session, org_id: uuid.UUID, document_id: uuid.UUID) -> uuid.UUID | None:
    return db.scalar(
        select(ApprovalRequest.id).where(
            ApprovalRequest.organization_id == org_id,
            ApprovalRequest.document_id == document_id,
            ApprovalRequest.status == PENDING,
        )
    )


def workflow_required(db: Session, org_id: uuid.UUID, document: Document) -> bool:
    """Whether the document must be signed off through an approval flow, not the one-step approval:
    it has a pending request, or an active flow of the organization applies to it."""
    return (
        pending_request_id(db, org_id, document.id) is not None
        or bool(matching_workflows(db, org_id, document))
    )


def latest_completed_run_id(db: Session, org_id: uuid.UUID, document_id: uuid.UUID) -> uuid.UUID | None:
    """The newest completed extraction run of the document (the one a request signs off)."""
    return db.scalar(
        select(ExtractionRun.id)
        .where(
            ExtractionRun.organization_id == org_id,
            ExtractionRun.document_id == document_id,
            ExtractionRun.status == RunStatus.completed,
        )
        .order_by(ExtractionRun.created_at.desc(), ExtractionRun.id.desc())
        .limit(1)
    )


def move(
    db: Session,
    request: ApprovalRequest,
    from_step: int,
    *,
    to_step: int | None = None,
    status: str | None = None,
) -> bool:
    """Move a pending request on from ``from_step``; False (nothing changed) if it is no longer there.

    The UPDATE only matches while the row still has that step and is still pending, so a decision taken
    on a state that another decision already changed cannot apply twice or skip a step."""
    now = utcnow()
    values: dict[str, Any] = {"updated_at": now}
    if to_step is not None:
        values["current_step"] = to_step
    if status is not None:
        values["status"] = status
        if status != PENDING:
            values["closed_at"] = now
    result = db.execute(
        update(ApprovalRequest)
        .where(
            ApprovalRequest.id == request.id,
            ApprovalRequest.organization_id == request.organization_id,
            ApprovalRequest.status == PENDING,
            ApprovalRequest.current_step == from_step,
        )
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    if getattr(result, "rowcount", 0) != 1:
        return False
    db.refresh(request)
    return True
