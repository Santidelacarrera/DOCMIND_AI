"""Tributario chileno (DocuMind 2.0, M19): hallazgos, proveedores y libro de compras.

The checks live in ``app.tax_cl``; this router only authorizes and scopes. The organization comes from
the validated ``organization_id`` plus the caller's membership, and the documents from the projects the
caller may read (``accessible_project_ids``), live ones only. A ``project_id`` the caller cannot see is a
404, the same as a missing one.
"""

import uuid
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from app import api_support, tax_cl
from app.api_support import audit
from app.core import settings
from app.db import get_db
from app.models import User
from app.project_access import accessible_project_ids, require_project
from app.rate_limit import enforce
from app.security import ApiPrincipal, current_user, membership

router = APIRouter()


def _documents(
    request: Request,
    db: Session,
    user: User | ApiPrincipal,
    organization_id: str,
    scope: str,
    project_id: uuid.UUID | None,
    date_from: date | None,
    date_to: date | None,
) -> tuple[uuid.UUID, list[tax_cl.TaxDocument], bool]:
    enforce(request, "tax_cl", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope=scope)
    if date_from is not None and date_to is not None and date_from > date_to:
        raise HTTPException(422, "DATE_RANGE_INVALID")
    if project_id is not None:
        require_project(db, org_id, user, project_id)
        projects = [project_id]
    else:
        projects = accessible_project_ids(db, org_id, user)
    docs, truncated = tax_cl.load_documents(db, org_id, projects, date_from=date_from, date_to=date_to)
    return org_id, docs, truncated


def _filters(project_id: uuid.UUID | None, date_from: date | None, date_to: date | None) -> dict[str, Any]:
    return {
        "project_id": str(project_id) if project_id else None,
        "date_from": date_from.isoformat() if date_from else None,
        "date_to": date_to.isoformat() if date_to else None,
    }


@router.get("/api/v1/tax/cl/review")
def tax_review(
    organization_id: str,
    request: Request,
    project_id: uuid.UUID | None = Query(default=None),
    date_from: date | None = Query(default=None, description="Fecha de emisión desde (inclusive)"),
    date_to: date | None = Query(default=None, description="Fecha de emisión hasta (inclusive)"),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Folios repetidos por emisor, cuadratura de IVA y total, RUT inválidos; con evidencia por valor."""
    _, docs, truncated = _documents(
        request, db, user, organization_id, "documents:read", project_id, date_from, date_to
    )
    return {
        "filters": _filters(project_id, date_from, date_to),
        "truncated": truncated,
        **tax_cl.review_documents(docs),
    }


@router.get("/api/v1/tax/cl/suppliers")
def tax_suppliers(
    organization_id: str,
    request: Request,
    project_id: uuid.UUID | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Cantidad, neto, IVA, exento, total y rango de fechas por RUT emisor (las notas de crédito restan)."""
    _, docs, truncated = _documents(
        request, db, user, organization_id, "documents:read", project_id, date_from, date_to
    )
    return {
        "filters": _filters(project_id, date_from, date_to),
        "truncated": truncated,
        "documents_reviewed": len(docs),
        **tax_cl.suppliers(docs),
    }


@router.get("/api/v1/tax/cl/export")
def tax_export(
    organization_id: str,
    request: Request,
    format: Literal["csv", "xlsx"] = Query(default="csv"),
    project_id: uuid.UUID | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Libro de compras (CSV o XLSX), una fila por documento, con fórmulas neutralizadas."""
    org_id, docs, truncated = _documents(
        request, db, user, organization_id, "exports:read", project_id, date_from, date_to
    )
    content, media_type, filename = tax_cl.export_purchase_book(docs, format)
    audit(db, "tax_cl.export", "organization", str(org_id), user, org_id)
    db.commit()
    headers = {"Content-Disposition": api_support.content_disposition(filename)}
    if truncated:
        headers["X-DocuMind-Truncated"] = str(tax_cl.MAX_DOCUMENTS)
    return Response(content, media_type=media_type, headers=headers)
