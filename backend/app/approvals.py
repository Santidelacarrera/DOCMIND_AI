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
* a new version of the document (``POST /documents/{id}/versions``) cancels its pending request at once
  (:func:`cancel_for_new_version`, audited as ``approval_request.cancelled_by_new_version``): the approvers
  saw the previous content, and if the new file fails to process no newer run ever appears, so the old run
  would still look current. A request is not opened on a run made before the document's newest version
  (:func:`run_superseded`, ``409 APPROVAL_CONTENT_CHANGED``; an automation skips with ``EXTRACTION_OUTDATED``),
  and a decision on a request whose document got a version after it was opened, or after its run was made, is
  refused (:func:`content_changed_since`, ``409 APPROVAL_CONTENT_CHANGED``);
* while a request is pending, or an active flow applies, the one-step approval
  (``/documents/{id}/review/approve``) is refused for everyone: only the flow signs off;
* the category of a document a flow applies to (or with a pending request), or of a document with no
  category yet while a flow for a specific category could apply to it (:func:`category_unsettled`), is not
  set by members or API keys: only an admin, signed in as a person, may set it, and that is audited
  (:func:`category_change`); such an uncategorized document is not signed off in one step nor sent to an
  ``any`` flow until it has a category; automatic classification (processing, reclassification) leaves it alone when
  the change would take the document to another flow or out of one (:func:`automatic_category_blocked`);
* a request is not approved once a field of the document was corrected after it was opened
  (:func:`fields_changed_since`): the approvers would sign values they did not see;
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
from datetime import datetime
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.models import (
    ApprovalRequest,
    ApprovalWorkflow,
    AuditLog,
    Document,
    DocumentVersion,
    ExtractionFieldCorrection,
    ExtractionRun,
    ProcessingJob,
    Role,
    RunStatus,
    User,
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
    if not errors:
        # Each step needs a different person (already_involved): someone named in two steps could only
        # ever decide one of them, so such a flow could never be completed.
        seen: dict[str, int] = {}
        for index, step in enumerate(steps):
            for user_id in step.get("user_ids") or []:
                if user_id in seen:
                    errors.append(
                        f"steps[{index}].user_ids: {user_id} ya está en la etapa {seen[user_id] + 1};"
                        " cada etapa la decide otra persona"
                    )
                else:
                    seen[user_id] = index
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


def workflows_for(
    db: Session, org_id: uuid.UUID, project_id: uuid.UUID, category: str | None
) -> list[ApprovalWorkflow]:
    """Active flows of the organization for a document of ``project_id`` with ``category``, most
    specific first: a flow of the project beats an organization-wide one; a flow for the category beats
    one for ``any``; older first after that."""
    wanted = (category or "").lower()
    rows = db.scalars(
        select(ApprovalWorkflow)
        .where(
            ApprovalWorkflow.organization_id == org_id,
            ApprovalWorkflow.active.is_(True),
            or_(ApprovalWorkflow.project_id.is_(None), ApprovalWorkflow.project_id == project_id),
            or_(ApprovalWorkflow.applies_to == ANY, ApprovalWorkflow.applies_to == wanted),
        )
        .order_by(ApprovalWorkflow.created_at, ApprovalWorkflow.id)
    ).all()
    return sorted(rows, key=lambda w: (w.project_id is None, w.applies_to == ANY))


def matching_workflows(db: Session, org_id: uuid.UUID, document: Document) -> list[ApprovalWorkflow]:
    """Active flows of the organization that apply to this document, most specific first."""
    return workflows_for(db, org_id, document.project_id, document.category)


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


def category_flow_possible(db: Session, org_id: uuid.UUID, project_id: uuid.UUID) -> bool:
    """Whether an active flow for a specific category (not ``any``) of the organization could apply to a
    document of ``project_id``: one of that project or an organization-wide one."""
    return (
        db.scalar(
            select(ApprovalWorkflow.id)
            .where(
                ApprovalWorkflow.organization_id == org_id,
                ApprovalWorkflow.active.is_(True),
                or_(ApprovalWorkflow.project_id.is_(None), ApprovalWorkflow.project_id == project_id),
                ApprovalWorkflow.applies_to != ANY,
            )
            .limit(1)
        )
        is not None
    )


def category_unsettled(db: Session, org_id: uuid.UUID, document: Document) -> bool:
    """Whether the flow of ``document`` is still undecided: it has no category yet (not processed, or left
    without one) and a flow for a specific category could apply to it once it has one.

    Until then nobody signs it off in one step or through an ``any`` flow, and only an admin signed in as a
    person may give it its first category by hand: otherwise a member could pick a category no flow
    applies to before the classifier puts it under one (e.g. ``invoice``) and approve it alone."""
    return not (document.category or "").strip() and category_flow_possible(db, org_id, document.project_id)


_MAX_CORRECTIONS_COMPARED = 500
# Verdicts of category_change.
CATEGORY_FREE, CATEGORY_ADMIN_OVERRIDE, CATEGORY_REFUSED = "free", "admin_override", "refused"


def category_change(db: Session, org_id: uuid.UUID, document: Document, *, admin_person: bool) -> str:
    """Whether a person or key may change (or confirm, or clear) the category of ``document``.

    The flow that applies to a document depends on its category, so changing the category of a document
    under a flow (one applies, or a request is pending) could take it to a lighter flow or out of every
    flow. Only an admin signed in as a person (``admin_person``) may do it, and the caller audits it with
    :func:`audit_category_override`; members and API keys are refused. The same holds for a document with
    no category yet while a flow for a specific category could apply to it (:func:`category_unsettled`):
    its first category decides whether that flow applies, so it is set by automatic classification or by
    an admin. A document no flow applies to (and none could) is free to change."""
    if not workflow_required(db, org_id, document) and not category_unsettled(db, org_id, document):
        return CATEGORY_FREE
    return CATEGORY_ADMIN_OVERRIDE if admin_person else CATEGORY_REFUSED


def audit_category_override(
    db: Session, org_id: uuid.UUID, document: Document, previous: str | None, user: User
) -> None:
    """Audit an admin's change of the category of a document under a flow (or of its first category while
    a flow for a specific category could apply; ``previous`` is then ``None``): from what, to what, and the
    request that was pending at that moment (it stays pending and in charge)."""
    pending = pending_request_id(db, org_id, document.id)
    db.add(
        AuditLog(
            organization_id=org_id,
            actor_id=user.id,
            action="document.category_override_under_approval",
            target_type="document",
            target_id=str(document.id),
            metadata_={
                "previous_category": previous,
                "new_category": document.category,
                "pending_request_id": str(pending) if pending else None,
            },
        )
    )


def release_category_for_new_content(
    db: Session,
    org_id: uuid.UUID,
    document: Document,
    *,
    actor_id: uuid.UUID | None,
    api_key_id: uuid.UUID | None,
) -> bool:
    """When a new version replaces the content of ``document``, let go of its category, whoever set it,
    if a flow for a specific category could apply to the document. Returns whether it was released.

    An automatic category is let go too: kept, the reprocess would treat the new content's category as a
    change of flow (:func:`automatic_category_blocked`) and keep the old one, so a contract's one-step flow
    would sign off an invoice uploaded as its new version (QA #255 3067b0b). Released, the reprocess gives
    the new content its first category.

    Whoever chose it (a member while no flow applied, or an admin under an audited override) decided on the
    previous content: kept, it would carry a category with no flow (e.g. ``otro``) over to a new content the
    classifier would put under one (e.g. ``invoice``), and the document would be signed off in one step.
    Released, the document has no category until processing classifies the new content, so the rules of
    :func:`category_unsettled` apply meanwhile (no one-step approval, no member picks it). A pending request
    is cancelled by the same upload right after this (:func:`cancel_for_new_version`); the audit row still
    names it, so both rows can be read together.
    Without such a flow nothing changes: the person's choice stays, as before. Audited with what it was,
    who uploaded the version, the pending request and the admin override that set it, if one did."""
    category = (document.category or "").strip()
    if not category:
        return False  # nothing set: processing classifies the new content as a first classification
    if not category_flow_possible(db, org_id, document.project_id):
        return False
    override = db.scalars(
        select(AuditLog)
        .where(
            AuditLog.organization_id == org_id,
            AuditLog.action == "document.category_override_under_approval",
            AuditLog.target_type == "document",
            AuditLog.target_id == str(document.id),
        )
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(1)
    ).first()
    override_id = (
        str(override.id)
        if override is not None and (override.metadata_ or {}).get("new_category") == document.category
        else None
    )
    pending = pending_request_id(db, org_id, document.id)
    db.add(
        AuditLog(
            organization_id=org_id,
            actor_id=actor_id,
            action="document.category_released_for_new_version",
            target_type="document",
            target_id=str(document.id),
            metadata_={
                "previous_category": document.category,
                "previous_source": document.category_source,
                "admin_override_audit_id": override_id,
                "pending_request_id": str(pending) if pending else None,
                "api_key_id": str(api_key_id) if api_key_id else None,
            },
        )
    )
    document.category = None
    document.category_source = None
    document.category_needs_review = False
    return True


def automatic_category_blocked(
    db: Session, org_id: uuid.UUID, document: Document, new_category: str | None
) -> bool:
    """Whether automatic classification must leave the document's category as it is.

    It must when the change would move a document out of the flow that applies to it now (to another flow
    or to none), or when a request is pending: nothing automatic changes which flow signs a document off.
    A change that keeps the same flow in charge (e.g. an ``any`` flow), that only brings a document under a
    flow for the first time, or the first classification of a document with no category, goes ahead."""
    if (new_category or "").lower() == (document.category or "").lower():
        return False
    if pending_request_id(db, org_id, document.id) is not None:
        return True
    if not document.category:
        return False  # the first classification is what decides the flow; nobody chose one before it
    current = matching_workflows(db, org_id, document)
    if not current:
        return False
    after = workflows_for(db, org_id, document.project_id, new_category)
    return not after or after[0].id != current[0].id


def audit_correction_under_request(
    db: Session,
    org_id: uuid.UUID,
    document_id: uuid.UUID,
    *,
    field_id: uuid.UUID,
    field_name: str,
    actor_id: uuid.UUID | None,
    api_key_id: uuid.UUID | None,
) -> uuid.UUID | None:
    """When a field gets a new value while the document has a pending request, record on that request who
    corrected which field (the request can no longer be approved, :func:`fields_changed_since`). Returns
    the request id, or ``None`` when nothing is pending."""
    pending = pending_request_id(db, org_id, document_id)
    if pending is None:
        return None
    db.add(
        AuditLog(
            organization_id=org_id,
            actor_id=actor_id,
            action="approval_request.fields_changed",
            target_type="approval_request",
            target_id=str(pending),
            metadata_={
                "document_id": str(document_id),
                "field_id": str(field_id),
                "field_name": field_name[:128],
                "api_key_id": str(api_key_id) if api_key_id else None,
            },
        )
    )
    return pending


def fields_changed_since(db: Session, org_id: uuid.UUID, request: ApprovalRequest) -> bool:
    """Whether a field of the request's document got a new value after the request was opened.

    A confirmation (the same value again) is not a change: it is how flagged fields get verified before
    the final approval. Bounded: more than 500 corrections since the request opened count as a change
    without comparing them one by one."""
    rows = db.execute(
        select(ExtractionFieldCorrection.previous_value, ExtractionFieldCorrection.new_value)
        .where(
            ExtractionFieldCorrection.organization_id == org_id,
            ExtractionFieldCorrection.document_id == request.document_id,
            ExtractionFieldCorrection.created_at > request.created_at,
        )
        .limit(_MAX_CORRECTIONS_COMPARED + 1)
    ).all()
    if len(rows) > _MAX_CORRECTIONS_COMPARED:
        return True
    return any(previous != new for previous, new in rows)


def cancel_if_stale(
    db: Session,
    org_id: uuid.UUID,
    document_id: uuid.UUID,
    *,
    actor_id: uuid.UUID | None,
    api_key_id: uuid.UUID | None = None,
    automation_rule_id: uuid.UUID | None = None,
) -> uuid.UUID | None:
    """Cancel the document's pending request when it can no longer be approved because a newer completed
    extraction run replaced the one it signs off (the document was reprocessed) or that run is gone. Returns
    the id of the request cancelled, or ``None`` (nothing pending, or the pending request is still current).

    Such a request only answers 409 ``APPROVAL_RUN_CHANGED`` to every approval, yet it blocked a new request
    (``APPROVAL_ALREADY_PENDING``; QA #257, reprocessing the same content). Its earlier approvals were given
    on other data, so they are not carried over. The row is locked and moved through :func:`move` like
    :func:`cancel_for_new_version`, and audited as ``approval_request.cancelled_as_stale`` with who opened the
    new request (a person, an API key, or the automation rule). It does not fire ``approval.completed``."""
    request = db.scalar(
        select(ApprovalRequest)
        .where(
            ApprovalRequest.organization_id == org_id,
            ApprovalRequest.document_id == document_id,
            ApprovalRequest.status == PENDING,
        )
        .with_for_update()
    )
    if request is None:
        return None
    latest = latest_completed_run_id(db, org_id, document_id)
    if request.extraction_run_id is not None and request.extraction_run_id == latest:
        return None
    step = request.current_step
    if not move(db, request, step, status=CANCELLED):
        return None
    db.add(
        AuditLog(
            organization_id=org_id,
            actor_id=actor_id,
            action="approval_request.cancelled_as_stale",
            target_type="approval_request",
            target_id=str(request.id),
            metadata_={
                "document_id": str(document_id),
                "step": step,
                "previous_run_id": str(request.extraction_run_id) if request.extraction_run_id else None,
                "current_run_id": str(latest) if latest else None,
                "api_key_id": str(api_key_id) if api_key_id else None,
                "automation_rule_id": str(automation_rule_id) if automation_rule_id else None,
            },
        )
    )
    return request.id


def cancel_for_new_version(
    db: Session,
    org_id: uuid.UUID,
    document_id: uuid.UUID,
    *,
    version: int,
    actor_id: uuid.UUID | None,
    api_key_id: uuid.UUID | None,
) -> uuid.UUID | None:
    """When a new version replaces the content of a document, cancel its pending request. Returns the id of
    the request cancelled, or ``None`` when nothing was pending.

    The approvers decided on the previous content. Waiting for the reprocess is not enough: if the new file
    fails to process, no newer completed run appears and the old run still looks current, so the old flow
    could still approve the previous content's data while the document already shows the new file
    (seguridad #255). The request row is locked (SELECT ... FOR UPDATE on PostgreSQL) and moved through
    :func:`move`, so a decision running at the same time either finished before (and stands) or finds the
    request cancelled. Audited as ``approval_request.cancelled_by_new_version`` with who uploaded the version
    (a person, or ``api_key_id`` for an API key), the document, the version number and the step it was on.
    Like a cancellation by hand, it does not fire ``approval.completed`` (that event is only for requests
    closed as approved or rejected)."""
    request = db.scalar(
        select(ApprovalRequest)
        .where(
            ApprovalRequest.organization_id == org_id,
            ApprovalRequest.document_id == document_id,
            ApprovalRequest.status == PENDING,
        )
        .with_for_update()
    )
    if request is None:
        return None
    step = request.current_step
    if not move(db, request, step, status=CANCELLED):
        return None  # closed meanwhile by a decision or a cancellation: nothing left to cancel
    db.add(
        AuditLog(
            organization_id=org_id,
            actor_id=actor_id,
            action="approval_request.cancelled_by_new_version",
            target_type="approval_request",
            target_id=str(request.id),
            metadata_={
                "document_id": str(document_id),
                "version": version,
                "step": step,
                "api_key_id": str(api_key_id) if api_key_id else None,
            },
        )
    )
    return request.id


def _version_after(db: Session, document_id: uuid.UUID, moment: datetime) -> bool:
    return (
        db.scalar(
            select(DocumentVersion.id)
            .where(DocumentVersion.document_id == document_id, DocumentVersion.created_at > moment)
            .limit(1)
        )
        is not None
    )


def _newest_version(db: Session, document_id: uuid.UUID) -> int | None:
    return db.scalar(select(func.max(DocumentVersion.version)).where(DocumentVersion.document_id == document_id))


def run_superseded(db: Session, org_id: uuid.UUID, document_id: uuid.UUID, run_id: uuid.UUID) -> bool:
    """Whether the extraction run read an older version of the document than its newest one, so the run's
    data come from content the document no longer shows. This happens when the new version failed to
    process, or is still processing (no newer completed run yet): the newest completed run is still the old
    content's. A request is not opened on such a run, nor is it signed off in one step (QA #262, seguridad
    #262); a run that is gone counts as superseded.

    The run's processing job records the version number it processes (``processing_jobs.document_version``,
    set by the API when it queues the job), so the comparison is between version numbers and never depends on
    a clock (QA and seguridad #264: the worker's clock, or one API replica's, could be off). Only a job without
    that number (written outside the API's paths) falls back to comparing timestamps: the job's (API clock),
    or the run's when it has no job."""
    row = db.execute(
        select(ExtractionRun.created_at, ProcessingJob.created_at, ProcessingJob.document_version)
        .outerjoin(ProcessingJob, ProcessingJob.id == ExtractionRun.job_id)
        .where(ExtractionRun.id == run_id, ExtractionRun.organization_id == org_id)
    ).first()
    if row is None:
        return True
    run_created, job_created, job_version = row
    if job_version is not None:
        newest = _newest_version(db, document_id)
        return newest is not None and int(newest) > int(job_version)
    return _version_after(db, document_id, job_created if job_created is not None else run_created)


def content_changed_since(db: Session, request: ApprovalRequest) -> bool:
    """Whether the request's document got a new version (``document_versions``) after the request was
    opened, or its extraction run read an older version than the newest (a request opened on an old run,
    after a version that failed to process; :func:`run_superseded`). :func:`cancel_for_new_version` already
    cancels a request when a version is uploaded and opening refuses a superseded run; this is the guard at
    decision time for a request that is still pending anyway (e.g. a version recorded by another path)."""
    run_exists = request.extraction_run_id is not None and db.scalar(
        select(ExtractionRun.id).where(
            ExtractionRun.id == request.extraction_run_id,
            ExtractionRun.organization_id == request.organization_id,
        )
    ) is not None
    # A run that is gone is APPROVAL_RUN_CHANGED at decision time, not a content change.
    if (
        run_exists
        and request.extraction_run_id is not None
        and run_superseded(db, request.organization_id, request.document_id, request.extraction_run_id)
    ):
        return True
    return _version_after(db, request.document_id, request.created_at)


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
