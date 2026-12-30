"""Event automations (DocuMind 2.0, M18): "when <event>, if <conditions>, do <actions>".

An organization's admins write rules (``AutomationRule``). Everything a rule can say comes from a closed
vocabulary, validated here on every write:

* **Events** (:data:`EVENTS`): ``document.processed`` (an extraction was stored), ``document.failed`` (a
  processing job ended failed), ``extraction.corrected`` (a person changed an extracted value),
  ``classification.changed`` (a person changed a document's category) and ``approval.completed`` (a
  multi-step approval request closed as approved or rejected). Each is fired by the code where it
  already happens, after that code committed, in a transaction of its own (:func:`fire`): an automation
  can never undo, delay or break the work that raised the event.
* **Conditions** (all must hold): the document's ``category``, its ``project``, an indexed ``field``
  (``document_field_index``) compared with a number, a date or an exact text, ``low_confidence`` of the
  latest extraction, and (``approval.completed`` only) the ``approval_outcome``. Comparisons are plain
  equality and order: there is no regular expression and no user expression anywhere.
* **Actions** (:data:`ACTION_TYPES`): ``add_tag``, ``set_category``, ``request_approval`` (opens an
  approval request with app.approvals) and ``send_webhook`` (hands the event to a webhook *already
  registered* in the organization, through the existing signed, SSRF-checked dispatcher; a rule never
  holds a URL).

What a document says is data. It never chooses what a rule does: the rule only compares stored,
normalized values. Loops are impossible by construction: an event caused by an automation carries its
origin and ``depth`` 1, and events at :data:`MAX_DEPTH` or deeper run no rule. Each occurrence of an
event runs each rule at most once (``automation_runs`` unique rule + ``dedupe_key``).

Every action that changes something writes an ``audit_logs`` row (``automation.<action>``, actor empty,
``metadata.automation_rule_id`` and the rule's name, the document, the event, old and new values) inside the
action's own savepoint, so a change never lacks its record and a rolled-back or skipped action leaves none.
``automation_runs`` is purged after ``AUTOMATION_RUN_RETENTION_DAYS``; ``audit_logs`` is not, so it is the
lasting trace of which rule did what (seguridad, mejora 152).

No in-app notice action: ``alert_notifications.rule_id`` is a required reference to ``alert_rules``,
so an automation could only raise one by pretending to be an alert rule. That is left out on purpose.
"""

import datetime as dt
import hashlib
import logging
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import approvals, classification, field_index, plans, rls
from app.core import settings
from app.models import (
    ApprovalRequest,
    ApprovalWorkflow,
    AuditLog,
    AutomationRule,
    AutomationRun,
    Document,
    DocumentFieldIndex,
    ExtractionField,
    ExtractionRun,
    JobStatus,
    ProcessingJob,
    RunStatus,
    Webhook,
    utcnow,
)

logger = logging.getLogger("docmind.automations")

DOCUMENT_PROCESSED = "document.processed"
DOCUMENT_FAILED = "document.failed"
EXTRACTION_CORRECTED = "extraction.corrected"
CLASSIFICATION_CHANGED = "classification.changed"
APPROVAL_COMPLETED = "approval.completed"
EVENTS = (DOCUMENT_PROCESSED, DOCUMENT_FAILED, EXTRACTION_CORRECTED, CLASSIFICATION_CHANGED, APPROVAL_COMPLETED)
CONDITION_TYPES = ("category", "project", "field", "low_confidence", "approval_outcome")
ACTION_TYPES = ("add_tag", "set_category", "request_approval", "send_webhook")

MAX_ACTIVE_RULES = 20
MAX_RULES_PER_ORG = 100
MAX_CONDITIONS = 10
MAX_ACTIONS = 10
# An event raised by an automation has depth 1; nothing at this depth or deeper runs a rule.
MAX_DEPTH = 1
MAX_TAGS = 20
MAX_DETAIL = 300
ORIGIN = "automation"
OK, SKIPPED, FAILED = "ok", "skipped", "failed"

_FIELD_NAME = re.compile(r"^[a-z0-9_. \-áéíóúñü]{1,64}$")
_TAG = re.compile(r"^[a-z0-9_ \-áéíóúñü]{1,40}$")


# ------------------------------------------------------------------------------------------ validation


class InvalidRule(ValueError):
    """A rule that cannot be stored. ``errors`` is safe to return to the client."""

    def __init__(self, errors: list[dict[str, Any]]) -> None:
        super().__init__("invalid automation rule")
        self.errors = errors


def _category(value: str) -> str:
    try:
        return classification.clean_category(value)
    except classification.RuleError:
        raise ValueError("category: 1-64 lowercase letters, digits, '_' or '-'") from None


class _Item(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CategoryCondition(_Item):
    type: Literal["category"]
    equals: str = Field(min_length=1, max_length=64)

    @field_validator("equals")
    @classmethod
    def _equals(cls, value: str) -> str:
        return _category(value)


class ProjectCondition(_Item):
    type: Literal["project"]
    project_id: uuid.UUID


class FieldCondition(_Item):
    """An indexed field compared with exactly one of a number, a date or a text (text: eq / ne only)."""

    type: Literal["field"]
    field: str = Field(min_length=1, max_length=64)
    op: Literal["eq", "ne", "gt", "gte", "lt", "lte"]
    number: float | None = Field(default=None, ge=-1e15, le=1e15)
    date: dt.date | None = None
    text: str | None = Field(default=None, min_length=1, max_length=256)

    @field_validator("field")
    @classmethod
    def _field(cls, value: str) -> str:
        cleaned = " ".join(value.strip().lower().split())
        if not _FIELD_NAME.match(cleaned):
            raise ValueError("field must be 1-64 letters, digits, spaces, '.', '_' or '-'")
        return cleaned

    @model_validator(mode="after")
    def _one_value(self) -> "FieldCondition":
        given = [v for v in (self.number, self.date, self.text) if v is not None]
        if len(given) != 1:
            raise ValueError("give exactly one of number, date or text")
        if self.text is not None:
            if self.op not in ("eq", "ne"):
                raise ValueError("text compares only with eq or ne")
            if field_index.normalize_text(self.text) is None:
                raise ValueError("text must not be blank")
        return self


class LowConfidenceCondition(_Item):
    type: Literal["low_confidence"]
    threshold: float | None = Field(default=None, gt=0, le=1)
    min_fields: int = Field(default=1, ge=1, le=50)


class ApprovalOutcomeCondition(_Item):
    type: Literal["approval_outcome"]
    equals: Literal["approved", "rejected"]


class AddTagAction(_Item):
    type: Literal["add_tag"]
    tag: str = Field(min_length=1, max_length=40)

    @field_validator("tag")
    @classmethod
    def _tag(cls, value: str) -> str:
        cleaned = " ".join(value.strip().lower().split())
        if not _TAG.match(cleaned):
            raise ValueError("tag must be 1-40 letters, digits, spaces, '_' or '-'")
        return cleaned


class SetCategoryAction(_Item):
    type: Literal["set_category"]
    category: str = Field(min_length=1, max_length=64)

    @field_validator("category")
    @classmethod
    def _category(cls, value: str) -> str:
        return _category(value)


class RequestApprovalAction(_Item):
    type: Literal["request_approval"]
    workflow_id: uuid.UUID | None = None


class SendWebhookAction(_Item):
    type: Literal["send_webhook"]
    webhook_id: uuid.UUID


_CONDITIONS: dict[str, type[_Item]] = {
    "category": CategoryCondition,
    "project": ProjectCondition,
    "field": FieldCondition,
    "low_confidence": LowConfidenceCondition,
    "approval_outcome": ApprovalOutcomeCondition,
}
_ACTIONS: dict[str, type[_Item]] = {
    "add_tag": AddTagAction,
    "set_category": SetCategoryAction,
    "request_approval": RequestApprovalAction,
    "send_webhook": SendWebhookAction,
}


def _items(
    kind: str, raw: Any, models: dict[str, type[_Item]], limit: int, errors: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        errors.append({"loc": [kind], "msg": "must be a list"})
        return []
    if len(raw) > limit:
        errors.append({"loc": [kind], "msg": f"at most {limit}"})
        return []
    out: list[dict[str, Any]] = []
    for index, item in enumerate(raw):
        model = models.get(str(item.get("type"))) if isinstance(item, dict) else None
        if model is None:
            errors.append({"loc": [kind, index, "type"], "msg": f"type must be one of {', '.join(models)}"})
            continue
        try:
            parsed = model.model_validate(item)
        except ValidationError as exc:
            errors.extend(
                {"loc": [kind, index, *[str(p) for p in e["loc"]]], "msg": e["msg"]} for e in exc.errors()
            )
            continue
        out.append(parsed.model_dump(mode="json", exclude_none=True))
    return out


def validate_rule(event: str, conditions: Any, actions: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The normalized conditions and actions of a rule, or :class:`InvalidRule` listing every problem.

    Checks the shape only; that a project, flow or webhook named by the rule belongs to the organization
    is the caller's job (:func:`references` lists them), since it needs the database."""
    errors: list[dict[str, Any]] = []
    if event not in EVENTS:
        errors.append({"loc": ["event"], "msg": f"event must be one of {', '.join(EVENTS)}"})
    conds = _items("conditions", conditions, _CONDITIONS, MAX_CONDITIONS, errors)
    acts = _items("actions", actions, _ACTIONS, MAX_ACTIONS, errors)
    if not acts and not any(e["loc"][0] == "actions" for e in errors):
        errors.append({"loc": ["actions"], "msg": f"between 1 and {MAX_ACTIONS} actions"})
    if event != APPROVAL_COMPLETED and any(c["type"] == "approval_outcome" for c in conds):
        errors.append({"loc": ["conditions"], "msg": "approval_outcome only applies to approval.completed"})
    if errors:
        raise InvalidRule(errors)
    return conds, acts


@dataclass
class References:
    projects: set[uuid.UUID] = field(default_factory=set)
    workflows: set[uuid.UUID] = field(default_factory=set)
    webhooks: set[uuid.UUID] = field(default_factory=set)


def references(conditions: list[dict[str, Any]], actions: list[dict[str, Any]]) -> References:
    """Every project, approval flow and webhook a (validated) rule names."""
    refs = References()
    for cond in conditions:
        if cond["type"] == "project":
            refs.projects.add(uuid.UUID(cond["project_id"]))
    for action in actions:
        if action["type"] == "request_approval" and action.get("workflow_id"):
            refs.workflows.add(uuid.UUID(action["workflow_id"]))
        elif action["type"] == "send_webhook":
            refs.webhooks.add(uuid.UUID(action["webhook_id"]))
    return refs


# ------------------------------------------------------------------------------------------ conditions


@dataclass
class Event:
    """One occurrence of an event on one document.

    ``occurrence`` names what happened (the job, the correction, the request...): together with the rule,
    document and event it makes the dedupe key. ``depth`` is 0 for what people and processing do and
    ``depth + 1`` for what an automation's action causes; ``origin`` names that automation."""

    name: str
    organization_id: uuid.UUID
    document_id: uuid.UUID
    occurrence: str
    depth: int = 0
    origin: str | None = None
    approval_outcome: str | None = None


@dataclass
class Check:
    index: int
    type: str
    matched: bool
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {"index": self.index, "type": self.type, "matched": self.matched, "reason": self.reason}


def _compare(value: Any, op: str, wanted: Any) -> bool:
    if op == "eq":
        return bool(value == wanted)
    if op == "ne":
        return bool(value != wanted)
    if op == "gt":
        return bool(value > wanted)
    if op == "gte":
        return bool(value >= wanted)
    if op == "lt":
        return bool(value < wanted)
    return bool(value <= wanted)


def _field_rows(db: Session, document: Document, name: str) -> list[DocumentFieldIndex]:
    return list(db.scalars(
        select(DocumentFieldIndex)
        .where(
            DocumentFieldIndex.organization_id == document.organization_id,
            DocumentFieldIndex.document_id == document.id,
            DocumentFieldIndex.field_name == name,
        )
        .limit(50)
    ).all())


def _field(db: Session, cond: dict[str, Any], document: Document) -> tuple[bool, str]:
    rows = _field_rows(db, document, cond["field"])
    if not rows:
        return False, "FIELD_MISSING"
    op = cond["op"]
    for row in rows:
        if "number" in cond:
            if row.value_number is not None and _compare(row.value_number, op, float(cond["number"])):
                return True, "FIELD_MATCH"
        elif "date" in cond:
            if row.value_date is not None and _compare(row.value_date, op, dt.date.fromisoformat(cond["date"])):
                return True, "FIELD_MATCH"
        elif row.value_text is not None and _compare(row.value_text, op, field_index.normalize_text(cond["text"])):
            return True, "FIELD_MATCH"
    return False, "FIELD_NO_MATCH"


def _low_confidence(db: Session, cond: dict[str, Any], document: Document) -> tuple[bool, str]:
    run_id = db.scalar(
        select(ExtractionRun.id)
        .where(
            ExtractionRun.organization_id == document.organization_id,
            ExtractionRun.document_id == document.id,
            ExtractionRun.status == RunStatus.completed,
        )
        .order_by(ExtractionRun.created_at.desc(), ExtractionRun.id.desc())
        .limit(1)
    )
    if run_id is None:
        return False, "NO_EXTRACTION"
    threshold = float(cond.get("threshold") or settings().confidence_review_threshold)
    confidences = db.scalars(
        select(ExtractionField.confidence).where(ExtractionField.extraction_run_id == run_id)
    ).all()
    low = sum(1 for c in confidences if c is not None and c < threshold)
    return (True, "LOW_CONFIDENCE") if low >= int(cond.get("min_fields", 1)) else (False, "CONFIDENCE_OK")


def check_conditions(db: Session, rule: AutomationRule, document: Document, event: Event | None) -> list[Check]:
    """Each condition of ``rule`` against ``document`` now (all must match). Saves nothing."""
    out: list[Check] = []
    for index, cond in enumerate(rule.conditions or []):
        kind = cond.get("type", "")
        if kind == "category":
            matched = (document.category or "").strip().lower() == cond["equals"]
            reason = "CATEGORY_MATCH" if matched else "CATEGORY_DIFFERENT"
        elif kind == "project":
            matched = str(document.project_id) == cond["project_id"]
            reason = "PROJECT_MATCH" if matched else "PROJECT_DIFFERENT"
        elif kind == "field":
            matched, reason = _field(db, cond, document)
        elif kind == "low_confidence":
            matched, reason = _low_confidence(db, cond, document)
        elif kind == "approval_outcome":
            outcome = event.approval_outcome if event is not None else None
            matched = outcome == cond["equals"]
            reason = "OUTCOME_MATCH" if matched else ("OUTCOME_UNKNOWN" if outcome is None else "OUTCOME_DIFFERENT")
        else:
            matched, reason = False, "UNKNOWN_CONDITION"
        out.append(Check(index, kind, matched, reason))
    return out


def applies(rule: AutomationRule, document: Document) -> bool:
    return (
        rule.organization_id == document.organization_id
        and document.deleted_at is None
        and (rule.project_id is None or rule.project_id == document.project_id)
    )


def describe_actions(rule: AutomationRule) -> list[dict[str, Any]]:
    """What the actions would do, for a dry run. Names ids only, never a URL."""
    return [dict(action) for action in rule.actions or []]


# --------------------------------------------------------------------------------------------- actions


@dataclass
class Outcome:
    type: str
    status: str
    code: str


@dataclass
class _Context:
    event: Event
    rule: AutomationRule | None = None
    after_commit: list[Callable[[], None]] = field(default_factory=list)


def _rule_metadata(ctx: _Context, document: Document) -> dict[str, Any]:
    """What every audit row written for an automation carries: the rule (id and name, kept after the rule
    and its runs are deleted), the document and the event that ran it. Identifiers and rule settings only,
    never what the document says."""
    assert ctx.rule is not None
    return {
        "automation_rule_id": str(ctx.rule.id),
        "automation_rule_name": ctx.rule.name,
        "document_id": str(document.id),
        "event": ctx.event.name,
    }


def _audit(
    db: Session, ctx: _Context, document: Document, action: str, target_type: str, target_id: str,
    **values: Any,
) -> None:
    """Record a change an automation made (mejora 152), in the caller's savepoint: rolled back with it.

    The actor is empty, as for every automatic change (an automation is nobody); ``automation_rule_id`` says
    which rule it was. Written only when the action really changed something: an action that ends skipped,
    changes nothing (already tagged, same category, already pending) or fails and is rolled back leaves none."""
    db.add(AuditLog(
        organization_id=document.organization_id, actor_id=None, action=f"{ORIGIN}.{action}",
        target_type=target_type, target_id=target_id, metadata_={**_rule_metadata(ctx, document), **values},
    ))


def _add_tag(db: Session, action: dict[str, Any], document: Document, ctx: _Context) -> Outcome:
    tags = list(document.tags or [])
    if action["tag"] in tags:
        return Outcome("add_tag", OK, "ALREADY_TAGGED")
    if len(tags) >= MAX_TAGS:
        return Outcome("add_tag", SKIPPED, "TAG_LIMIT")
    document.tags = sorted({*tags, action["tag"]})
    _audit(db, ctx, document, "add_tag", "document", str(document.id), tag=action["tag"])
    return Outcome("add_tag", OK, "TAGGED")


def _set_category(db: Session, action: dict[str, Any], document: Document, ctx: _Context) -> Outcome:
    # A person's category is never replaced, exactly as processing and reclassification behave.
    if not classification.may_replace(document.category, document.category_source):
        return Outcome("set_category", SKIPPED, "MANUAL_CATEGORY_KEPT")
    if document.category == action["category"]:
        return Outcome("set_category", OK, "UNCHANGED")
    # Nothing automatic changes which approval flow signs a document off (same rule as processing).
    if approvals.automatic_category_blocked(db, document.organization_id, document, action["category"]):
        return Outcome("set_category", SKIPPED, "APPROVAL_FLOW_KEPT")
    previous, previous_source = document.category, document.category_source
    document.category = action["category"]
    # Stored as an automatic category (org_rule): processing and reclassification may replace it later,
    # and the document leaves the classification review queue.
    document.category_source = classification.SOURCE_ORG_RULE
    document.category_needs_review = False
    _audit(
        db, ctx, document, "set_category", "document", str(document.id),
        previous_category=previous, previous_category_source=previous_source,
        category=document.category, category_source=document.category_source,
    )
    event = ctx.event
    caused = Event(
        CLASSIFICATION_CHANGED, event.organization_id, document.id, f"auto:{uuid.uuid4()}",
        depth=event.depth + 1, origin=f"{ORIGIN}:{ctx.rule.id if ctx.rule is not None else ''}",
    )

    def follow_up() -> None:
        fire(caused)

    ctx.after_commit.append(follow_up)
    return Outcome("set_category", OK, "CATEGORY_SET")


def _request_approval(db: Session, action: dict[str, Any], document: Document, ctx: _Context) -> Outcome:
    org_id = document.organization_id
    # Without a category nobody knows yet which flow signs the document off (M13): open nothing.
    if approvals.category_unsettled(db, org_id, document):
        return Outcome("request_approval", SKIPPED, "APPROVAL_CATEGORY_REQUIRED")
    workflow: ApprovalWorkflow | None
    if action.get("workflow_id"):
        workflow = db.scalar(
            select(ApprovalWorkflow).where(
                ApprovalWorkflow.id == uuid.UUID(action["workflow_id"]), ApprovalWorkflow.organization_id == org_id
            )
        )
        if workflow is None:
            return Outcome("request_approval", FAILED, "APPROVAL_WORKFLOW_NOT_FOUND")
        if not approvals.applies(workflow, document):
            return Outcome("request_approval", FAILED, "APPROVAL_WORKFLOW_NOT_APPLICABLE")
        candidates = approvals.matching_workflows(db, org_id, document)
        override = not candidates or candidates[0].id != workflow.id
    else:
        candidates = approvals.matching_workflows(db, org_id, document)
        if not candidates:
            return Outcome("request_approval", FAILED, "NO_APPROVAL_WORKFLOW")
        workflow = candidates[0]
        override = False
    rule_id = ctx.rule.id if ctx.rule is not None else None
    # A request signs off one completed extraction run: without one (a failed document, say) it could
    # never be approved, so none is opened.
    run_id = approvals.latest_completed_run_id(db, org_id, document.id)
    if run_id is None:
        return Outcome("request_approval", SKIPPED, "NO_EXTRACTION")
    # The newest version has no completed run (it failed, as on document.failed): the newest run is the
    # previous content's, which the document no longer shows, so no request is opened on it.
    if approvals.run_superseded(db, org_id, document.id, run_id):
        return Outcome("request_approval", SKIPPED, "EXTRACTION_OUTDATED")
    # Only now, when a new request will be opened, is a request left behind by a reprocess (its run is no
    # longer the newest, so it can never be approved) cancelled (audited), in this same savepoint, so that
    # this rule opens one on the current extraction instead of ALREADY_PENDING. Cancelling it before the
    # checks above left the document with no request at all when the rule then skipped (seguridad, nota 146).
    approvals.cancel_if_stale(db, org_id, document.id, actor_id=None, automation_rule_id=rule_id)
    if approvals.pending_request_id(db, org_id, document.id) is not None:
        return Outcome("request_approval", OK, "ALREADY_PENDING")
    now = utcnow()
    # created_by stays empty: an automation is nobody, so separation of duties excludes no person.
    item = ApprovalRequest(
        organization_id=org_id, workflow_id=workflow.id, document_id=document.id,
        extraction_run_id=run_id, status=approvals.PENDING, current_step=0,
        steps=list(workflow.steps), separation_of_duties=workflow.separation_of_duties, created_by=None,
        created_at=now, updated_at=now,
    )
    db.add(item)
    db.flush()
    opened = {"workflow_id": str(workflow.id), "extraction_run_id": str(run_id)}
    if override:
        # The rule names a flow other than the one that applies to the document (an admin wrote the rule):
        # audited as for an admin's override when opening by hand (seguridad y QA #257). That row is this
        # change's record (with the rule, its name and the event), so no second automation.request_approval
        # row is written for the same request (mejora 152).
        db.add(AuditLog(
            organization_id=org_id, actor_id=None, action="approval_request.workflow_override",
            target_type="approval_request", target_id=str(item.id),
            metadata_={
                **_rule_metadata(ctx, document),
                **opened,
                "expected_workflow_id": str(candidates[0].id) if candidates else None,
            },
        ))
    else:
        _audit(db, ctx, document, "request_approval", "approval_request", str(item.id), **opened)
    return Outcome("request_approval", OK, "APPROVAL_REQUESTED")


def webhook_payload(rule: AutomationRule, document: Document, event: Event) -> dict[str, Any]:
    """Ids and names only: nothing a document says leaves the organization through a rule."""
    return {
        "origin": ORIGIN,
        "automation_rule_id": str(rule.id),
        "event": event.name,
        "document_id": str(document.id),
        "project_id": str(document.project_id),
        "occurred_at": utcnow().isoformat(),
    }


def _send_webhook(db: Session, action: dict[str, Any], document: Document, ctx: _Context) -> Outcome:
    org_id = document.organization_id
    webhook = db.scalar(
        select(Webhook).where(Webhook.id == uuid.UUID(action["webhook_id"]), Webhook.organization_id == org_id)
    )
    if webhook is None:
        return Outcome("send_webhook", FAILED, "WEBHOOK_NOT_FOUND")
    if not webhook.active:
        return Outcome("send_webhook", SKIPPED, "WEBHOOK_INACTIVE")
    if not plans.has_feature(db, org_id, "webhooks"):
        return Outcome("send_webhook", SKIPPED, "PLAN_FEATURE_NOT_INCLUDED")
    assert ctx.rule is not None
    payload = webhook_payload(ctx.rule, document, ctx.event)
    webhook_id, event_name = str(webhook.id), f"{ORIGIN}.{ctx.event.name}"

    def enqueue() -> None:
        from app import worker

        worker.dispatch_automation_webhook.delay(str(org_id), webhook_id, event_name, payload)

    ctx.after_commit.append(enqueue)
    # Records that the rule handed the event to this webhook (queued once this transaction commits); each
    # delivery attempt and its result go to the webhook's delivery log, as for every webhook.
    _audit(db, ctx, document, "send_webhook", "webhook", webhook_id, webhook_event=event_name)
    return Outcome("send_webhook", OK, "WEBHOOK_QUEUED")


_HANDLERS: dict[str, Callable[[Session, dict[str, Any], Document, _Context], Outcome]] = {
    "add_tag": _add_tag,
    "set_category": _set_category,
    "request_approval": _request_approval,
    "send_webhook": _send_webhook,
}


def _run_actions(db: Session, rule: AutomationRule, document: Document, ctx: _Context) -> list[Outcome]:
    """Every action of ``rule`` in its own savepoint: one that fails is rolled back alone."""
    outcomes: list[Outcome] = []
    ctx.rule = rule
    for action in rule.actions or []:
        handler = _HANDLERS.get(str(action.get("type")))
        if handler is None:
            outcomes.append(Outcome(str(action.get("type")), FAILED, "UNKNOWN_ACTION"))
            continue
        pending_callbacks = len(ctx.after_commit)
        try:
            # Rolling the savepoint back also expires what the action changed on the document.
            with db.begin_nested():
                outcome = handler(db, action, document, ctx)
                if outcome.status == FAILED:
                    raise _Rollback(outcome)
        except _Rollback as stop:
            outcome = stop.outcome
            del ctx.after_commit[pending_callbacks:]
        except Exception:
            logger.exception("automation action failed", extra={"rule_id": str(rule.id), "action": action.get("type")})
            del ctx.after_commit[pending_callbacks:]
            outcome = Outcome(str(action.get("type")), FAILED, "ACTION_ERROR")
        outcomes.append(outcome)
    ctx.rule = None
    return outcomes


class _Rollback(Exception):
    def __init__(self, outcome: Outcome) -> None:
        super().__init__(outcome.code)
        self.outcome = outcome


def summarize(outcomes: list[Outcome]) -> tuple[str, str]:
    """The run's status (failed if any action failed, ok if any ran, else skipped) and its short detail."""
    if any(o.status == FAILED for o in outcomes):
        status = FAILED
    elif any(o.status == OK for o in outcomes):
        status = OK
    else:
        status = SKIPPED
    detail = "; ".join(f"{o.type}:{o.code}" for o in outcomes)
    return status, detail[:MAX_DETAIL]


# ------------------------------------------------------------------------------------------- dispatch


def dedupe_key(rule_id: uuid.UUID, event: Event) -> str:
    return hashlib.sha256(f"{rule_id}|{event.document_id}|{event.name}|{event.occurrence}".encode()).hexdigest()


def active_rules(db: Session, document: Document, event_name: str) -> list[AutomationRule]:
    return list(db.scalars(
        select(AutomationRule)
        .where(
            AutomationRule.organization_id == document.organization_id,
            AutomationRule.active.is_(True),
            AutomationRule.event == event_name,
            (AutomationRule.project_id.is_(None)) | (AutomationRule.project_id == document.project_id),
        )
        .order_by(AutomationRule.created_at, AutomationRule.id)
        .limit(MAX_ACTIVE_RULES)
    ).all())


def run_rules(db: Session, event: Event, ctx: _Context) -> int:
    """Run every active rule of the organization for ``event``. Returns runs recorded. The caller commits."""
    document = db.scalar(
        select(Document).where(Document.id == event.document_id, Document.organization_id == event.organization_id)
    )
    if document is None or document.deleted_at is not None:
        return 0
    made = 0
    for rule in active_rules(db, document, event.name):
        if not applies(rule, document):
            continue
        key = dedupe_key(rule.id, event)
        run = AutomationRun(
            organization_id=event.organization_id, rule_id=rule.id, document_id=document.id,
            event=event.name, status=SKIPPED, dedupe_key=key, created_at=utcnow(),
        )
        # The run row is taken first: a second delivery of the same occurrence meets the unique key and
        # runs nothing.
        try:
            with db.begin_nested():
                db.add(run)
                db.flush()
        except IntegrityError:
            continue
        checks = check_conditions(db, rule, document, event)
        failed = [c for c in checks if not c.matched]
        if failed:
            run.status = SKIPPED
            run.detail = ("conditions: " + ", ".join(f"{c.type}:{c.reason}" for c in failed))[:MAX_DETAIL]
        else:
            run.status, run.detail = summarize(_run_actions(db, rule, document, ctx))
        made += 1
    db.flush()
    return made


def fire(event: Event) -> int:
    """Run the organization's automations for one event, in a transaction of its own. Never raises.

    Called after the code that raised the event committed. Webhook deliveries and events caused by an
    action are only started after this transaction commits."""
    if event.name not in EVENTS:
        return 0
    if event.depth >= MAX_DEPTH:
        logger.info("automation event not run (caused by an automation)",
                    extra={"event": event.name, "origin": event.origin})
        return 0
    from app.db import SessionLocal

    ctx = _Context(event)
    token = rls.CURRENT_ORG.set(str(event.organization_id))
    try:
        with SessionLocal.begin() as db:
            made = run_rules(db, event, ctx)
    except Exception:
        logger.exception("automation run failed", extra={"organization_id": str(event.organization_id)})
        return 0
    finally:
        rls.CURRENT_ORG.reset(token)
    for callback in ctx.after_commit:
        try:
            callback()
        except Exception:
            logger.warning("automation follow-up failed", extra={"event": event.name})
    return made


def emit(
    name: str, organization_id: uuid.UUID, document_id: uuid.UUID, occurrence: Any, *,
    approval_outcome: str | None = None,
) -> int:
    """Hook for the code where an event happens (depth 0). Never raises."""
    try:
        return fire(Event(
            name, organization_id, document_id, str(occurrence), approval_outcome=approval_outcome,
        ))
    except Exception:  # pragma: no cover - fire() already catches; this guards the Event construction
        logger.exception("automation hook failed")
        return 0


# ------------------------------------------------------------------------------------------ retention

# A job that can still run (queued, processing...) may still emit document.processed / document.failed.
_FINISHED_JOB_STATUSES = (JobStatus.completed, JobStatus.failed, JobStatus.cancelled)
PURGE_BATCH = 5000


def purge_runs(db: Session, organization_id: uuid.UUID, cutoff: dt.datetime, *, batch: int = PURGE_BATCH) -> int:
    """Delete one organization's automation runs created before ``cutoff`` (QA, nota 147). Returns how many.

    A run is the history of a rule meeting an event, and also the dedupe record that keeps a redelivered
    occurrence from running the rule twice (:func:`dedupe_key`). Every occurrence is emitted once, right
    after the change that raises it commits (a job reaching completed or failed, a correction, a decision,
    a category change); only a processing job can raise its event again, while it has not finished (a
    retry or the recovery of a stuck job). So the runs of a document that still has an unfinished job are
    kept whatever their age: the dedupe may still need them. Deleted in batches, this organization only."""
    unfinished = select(ProcessingJob.document_id).where(
        ProcessingJob.organization_id == organization_id,
        ProcessingJob.status.not_in(_FINISHED_JOB_STATUSES),
    )
    removed = 0
    while True:
        ids = list(db.scalars(
            select(AutomationRun.id)
            .where(
                AutomationRun.organization_id == organization_id,
                AutomationRun.created_at < cutoff,
                (AutomationRun.document_id.is_(None)) | (AutomationRun.document_id.not_in(unfinished)),
            )
            .limit(batch)
        ).all())
        if not ids:
            return removed
        db.execute(
            delete(AutomationRun)
            .where(AutomationRun.organization_id == organization_id, AutomationRun.id.in_(ids))
            .execution_options(synchronize_session=False)
        )
        removed += len(ids)
        if len(ids) < batch:
            return removed
