"""Financial panel and statistics over extracted values (DocuMind 2.0, M9 + M22).

Read-only views of ``app.finance_stats``: KPIs, monthly series, top suppliers and outliers of the
amounts in Chilean pesos that the caller's visible documents carry, plus a CSV/XLSX export. The
organization comes from the validated parameter plus the caller's membership; the projects from
``accessible_project_ids``; deleted documents never count.
"""

import csv
import io
import uuid
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from app import api_support, finance_stats
from app.api_support import audit, neutralize_formula
from app.core import settings
from app.db import get_db
from app.models import User
from app.project_access import accessible_project_ids, require_project
from app.rate_limit import enforce
from app.security import ApiPrincipal, current_user, membership

router = APIRouter()


def _query(
    db: Session,
    organization_id: str,
    user: User | ApiPrincipal,
    project_id: uuid.UUID | None,
    date_from: date | None,
    date_to: date | None,
    field: str | None,
    *,
    scope: str = "documents:read",
) -> finance_stats.Query:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    if scope != "documents:read":
        membership(org_id, user, db, scope=scope)
    if date_from is not None and date_to is not None and date_from > date_to:
        raise HTTPException(422, "DATE_RANGE_INVALID")
    name = finance_stats.normalize_field(field)
    if name is not None and not finance_stats.is_amount_field(name):
        raise HTTPException(422, "FIELD_NOT_AMOUNT")
    if project_id is not None:
        require_project(db, org_id, user, project_id)  # 404 for a project the caller cannot see
        projects = [project_id]
    else:
        projects = accessible_project_ids(db, org_id, user)
    return finance_stats.Query(
        organization_id=org_id,
        project_ids=projects,
        low_confidence_threshold=settings().confidence_review_threshold,
        date_from=date_from,
        date_to=date_to,
        field=name,
    )


def _filters(q: finance_stats.Query, project_id: uuid.UUID | None) -> dict[str, Any]:
    return {
        "date_from": q.date_from.isoformat() if q.date_from else None,
        "date_to": q.date_to.isoformat() if q.date_to else None,
        "project_id": str(project_id) if project_id else None,
        "field": q.field,
    }


ProjectParam = Query(default=None)
FieldParam = Query(default=None, max_length=64, description="Amount field name, e.g. total_amount")


@router.get("/api/v1/finance/summary")
def finance_summary(
    organization_id: str,
    request: Request,
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    project_id: uuid.UUID | None = ProjectParam,
    field: str | None = FieldParam,
    top: int = Query(default=10, ge=1, le=finance_stats.MAX_TOP),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """KPIs, monthly series, top suppliers and low-confidence counts of amounts in CLP.

    One amount per document (its total); see ``app.finance_stats`` for the rules."""
    enforce(request, "finance", settings().rate_limit_api)
    q = _query(db, organization_id, user, project_id, date_from, date_to, field)
    data = finance_stats.load(db, q)
    return {"filters": _filters(q, project_id), **finance_stats.summary(data, q, top)}


@router.get("/api/v1/finance/outliers")
def finance_outliers(
    organization_id: str,
    request: Request,
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    project_id: uuid.UUID | None = ProjectParam,
    field: str | None = FieldParam,
    limit: int = Query(default=50, ge=1, le=finance_stats.MAX_OUTLIERS),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Amounts outside 1.5 IQR of the distribution, farthest first, each with its document."""
    enforce(request, "finance", settings().rate_limit_api)
    q = _query(db, organization_id, user, project_id, date_from, date_to, field)
    data = finance_stats.load(db, q)
    found = finance_stats.outliers(data.entries, limit)
    return {
        "filters": _filters(q, project_id),
        "currency": "CLP",
        "distribution": finance_stats.distribution(data.entries),
        "outliers": [{**finance_stats.entry_json(e), "direction": d} for e, d in found],
        "truncated": data.truncated,
    }


EXPORT_COLUMNS = [
    "document_id", "filename", "project_id", "document_date", "month", "amount_field", "amount_clp",
    "supplier_rut", "supplier_name", "low_confidence", "corrected", "outlier", "credit_note",
]
MONTH_COLUMNS = [
    "month", "count", "total", "mean", "median", "min", "max", "low_confidence", "corrected", "credit_notes",
]


def _export_rows(data: finance_stats.Dataset) -> list[list[object]]:
    flagged = {e.document_id for e, _ in finance_stats.outliers(data.entries, len(data.entries))}
    rows: list[list[object]] = []
    for e in sorted(data.entries, key=lambda x: (x.when or date.max, x.filename, str(x.document_id))):
        rows.append([
            str(e.document_id),
            neutralize_formula(e.filename),  # names and document text may start with = + - @
            str(e.project_id),
            e.when.isoformat() if e.when else "",
            e.when.strftime("%Y-%m") if e.when else "sin fecha",
            neutralize_formula(e.field_name),
            round(e.amount, 2),
            e.supplier_rut or "",
            neutralize_formula(e.supplier_name or ""),
            e.low_confidence,
            e.corrected,
            e.document_id in flagged,
            e.credit_note,
        ])
    return rows


@router.get("/api/v1/finance/export")
def finance_export(
    organization_id: str,
    request: Request,
    format: Literal["csv", "xlsx"] = Query(default="csv"),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    project_id: uuid.UUID | None = ProjectParam,
    field: str | None = FieldParam,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    """One row per document counted in the panel (CSV or XLSX; XLSX adds the monthly sheet)."""
    enforce(request, "finance_export", settings().rate_limit_api)
    q = _query(db, organization_id, user, project_id, date_from, date_to, field, scope="exports:read")
    data = finance_stats.load(db, q)
    rows = _export_rows(data)
    audit(db, "finance.export", "organization", str(q.organization_id), user, q.organization_id)
    db.commit()
    headers = {"X-Finance-Truncated": "true" if data.truncated else "false"}
    if format == "csv":
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(EXPORT_COLUMNS)
        writer.writerows(rows)
        return Response(
            output.getvalue(),
            media_type="text/csv",
            headers={**headers, "Content-Disposition": "attachment; filename=finanzas.csv"},
        )
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "Documentos"
    sheet.append(EXPORT_COLUMNS)
    for row in rows:
        sheet.append(row)
    months = workbook.create_sheet("Mensual")
    months.append(MONTH_COLUMNS)
    for m in finance_stats.monthly(data.dated, q.date_from, q.date_to):
        months.append([m[c] for c in MONTH_COLUMNS])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return Response(
        buffer.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={**headers, "Content-Disposition": "attachment; filename=finanzas.xlsx"},
    )
