"""Configurable classification per organization (DocuMind 2.0, M3): rules, a dry run, the review queue
and reclassification. The decision itself lives in app.classification.

Reading rules and the queue needs read access; creating, changing or deleting rules and reclassifying
need an administrator (API keys are refused there: ``membership`` with ``Role.admin`` and no scope).
Confirming a document's category needs the same write access as PATCH /documents/{id}/metadata.
Everything is filtered by the validated organization and, for documents, by the caller's visible
projects; a rule or document of another organization answers 404, like one that does not exist.
"""

import time
import uuid
from collections.abc import Sequence
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import api_support, approvals, automations, classification
from app.api_support import audit
from app.core import settings
from app.db import get_db
from app.ingestion import formats
from app.models import ClassificationRule, Document, DocumentPage, Role, User, utcnow
from app.project_access import accessible_project_ids, require_document, require_project
from app.rate_limit import enforce
from app.security import ApiPrincipal, current_user, membership

router = APIRouter()

RECLASSIFY_MAX = 2000
# Wall-clock budget of one reclassification call: with the largest rule set allowed, one document can take
# a fraction of a second, so a call stops early (has_more, next_offset) instead of holding the request.
RECLASSIFY_SECONDS = 20.0
_PAGE_BATCH = 200
REVIEW_PAGE_MAX = 100
# Request-level bounds only (the real limits are checked by app.classification, with stable error codes).
_Keyword = Annotated[str, Field(max_length=500)]


class RuleInput(BaseModel):
    category: str = Field(max_length=200)
    label: str = Field(max_length=500)
    keywords: list[_Keyword] = Field(max_length=200)
    min_hits: int = 1
    priority: int = 0
    active: bool = True


class RulePatch(BaseModel):
    category: str | None = Field(default=None, max_length=200)
    label: str | None = Field(default=None, max_length=500)
    keywords: list[_Keyword] | None = Field(default=None, max_length=200)
    min_hits: int | None = None
    priority: int | None = None
    active: bool | None = None


class ProposedRule(BaseModel):
    category: str = Field(max_length=200)
    label: str = Field(default="", max_length=500)
    keywords: list[_Keyword] = Field(max_length=200)
    min_hits: int = 1
    priority: int = 0
    # The stored rule this proposal would replace (editing), if any.
    rule_id: uuid.UUID | None = None


class TestInput(BaseModel):
    document_id: uuid.UUID
    rule: ProposedRule | None = None


class ReviewInput(BaseModel):
    category: str = Field(max_length=200)


class ReclassifyInput(BaseModel):
    project_id: uuid.UUID | None = None
    offset: int = Field(default=0, ge=0, le=10_000_000)
    # Documents whose category predates M3 (no recorded source) may have been chosen by a person; they are
    # only reclassified when the administrator asks for it.
    include_unknown_source: bool = False


def _invalid(exc: classification.RuleError) -> HTTPException:
    return HTTPException(422, exc.code)


def _rule_out(rule: ClassificationRule) -> dict[str, Any]:
    return {
        "id": str(rule.id),
        "category": rule.category,
        "label": rule.label,
        "keywords": list(rule.keywords or []),
        "min_hits": rule.min_hits,
        "priority": rule.priority,
        "active": bool(rule.active),
        "created_at": rule.created_at,
        "updated_at": rule.updated_at,
    }


def _org_rule(db: Session, org_id: uuid.UUID, rule_id: uuid.UUID) -> ClassificationRule:
    rule = db.scalar(
        select(ClassificationRule).where(
            ClassificationRule.id == rule_id, ClassificationRule.organization_id == org_id
        )
    )
    if rule is None:
        raise HTTPException(404, "CLASSIFICATION_RULE_NOT_FOUND")
    return rule


def _category_taken(db: Session, org_id: uuid.UUID, category: str, except_id: uuid.UUID | None = None) -> bool:
    query = select(ClassificationRule.id).where(
        ClassificationRule.organization_id == org_id, ClassificationRule.category == category
    )
    if except_id is not None:
        query = query.where(ClassificationRule.id != except_id)
    return db.scalar(query) is not None


def _first_pages(db: Session, document_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, tuple[list[str], bool]]:
    """The first pages' text of each document (and whether OCR read any of them), in one query."""
    out: dict[uuid.UUID, tuple[list[str], bool]] = {}
    if not document_ids:
        return out
    rows = db.execute(
        select(DocumentPage.document_id, DocumentPage.page_number, DocumentPage.text, DocumentPage.ocr_used)
        .where(
            DocumentPage.document_id.in_(list(document_ids)),
            DocumentPage.page_number <= classification.PAGES_LOOKED_AT,
        )
        .order_by(DocumentPage.document_id, DocumentPage.page_number.asc())
    ).all()
    for doc_id, _number, text, ocr_used in rows:
        pages, ocr = out.get(doc_id, ([], False))
        pages.append(text or "")
        out[doc_id] = (pages, ocr or bool(ocr_used))
    return out


def _classify_document(
    db: Session, org_id: uuid.UUID, doc: Document, pages: list[str], ocr_used: bool,
    rules: Sequence[classification.Rule],
) -> classification.Classification:
    return classification.classify(
        db,
        org_id,
        doc.filename,
        pages,
        format_name=formats.format_from_mime(doc.mime_type),
        ocr_used=ocr_used,
        tables_detected=int(doc.tables_detected or 0),
        rules=rules,
    )


@router.get("/api/v1/classification/rules")
def list_rules(
    organization_id: str,
    request: Request,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """The organization's rules (active or not) and the built-in categories used when none matches."""
    enforce(request, "classification_read", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    rules = db.scalars(
        select(ClassificationRule)
        .where(ClassificationRule.organization_id == org_id)
        .order_by(ClassificationRule.priority.desc(), ClassificationRule.category.asc())
    ).all()
    return {
        "rules": [_rule_out(r) for r in rules],
        "builtin_categories": classification.builtin_categories(),
        "limits": {
            "max_rules": classification.MAX_RULES_PER_ORG,
            "max_keywords": classification.MAX_KEYWORDS,
            "max_keyword_chars": classification.MAX_KEYWORD_CHARS,
            "min_hits": list(classification.MIN_HITS_RANGE),
            "priority": list(classification.PRIORITY_RANGE),
        },
    }


@router.post("/api/v1/classification/rules", status_code=201)
def create_rule(
    organization_id: str,
    payload: RuleInput,
    request: Request,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    enforce(request, "classification_rules", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.admin)
    try:
        category = classification.clean_category(payload.category)
        label = classification.clean_label(payload.label)
        keywords = classification.clean_keywords(payload.keywords)
        min_hits = classification.clean_min_hits(payload.min_hits)
        priority = classification.clean_priority(payload.priority)
    except classification.RuleError as exc:
        raise _invalid(exc) from None
    if min_hits > len(keywords):
        raise HTTPException(422, "CLASSIFICATION_MIN_HITS_ABOVE_KEYWORDS")
    count = db.scalar(
        select(func.count()).select_from(ClassificationRule).where(ClassificationRule.organization_id == org_id)
    ) or 0
    if count >= classification.MAX_RULES_PER_ORG:
        raise HTTPException(409, "CLASSIFICATION_RULE_LIMIT")
    if _category_taken(db, org_id, category):
        raise HTTPException(409, "CLASSIFICATION_RULE_EXISTS")
    now = utcnow()
    rule = ClassificationRule(
        organization_id=org_id,
        category=category,
        label=label,
        keywords=keywords,
        min_hits=min_hits,
        priority=priority,
        active=payload.active,
        created_by=user.id if isinstance(user, User) else None,
        created_at=now,
        updated_at=now,
    )
    db.add(rule)
    try:
        db.flush()
    except IntegrityError:  # a concurrent request created the same category
        db.rollback()
        raise HTTPException(409, "CLASSIFICATION_RULE_EXISTS") from None
    audit(db, "classification.rule_create", "classification_rule", str(rule.id), user, org_id)
    db.commit()
    return _rule_out(rule)


@router.patch("/api/v1/classification/rules/{rule_id}")
def update_rule(
    rule_id: uuid.UUID,
    organization_id: str,
    payload: RulePatch,
    request: Request,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    enforce(request, "classification_rules", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.admin)
    rule = _org_rule(db, org_id, rule_id)
    try:
        category = classification.clean_category(payload.category) if payload.category is not None else rule.category
        label = classification.clean_label(payload.label) if payload.label is not None else rule.label
        keywords = (
            classification.clean_keywords(payload.keywords) if payload.keywords is not None else list(rule.keywords)
        )
        min_hits = classification.clean_min_hits(payload.min_hits) if payload.min_hits is not None else rule.min_hits
        priority = classification.clean_priority(payload.priority) if payload.priority is not None else rule.priority
    except classification.RuleError as exc:
        raise _invalid(exc) from None
    if min_hits > len(keywords):
        raise HTTPException(422, "CLASSIFICATION_MIN_HITS_ABOVE_KEYWORDS")
    if category != rule.category and _category_taken(db, org_id, category, except_id=rule.id):
        raise HTTPException(409, "CLASSIFICATION_RULE_EXISTS")
    rule.category, rule.label, rule.keywords = category, label, keywords
    rule.min_hits, rule.priority = min_hits, priority
    if payload.active is not None:
        rule.active = payload.active
    rule.updated_at = utcnow()
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "CLASSIFICATION_RULE_EXISTS") from None
    audit(db, "classification.rule_update", "classification_rule", str(rule.id), user, org_id)
    db.commit()
    return _rule_out(rule)


@router.delete("/api/v1/classification/rules/{rule_id}", status_code=204)
def delete_rule(
    rule_id: uuid.UUID,
    organization_id: str,
    request: Request,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Delete a rule. Documents it classified keep their category until reprocessed or reclassified."""
    enforce(request, "classification_rules", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.admin)
    rule = _org_rule(db, org_id, rule_id)
    db.delete(rule)
    audit(db, "classification.rule_delete", "classification_rule", str(rule_id), user, org_id)
    db.commit()
    return Response(status_code=204)


@router.post("/api/v1/classification/test")
def test_rules(
    organization_id: str,
    payload: TestInput,
    request: Request,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Dry run on one visible document: what the current rules (or the current rules with ``rule``
    added or replacing the one it edits) would decide, and which keywords matched. Nothing is saved."""
    enforce(request, "classification_test", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    doc = require_document(db, org_id, user, payload.document_id)
    rules = classification.active_rules(db, org_id)
    proposed_out: dict[str, Any] | None = None
    if payload.rule is not None:
        try:
            proposed = classification.Rule(
                category=classification.clean_category(payload.rule.category),
                keywords=tuple(classification.clean_keywords(payload.rule.keywords)),
                min_hits=classification.clean_min_hits(payload.rule.min_hits),
                priority=classification.clean_priority(payload.rule.priority),
                label=" ".join(payload.rule.label.split())[: classification.MAX_LABEL_CHARS],
                rule_id=payload.rule.rule_id,
            )
        except classification.RuleError as exc:
            raise _invalid(exc) from None
        rules = [
            r for r in rules
            if r.category != proposed.category and (proposed.rule_id is None or r.rule_id != proposed.rule_id)
        ] + [proposed]
    pages, ocr_used = _first_pages(db, [doc.id]).get(doc.id, ([], False))
    result = _classify_document(db, org_id, doc, pages, ocr_used, rules)
    if payload.rule is not None:
        text = classification.searchable_text(doc.filename, pages)
        matched = [k for k in rules[-1].keywords if k in text]
        proposed_out = {
            "category": rules[-1].category,
            "hits": len(matched),
            "min_hits": rules[-1].min_hits,
            "matched_keywords": matched,
            "reaches_min_hits": bool(matched) and len(matched) >= rules[-1].min_hits,
            "wins": result.source == classification.SOURCE_ORG_RULE and result.category == rules[-1].category,
        }
    audit(db, "classification.test", "document", str(doc.id), user, org_id)
    db.commit()
    return {
        "document_id": str(doc.id),
        "filename": doc.filename,
        "current": {
            "category": doc.category,
            "source": doc.category_source,
            "needs_review": bool(doc.category_needs_review),
        },
        "result": result.as_dict(),
        "proposed_rule": proposed_out,
        "pages_looked_at": len(pages),
        "manual_kept": doc.category_source == classification.SOURCE_MANUAL,
    }


@router.get("/api/v1/classification/review")
def review_queue(
    organization_id: str,
    request: Request,
    project_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=REVIEW_PAGE_MAX),
    offset: int = Query(default=0, ge=0, le=10_000_000),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Live documents of the caller's visible projects whose category is uncertain, newest first."""
    enforce(request, "classification_read", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    visible = accessible_project_ids(db, org_id, user)
    if project_id is not None:
        visible = [p for p in visible if p == project_id]
    if not visible:
        return {"items": [], "total": 0, "limit": limit, "offset": offset, "next_offset": None}
    conditions = (
        Document.organization_id == org_id,
        Document.project_id.in_(visible),
        Document.deleted_at.is_(None),
        Document.category_needs_review.is_(True),
    )
    total = db.scalar(select(func.count()).select_from(Document).where(*conditions)) or 0
    docs = db.scalars(
        select(Document)
        .where(*conditions)
        .order_by(Document.created_at.desc(), Document.id.asc())
        .offset(offset)
        .limit(limit)
    ).all()
    items = [
        {
            "document_id": str(d.id),
            "filename": d.filename,
            "project_id": str(d.project_id),
            "category": d.category,
            "category_source": d.category_source,
            "tags": list(d.tags or []),
            "created_at": d.created_at,
        }
        for d in docs
    ]
    next_offset = offset + len(items) if offset + len(items) < total else None
    return {"items": items, "total": total, "limit": limit, "offset": offset, "next_offset": next_offset}


@router.post("/api/v1/classification/review/{document_id}")
def resolve_review(
    document_id: uuid.UUID,
    organization_id: str,
    payload: ReviewInput,
    request: Request,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Confirm or change a document's category. It becomes a person's choice: never replaced again."""
    enforce(request, "classification_review", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    member = membership(org_id, user, db, Role.member, scope="documents:write")
    doc = require_document(db, org_id, user, document_id, write=True)
    try:
        category = classification.clean_category(payload.category)
    except classification.RuleError as exc:
        raise _invalid(exc) from None
    # M13: the category decides which approval flow signs the document off. Under a flow (one applies, or
    # a request is pending), or with no category yet while a flow for a specific category could apply, only
    # an admin signed in as a person confirms or changes it, audited apart.
    is_admin_person = isinstance(user, User) and member is not None and member.role in (Role.owner, Role.admin)
    verdict = approvals.category_change(db, org_id, doc, admin_person=is_admin_person)
    if verdict == approvals.CATEGORY_REFUSED:
        raise HTTPException(409, "APPROVAL_WORKFLOW_REQUIRED")
    previous = doc.category
    doc.category = category
    doc.category_source = classification.SOURCE_MANUAL
    doc.category_needs_review = False
    audit(
        db,
        "document.category_confirm" if previous == category else "document.category_change",
        "document",
        str(doc.id),
        user,
        org_id,
    )
    if verdict == approvals.CATEGORY_ADMIN_OVERRIDE:
        assert isinstance(user, User)
        approvals.audit_category_override(db, org_id, doc, previous, user)
    db.commit()
    if previous != category:
        # Automations (M18), after the commit, in their own transaction.
        automations.emit(automations.CLASSIFICATION_CHANGED, org_id, doc.id, uuid.uuid4())
        db.refresh(doc)
    return {
        "document_id": str(doc.id),
        "category": doc.category,
        "category_source": doc.category_source,
        "category_needs_review": False,
        "previous_category": previous,
    }


@router.post("/api/v1/classification/reclassify")
def reclassify(
    organization_id: str,
    request: Request,
    payload: ReclassifyInput = ReclassifyInput(),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Re-apply the current rules to up to 2000 live, processed documents (oldest first). Manual categories
    are never touched. Call again with ``next_offset`` while ``has_more`` is true."""
    enforce(request, "classification_reclassify", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.admin)
    visible = accessible_project_ids(db, org_id, user)
    if payload.project_id is not None:
        require_project(db, org_id, user, payload.project_id)
        visible = [p for p in visible if p == payload.project_id]
    eligible = or_(
        Document.category_source.is_(None),
        Document.category_source != classification.SOURCE_MANUAL,
    )
    docs: list[Document] = []
    has_more = False
    if visible:
        found = db.scalars(
            select(Document)
            .where(
                Document.organization_id == org_id,
                Document.project_id.in_(visible),
                Document.deleted_at.is_(None),
                eligible,
            )
            .order_by(Document.created_at.asc(), Document.id.asc())
            .offset(payload.offset)
            .limit(RECLASSIFY_MAX + 1)
        ).all()
        has_more = len(found) > RECLASSIFY_MAX
        docs = list(found[:RECLASSIFY_MAX])
    rules = classification.active_rules(db, org_id)
    changed = skipped_unprocessed = skipped_unknown_source = skipped_approval_flow = to_review = processed = 0
    deadline = time.monotonic() + RECLASSIFY_SECONDS
    for start in range(0, len(docs), _PAGE_BATCH):
        if time.monotonic() > deadline:
            break
        batch = docs[start : start + _PAGE_BATCH]
        pages_by_doc = _first_pages(db, [d.id for d in batch])
        for doc in batch:
            if time.monotonic() > deadline:
                break
            processed += 1
            if not classification.may_replace(
                doc.category, doc.category_source, include_unknown_source=payload.include_unknown_source
            ):
                skipped_unknown_source += 1
                continue
            if doc.id not in pages_by_doc and doc.page_count is None:
                skipped_unprocessed += 1  # never processed: processing will classify it
                continue
            # A processed document with no text pages is still classified by its file name.
            pages, ocr_used = pages_by_doc.get(doc.id, ([], False))
            result = _classify_document(db, org_id, doc, pages, ocr_used, rules)
            if approvals.automatic_category_blocked(db, org_id, doc, result.category):
                # M13: a bulk run never moves a document to another approval flow (or out of one), nor one
                # with a pending request. An admin changes it one by one (audited) if it is really wrong.
                skipped_approval_flow += 1
                continue
            if result.needs_review:
                to_review += 1
            new = (result.category, result.source, result.needs_review)
            if (doc.category, doc.category_source, bool(doc.category_needs_review)) != new:
                doc.category, doc.category_source, doc.category_needs_review = new
                changed += 1
    if processed < len(docs):
        has_more = True  # stopped by the time budget
    audit(db, "classification.reclassify", "organization", str(org_id), user, org_id)
    db.commit()
    return {
        "processed": processed,
        "changed": changed,
        "needs_review": to_review,
        "skipped_unprocessed": skipped_unprocessed,
        "skipped_unknown_source": skipped_unknown_source,
        "skipped_approval_flow": skipped_approval_flow,
        "has_more": has_more,
        "next_offset": payload.offset + processed if has_more else None,
        "limit": RECLASSIFY_MAX,
    }
