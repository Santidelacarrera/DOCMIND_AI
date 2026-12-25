"""Automatic alerts (DocuMind 2.0, M12): an organization's rules and the in-app notices they raise.

Every rule is deterministic and every notice carries its evidence (document, field, page, value).
Five kinds:

* ``field_threshold``: an indexed amount (``document_field_index.value_number``, read by the CLP rules
  of ``app.field_index``) is above or below a figure. With no field named, the amount fields of
  ``field_index.AMOUNT_*`` count.
* ``date_due``: an indexed date falls within the next N days (today included). Checked when a document
  is processed and again by the periodic run (``run_due``), since a date comes closer by itself.
* ``low_confidence``: the latest extraction has fields whose confidence is under the review threshold.
* ``new_document_category``: a processed document has a given category.
* ``failed_processing``: a processing job ended failed.

What comes from a document (file name, field name, value, page text) is data. It never chooses what a
rule does, and it only reaches a notice through ``plain()`` inside fixed templates. Notices go only to
active members of the organization who can read the document's project (``accessible_project_ids`` per
recipient). ``dedupe_key`` (rule + document + reason) makes the same finding a single notice per person.
"""

import hashlib
import logging
import re
import unicodedata
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app import field_index, rls
from app.core import settings
from app.models import (
    AlertNotification,
    AlertRule,
    Document,
    DocumentFieldIndex,
    ExtractionField,
    ExtractionRun,
    JobStatus,
    OrganizationMember,
    ProcessingJob,
    RunStatus,
    User,
    utcnow,
)
from app.project_access import accessible_project_ids

logger = logging.getLogger("docmind.alerts")

KINDS = ("field_threshold", "date_due", "low_confidence", "new_document_category", "failed_processing")
MAX_RULES_PER_ORG = 50
MAX_NOTIFICATIONS_PER_RUN = 1000
# Bounds on how much one rule may read in one evaluation, so a large organization stays cheap.
MAX_ROWS_PER_RULE = 5000
MAX_EVIDENCE_FIELDS = 10
# Date fields that count for date_due when the rule names none.
DUE_CONTAINS = ("venc", "due", "expir", "plazo")
DUE_TOKENS = ("termino", "fin", "hasta", "end")

_FIELD_NAME = re.compile(r"^[a-z0-9_. \-áéíóúñü]{1,64}$")
_CATEGORY = re.compile(r"^[a-z0-9_\-áéíóúñü]{1,64}$")
_DROP_CATEGORIES = {"Cc", "Cf", "Co", "Cs", "Zl", "Zp"}
_OP_TEXT = {"gt": "mayor que", "gte": "mayor o igual a", "lt": "menor que", "lte": "menor o igual a"}


# ---------------------------------------------------------------------------------------------- params


def _field_name(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.strip().lower().split())
    if not cleaned:
        return None
    if not _FIELD_NAME.match(cleaned):
        raise ValueError("field must be 1-64 letters, digits, spaces, '.', '_' or '-'")
    return cleaned


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FieldThresholdParams(_Params):
    field: str | None = Field(default=None, max_length=64)
    op: Literal["gt", "gte", "lt", "lte"]
    amount: float = Field(ge=0, le=1e15)

    @field_validator("field")
    @classmethod
    def _check_field(cls, value: str | None) -> str | None:
        return _field_name(value)


class DateDueParams(_Params):
    field: str | None = Field(default=None, max_length=64)
    days: int = Field(ge=0, le=365)

    @field_validator("field")
    @classmethod
    def _check_field(cls, value: str | None) -> str | None:
        return _field_name(value)


class LowConfidenceParams(_Params):
    threshold: float | None = Field(default=None, gt=0, le=1)
    min_fields: int = Field(default=1, ge=1, le=50)


class NewCategoryParams(_Params):
    category: str = Field(min_length=1, max_length=64)

    @field_validator("category")
    @classmethod
    def _category(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not _CATEGORY.match(cleaned):
            raise ValueError("category must be 1-64 letters, digits, '_' or '-'")
        return cleaned


class FailedProcessingParams(_Params):
    pass


_PARAMS: dict[str, type[_Params]] = {
    "field_threshold": FieldThresholdParams,
    "date_due": DateDueParams,
    "low_confidence": LowConfidenceParams,
    "new_document_category": NewCategoryParams,
    "failed_processing": FailedProcessingParams,
}


class InvalidParams(ValueError):
    """The params of a rule do not fit its kind. ``errors`` is safe to return to the client."""

    def __init__(self, errors: list[dict[str, Any]]) -> None:
        super().__init__("invalid alert params")
        self.errors = errors


def validate_params(kind: str, params: dict[str, Any] | None) -> dict[str, Any]:
    """The normalized params of a rule, or ``InvalidParams``. Unknown keys are refused."""
    model = _PARAMS.get(kind)
    if model is None:
        raise InvalidParams([{"loc": ["kind"], "msg": f"kind must be one of {', '.join(KINDS)}"}])
    try:
        parsed = model.model_validate(params or {})
    except ValidationError as exc:
        raise InvalidParams(
            [{"loc": ["params", *[str(p) for p in e["loc"]]], "msg": e["msg"]} for e in exc.errors()]
        ) from None
    return parsed.model_dump(exclude_none=True)


# --------------------------------------------------------------------------------------------- text


def plain(value: Any, limit: int = 80) -> str:
    """A value from a document, reduced to one short line of plain text for a notice.

    Control, format (bidirectional overrides, zero-width) and private-use characters go; whitespace
    collapses; the guillemets that frame values in the templates become plain quotes; long values are
    cut. The result is text, never markup: the web app renders it as text."""
    text = unicodedata.normalize("NFKC", "" if value is None else str(value))
    text = "".join(" " if unicodedata.category(ch) in _DROP_CATEGORIES else ch for ch in text)
    text = " ".join(text.replace("«", '"').replace("»", '"').split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def clp(amount: float) -> str:
    whole = round(amount)
    return ("-" if whole < 0 else "") + "$" + f"{abs(whole):,}".replace(",", ".")


def _snippet(text: str | None) -> str | None:
    return plain(text, 200) if text else None


# ------------------------------------------------------------------------------------------ findings


def today_cl() -> date:
    """Today's date in Chile (due dates are Chilean calendar days); UTC if the zone data is missing."""
    try:
        return datetime.now(ZoneInfo("America/Santiago")).date()
    except ZoneInfoNotFoundError:
        return datetime.now(UTC).date()


@dataclass
class Finding:
    """One reason for a rule to fire on one document, with what backs it."""

    reason: str
    title: str
    body: str
    evidence: list[dict[str, Any]] = field(default_factory=list)
    detail: dict[str, Any] = field(default_factory=dict)


def _index_rows(db: Session, document: Document) -> list[tuple[DocumentFieldIndex, ExtractionField]]:
    return [
        (row, source)
        for row, source in db.execute(
            select(DocumentFieldIndex, ExtractionField)
            .join(ExtractionField, ExtractionField.id == DocumentFieldIndex.field_id)
            .where(
                DocumentFieldIndex.organization_id == document.organization_id,
                DocumentFieldIndex.document_id == document.id,
            )
            .order_by(DocumentFieldIndex.field_name)
            .limit(MAX_ROWS_PER_RULE)
        ).all()
    ]


def _field_evidence(document: Document, row: DocumentFieldIndex, source: ExtractionField) -> dict[str, Any]:
    return {
        "document_id": str(document.id),
        "filename": plain(document.filename, 120),
        "field": plain(row.field_name, 64),
        "page": source.page_number,
        "value": plain(source.value, 120),
        "snippet": _snippet(source.source_text),
    }


def _amount_field(name: str, wanted: str | None) -> bool:
    if wanted is not None:
        return name == wanted
    return field_index.name_matches(name, field_index.AMOUNT_CONTAINS, field_index.AMOUNT_TOKENS)


def _due_field(name: str, wanted: str | None) -> bool:
    if wanted is not None:
        return name == wanted
    return field_index.name_matches(name, DUE_CONTAINS, DUE_TOKENS)


def _compare(value: float, op: str, amount: float) -> bool:
    return {"gt": value > amount, "gte": value >= amount, "lt": value < amount, "lte": value <= amount}[op]


def _field_threshold(db: Session, rule: AlertRule, document: Document) -> list[Finding]:
    params = rule.params
    out: list[Finding] = []
    for row, source in _index_rows(db, document):
        if row.value_number is None or not _amount_field(row.field_name, params.get("field")):
            continue
        if not _compare(row.value_number, params["op"], float(params["amount"])):
            continue
        evidence = _field_evidence(document, row, source)
        out.append(Finding(
            reason=f"{row.field_name}={row.value_number:g}",
            title=f"Alerta de monto: {plain(rule.name, 80)}",
            body=(
                f"El campo «{evidence['field']}» de «{evidence['filename']}» vale {clp(row.value_number)}, "
                f"{_OP_TEXT[params['op']]} {clp(float(params['amount']))}."
            ),
            evidence=[evidence],
            detail={"amount": row.value_number, "op": params["op"], "threshold": params["amount"]},
        ))
    return out


def _date_due(db: Session, rule: AlertRule, document: Document, today: date) -> list[Finding]:
    params = rule.params
    out: list[Finding] = []
    for row, source in _index_rows(db, document):
        if row.value_date is None or not _due_field(row.field_name, params.get("field")):
            continue
        days = (row.value_date - today).days
        if not 0 <= days <= int(params["days"]):
            continue
        evidence = _field_evidence(document, row, source)
        when = "hoy" if days == 0 else ("mañana" if days == 1 else f"en {days} días")
        out.append(Finding(
            reason=f"{row.field_name}={row.value_date.isoformat()}",
            title=f"Vencimiento próximo: {plain(rule.name, 80)}",
            body=(
                f"El campo «{evidence['field']}» de «{evidence['filename']}» vence el "
                f"{row.value_date.strftime('%d-%m-%Y')} ({when})."
            ),
            evidence=[evidence],
            detail={"due_date": row.value_date.isoformat(), "days_left": days},
        ))
    return out


def _latest_run(db: Session, document: Document) -> ExtractionRun | None:
    return db.scalar(
        select(ExtractionRun)
        .where(
            ExtractionRun.organization_id == document.organization_id,
            ExtractionRun.document_id == document.id,
            ExtractionRun.status == RunStatus.completed,
        )
        .order_by(ExtractionRun.created_at.desc())
        .limit(1)
    )


def _low_confidence(db: Session, rule: AlertRule, document: Document) -> list[Finding]:
    run = _latest_run(db, document)
    if run is None:
        return []
    threshold = float(rule.params.get("threshold") or settings().confidence_review_threshold)
    fields = db.scalars(
        select(ExtractionField)
        .where(ExtractionField.extraction_run_id == run.id)
        .order_by(ExtractionField.name)
    ).all()
    low = [f for f in fields if f.confidence is not None and f.confidence < threshold]
    if len(low) < int(rule.params.get("min_fields", 1)):
        return []
    evidence = [
        {
            "document_id": str(document.id),
            "filename": plain(document.filename, 120),
            "field": plain(f.name, 64),
            "page": f.page_number,
            "value": plain(f.value, 120),
            "confidence": round(float(f.confidence or 0.0), 4),
            "snippet": _snippet(f.source_text),
        }
        for f in low[:MAX_EVIDENCE_FIELDS]
    ]
    names = ", ".join(plain(f.name, 64) for f in low[:5]) + ("…" if len(low) > 5 else "")
    return [Finding(
        reason=f"run:{run.id}",
        title=f"Extracción con confianza baja: {plain(rule.name, 80)}",
        body=(
            f"{len(low)} campo(s) de «{plain(document.filename, 120)}» quedaron bajo la confianza "
            f"{threshold:.2f}: {names}."
        ),
        evidence=evidence,
        detail={"threshold": threshold, "low_fields": len(low), "extraction_run_id": str(run.id)},
    )]


def _new_category(rule: AlertRule, document: Document) -> list[Finding]:
    category = (document.category or "").strip().lower()
    if not category or category != rule.params["category"]:
        return []
    filename = plain(document.filename, 120)
    return [Finding(
        reason=f"category:{category}",
        title=f"Nuevo documento de categoría {plain(category, 64)}",
        body=f"Llegó «{filename}», clasificado como «{plain(category, 64)}» (regla «{plain(rule.name, 80)}»).",
        evidence=[{"document_id": str(document.id), "filename": filename, "category": plain(category, 64)}],
        detail={"category": category},
    )]


def _failed(rule: AlertRule, document: Document, job: ProcessingJob | None) -> list[Finding]:
    if job is None or job.status != JobStatus.failed or job.document_id != document.id:
        return []
    filename = plain(document.filename, 120)
    code = plain(job.failure_code or "PROCESSING_FAILED", 64)
    return [Finding(
        reason=f"job:{job.id}",
        title=f"Falló el procesamiento: {plain(rule.name, 80)}",
        body=f"No se pudo procesar «{filename}» (código {code}).",
        evidence=[{"document_id": str(document.id), "filename": filename, "job_id": str(job.id),
                   "failure_code": code}],
        detail={"job_id": str(job.id), "failure_code": code},
    )]


def _latest_job(db: Session, document: Document) -> ProcessingJob | None:
    return db.scalar(
        select(ProcessingJob)
        .where(ProcessingJob.organization_id == document.organization_id, ProcessingJob.document_id == document.id)
        .order_by(ProcessingJob.created_at.desc())
        .limit(1)
    )


def evaluate_rule(
    db: Session, rule: AlertRule, document: Document, *, today: date | None = None,
    job: ProcessingJob | None = None,
) -> list[Finding]:
    """What ``rule`` finds in ``document`` now. Saves nothing (``POST /alerts/rules/{id}/test`` uses it)."""
    if rule.organization_id != document.organization_id or document.deleted_at is not None:
        return []
    if rule.project_id is not None and rule.project_id != document.project_id:
        return []
    if rule.kind == "field_threshold":
        return _field_threshold(db, rule, document)
    if rule.kind == "date_due":
        return _date_due(db, rule, document, today or today_cl())
    if rule.kind == "low_confidence":
        return _low_confidence(db, rule, document)
    if rule.kind == "new_document_category":
        return _new_category(rule, document)
    if rule.kind == "failed_processing":
        return _failed(rule, document, job if job is not None else _latest_job(db, document))
    return []


# -------------------------------------------------------------------------------------- notification


def dedupe_key(rule_id: uuid.UUID, document_id: uuid.UUID | None, reason: str) -> str:
    return hashlib.sha256(f"{rule_id}|{document_id}|{reason}".encode()).hexdigest()


@dataclass
class Run:
    """One evaluation pass: the notice budget and the recipients looked up so far."""

    remaining: int = MAX_NOTIFICATIONS_PER_RUN
    created: int = 0
    _readers: dict[tuple[uuid.UUID, uuid.UUID], list[uuid.UUID]] = field(default_factory=dict)
    _access: dict[tuple[uuid.UUID, uuid.UUID], set[uuid.UUID]] = field(default_factory=dict)

    def readers(self, db: Session, org_id: uuid.UUID, project_id: uuid.UUID) -> list[uuid.UUID]:
        """Active members of the organization who may read this project, each checked as themselves."""
        key = (org_id, project_id)
        if key not in self._readers:
            people = db.scalars(
                select(User)
                .join(OrganizationMember, OrganizationMember.user_id == User.id)
                .where(OrganizationMember.organization_id == org_id, User.is_active.is_(True))
                .order_by(User.id)
            ).all()
            allowed = []
            for person in people:
                access_key = (org_id, person.id)
                if access_key not in self._access:
                    self._access[access_key] = set(accessible_project_ids(db, org_id, person))
                if project_id in self._access[access_key]:
                    allowed.append(person.id)
            self._readers[key] = allowed
        return self._readers[key]


def notify(db: Session, rule: AlertRule, document: Document, findings: Iterable[Finding], run: Run) -> int:
    """Store one notice per finding and reader, skipping what was already told. Returns notices made."""
    made = 0
    readers = run.readers(db, rule.organization_id, document.project_id)
    if not readers:
        return 0
    for finding in findings:
        if run.remaining <= 0:
            break
        key = dedupe_key(rule.id, document.id, finding.reason)
        told = set(db.scalars(
            select(AlertNotification.user_id).where(
                AlertNotification.organization_id == rule.organization_id,
                AlertNotification.rule_id == rule.id,
                AlertNotification.dedupe_key == key,
            )
        ).all())
        payload = {
            "kind": rule.kind,
            "rule_name": plain(rule.name, 120),
            "document_id": str(document.id),
            "project_id": str(document.project_id),
            "evidence": finding.evidence,
            **finding.detail,
        }
        for user_id in readers:
            if user_id in told:
                continue
            if run.remaining <= 0:
                break
            db.add(AlertNotification(
                organization_id=rule.organization_id,
                rule_id=rule.id,
                user_id=user_id,
                document_id=document.id,
                title=finding.title[:200],
                body=finding.body[:500],
                payload=payload,
                dedupe_key=key,
            ))
            run.remaining -= 1
            run.created += 1
            made += 1
    if made:
        db.flush()
    return made


def _active_rules(db: Session, document: Document, kinds: Sequence[str]) -> list[AlertRule]:
    return list(db.scalars(
        select(AlertRule)
        .where(
            AlertRule.organization_id == document.organization_id,
            AlertRule.active.is_(True),
            AlertRule.kind.in_(kinds),
            (AlertRule.project_id.is_(None)) | (AlertRule.project_id == document.project_id),
        )
        .order_by(AlertRule.created_at, AlertRule.id)
        .limit(MAX_RULES_PER_ORG)
    ).all())


def evaluate_document(
    db: Session, document: Document, *, failed_job: ProcessingJob | None = None,
    today: date | None = None, run: Run | None = None,
) -> int:
    """Raise the notices the organization's active rules find in ``document``. Returns notices made.

    Called after an extraction is stored (every kind but ``failed_processing``) or, with
    ``failed_job``, after a job failed (``failed_processing`` only). The caller commits."""
    if document.deleted_at is not None:
        return 0
    run = run or Run()
    kinds = ("failed_processing",) if failed_job is not None else tuple(k for k in KINDS if k != "failed_processing")
    made = 0
    for rule in _active_rules(db, document, kinds):
        findings = evaluate_rule(db, rule, document, today=today, job=failed_job)
        if findings:
            made += notify(db, rule, document, findings, run)
        if run.remaining <= 0:
            break
    return made


def run_due(db: Session, org_id: uuid.UUID, *, today: date | None = None, run: Run | None = None) -> int:
    """The periodic pass for ``date_due``: every live document of one organization whose indexed date
    falls inside an active rule's window. Notices already made are skipped. The caller commits."""
    today = today or today_cl()
    run = run or Run()
    rules = db.scalars(
        select(AlertRule)
        .where(AlertRule.organization_id == org_id, AlertRule.active.is_(True), AlertRule.kind == "date_due")
        .order_by(AlertRule.created_at, AlertRule.id)
        .limit(MAX_RULES_PER_ORG)
    ).all()
    made = 0
    for rule in rules:
        if run.remaining <= 0:
            break
        horizon = today + timedelta(days=int(rule.params.get("days", 0)))
        query = (
            # EXISTS rather than JOIN + DISTINCT: PostgreSQL has no equality for the JSON columns of
            # documents, so SELECT DISTINCT over the whole row fails there.
            select(Document)
            .where(
                Document.organization_id == org_id,
                Document.deleted_at.is_(None),
                exists(
                    select(DocumentFieldIndex.id).where(
                        DocumentFieldIndex.document_id == Document.id,
                        DocumentFieldIndex.organization_id == org_id,
                        DocumentFieldIndex.value_date >= today,
                        DocumentFieldIndex.value_date <= horizon,
                    )
                ),
            )
            .order_by(Document.id)
            .limit(MAX_ROWS_PER_RULE)
        )
        if rule.project_id is not None:
            query = query.where(Document.project_id == rule.project_id)
        for document in db.scalars(query).all():
            findings = _date_due(db, rule, document, today)
            if findings:
                made += notify(db, rule, document, findings, run)
            if run.remaining <= 0:
                break
    return made


# ------------------------------------------------------------------------------------- worker hooks


def _in_org(org_id: uuid.UUID, work: Any) -> int:
    """Run ``work(db)`` in its own transaction scoped to one organization; never raises.

    Alerts are a side effect: a failure here is logged and never touches the job that triggered it."""
    from app.db import SessionLocal

    token = rls.CURRENT_ORG.set(str(org_id))
    try:
        with SessionLocal.begin() as db:
            return int(work(db))
    except Exception:
        logger.exception("alert evaluation failed", extra={"organization_id": str(org_id)})
        return 0
    finally:
        rls.CURRENT_ORG.reset(token)


def after_extraction(org_id: uuid.UUID, document_id: uuid.UUID) -> int:
    def work(db: Session) -> int:
        document = db.scalar(
            select(Document).where(Document.id == document_id, Document.organization_id == org_id)
        )
        return evaluate_document(db, document) if document is not None else 0

    return _in_org(org_id, work)


def after_failure(org_id: uuid.UUID, document_id: uuid.UUID, job_id: uuid.UUID) -> int:
    def work(db: Session) -> int:
        document = db.scalar(
            select(Document).where(Document.id == document_id, Document.organization_id == org_id)
        )
        job = db.scalar(
            select(ProcessingJob).where(ProcessingJob.id == job_id, ProcessingJob.organization_id == org_id)
        )
        if document is None or job is None:
            return 0
        return evaluate_document(db, document, failed_job=job)

    return _in_org(org_id, work)


def run_due_everywhere(today: date | None = None) -> dict[str, int]:
    """Beat task body: the date_due pass for every organization with an active date_due rule.

    The organizations are listed with the system session (every tenant); each one is then evaluated in
    its own transaction under its own RLS context. One budget of notices for the whole run."""
    from app.db import SystemSessionLocal

    with SystemSessionLocal() as db:
        orgs = list(db.scalars(
            select(AlertRule.organization_id)
            .where(AlertRule.active.is_(True), AlertRule.kind == "date_due")
            .distinct()
        ).all())
    run = Run()
    for org_id in orgs:
        if run.remaining <= 0:
            break
        _in_org(org_id, lambda db, org=org_id: run_due(db, org, today=today, run=run))
    return {"organizations": len(orgs), "notifications": run.created}


def mark_read(db: Session, notification: AlertNotification) -> None:
    if notification.read_at is None:
        notification.read_at = utcnow()
