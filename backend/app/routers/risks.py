"""Contractual-risk endpoints (DocuMind 2.0, module M21): deterministic, source-cited findings."""

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import api_support, contract_risk
from app.api_support import audit, content_disposition
from app.core import settings
from app.db import get_db
from app.models import DocumentPage, User
from app.project_access import require_document
from app.rate_limit import enforce
from app.security import ApiPrincipal, current_user, membership

router = APIRouter()


@router.get("/api/v1/contract-risks/categories")
def contract_risk_categories(
    organization_id: str,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Categories and severities the detector accepts, with labels and the fixed disclaimer."""
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    return contract_risk.catalog()


@router.get("/api/v1/documents/{document_id}/contract-risks", response_model=None)
def document_contract_risks(
    document_id: uuid.UUID,
    organization_id: str,
    request: Request,
    categories: str | None = Query(default=None, max_length=500),
    min_severity: str | None = Query(default=None, max_length=20),
    format: Literal["json", "csv", "xlsx"] = Query(default="json"),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any] | Response:
    """Contractual risks of one processed document: category, severity, literal clause, page and
    offsets. ``categories`` is a comma-separated list of category ids (default: all) and
    ``min_severity`` the lowest severity returned (``baja``, ``media`` or ``alta``)."""
    enforce(request, "contract_risks", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    try:
        criteria = contract_risk.parse_criteria(categories, min_severity)
    except contract_risk.CriteriaError as exc:
        raise HTTPException(422, exc.code) from None
    doc = require_document(db, org_id, user, document_id)
    pages = [
        text or ""
        for text in db.scalars(
            select(DocumentPage.text)
            .where(DocumentPage.document_id == doc.id)
            .order_by(DocumentPage.page_number.asc())
        ).all()
    ]
    if not pages:
        raise HTTPException(409, "DOCUMENT_NOT_PROCESSED")
    if not any(p.strip() for p in pages):
        raise HTTPException(422, "DOCUMENT_HAS_NO_TEXT")

    report = {
        "document_id": str(doc.id),
        "filename": doc.filename,
        **contract_risk.analyze(
            pages, categories=criteria.categories, min_severity=criteria.min_severity
        ),
    }
    audit(db, "document.contract_risks", "document", str(doc.id), user, org_id)
    db.commit()
    if format == "json":
        return report
    content, media_type, filename = contract_risk.export_report(report, format)
    return Response(
        content,
        media_type=media_type,
        headers={"Content-Disposition": content_disposition(filename)},
    )
