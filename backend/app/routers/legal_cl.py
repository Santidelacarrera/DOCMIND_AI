"""Jurídico Chile (DocuMind 2.0, módulo 20): datos del expediente y plazos procesales.

Read-only. Everything is computed on request from the stored page text and the evidenced extraction
fields of the caller's visible, live documents; nothing is saved except the audit entry.
"""

import csv
import io
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import api_support, legal_cl
from app.api_support import audit, neutralize_formula
from app.core import settings
from app.db import get_db
from app.models import (
    Document,
    DocumentPage,
    ExtractionField,
    ExtractionRun,
    Project,
    RunStatus,
    User,
)
from app.project_access import accessible_project_ids, require_project
from app.rate_limit import enforce
from app.security import ApiPrincipal, current_user, membership

router = APIRouter()

MAX_DOCUMENTS = 200  # newest live documents analysed per request; the response says when there are more
MAX_TOTAL_TEXT_CHARS = 3_000_000  # page text analysed per request, across documents
MAX_DEADLINES = 2_000  # deadlines returned or exported per request

# Extraction fields whose evidence is also scanned (their source text, never the model's value).
_LEGAL_FIELD_HINTS = ("rol", "rit", "ruc", "tribunal", "court", "juzgado", "materia", "demand",
                      "recurr", "querell", "parte", "caratula", "case")


def _today_cl() -> date:
    try:
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo("America/Santiago")).date()
    except Exception:  # no tz database in the image: UTC is at most a day off
        return datetime.now(UTC).date()


def _documents(db: Session, org_id: uuid.UUID, project_ids: list[uuid.UUID]) -> tuple[list[Document], bool]:
    if not project_ids:
        return [], False
    rows = list(db.scalars(
        select(Document)
        .where(
            Document.organization_id == org_id,
            Document.project_id.in_(project_ids),
            Document.deleted_at.is_(None),
        )
        .order_by(Document.created_at.desc(), Document.id)
        .limit(MAX_DOCUMENTS + 1)
    ).all())
    return rows[:MAX_DOCUMENTS], len(rows) > MAX_DOCUMENTS


def _evidenced_fields(db: Session, org_id: uuid.UUID, document_id: uuid.UUID) -> list[ExtractionField]:
    run = db.scalar(
        select(ExtractionRun)
        .where(
            ExtractionRun.document_id == document_id,
            ExtractionRun.organization_id == org_id,
            ExtractionRun.status == RunStatus.completed,
        )
        .order_by(ExtractionRun.created_at.desc())
        .limit(1)
    )
    if run is None:
        return []
    fields = db.scalars(select(ExtractionField).where(ExtractionField.extraction_run_id == run.id)).all()
    return [
        f for f in fields
        if f.evidence_status in ("exact", "normalized") and f.source_text and f.page_number
        and any(hint in f.name.lower() for hint in _LEGAL_FIELD_HINTS)
    ]


def _merge_field_findings(analysis: dict[str, Any], fields: list[ExtractionField]) -> None:
    """Add findings from evidenced extraction snippets that the page scan did not already give."""
    finders = (
        ("case_numbers", legal_cl.find_case_numbers),
        ("courts", legal_cl.find_courts),
        ("parties", legal_cl.find_parties),
        ("subjects", legal_cl.find_subjects),
    )
    seen = {section: {(i["page"], i["snippet"]) for i in analysis[section]} for section, _ in finders}
    for field in fields:
        page = int(field.page_number or 0)
        snippet_pages = [str(field.source_text)[: legal_cl.MAX_PAGE_CHARS]]
        for section, finder in finders:
            for item in finder(snippet_pages):
                item = {**item, "page": page, "origin": "extraction_field"}
                if (page, item["snippet"]) not in seen[section]:
                    seen[section].add((page, item["snippet"]))
                    analysis[section].append(item)


def _analyze(db: Session, org_id: uuid.UUID, docs: list[Document]) -> tuple[list[dict[str, Any]], bool]:
    """Findings per document within the request's text budget. True when text was left out."""
    budget = MAX_TOTAL_TEXT_CHARS
    truncated = False
    out: list[dict[str, Any]] = []
    for doc in docs:
        if budget <= 0:
            truncated = True
            break
        texts = db.scalars(
            select(DocumentPage.text)
            .where(DocumentPage.document_id == doc.id)
            .order_by(DocumentPage.page_number.asc())
        ).all()
        pages: list[str] = []
        for text in texts:
            chunk = (text or "")[: min(budget, legal_cl.MAX_PAGE_CHARS)]
            if len(chunk) < len(text or ""):
                truncated = True
            budget -= len(chunk)
            pages.append(chunk)
            if budget <= 0:
                break
        analysis = legal_cl.analyze_document(pages)
        _merge_field_findings(analysis, _evidenced_fields(db, org_id, doc.id))
        out.append({
            "document_id": str(doc.id),
            "filename": doc.filename,
            "project_id": str(doc.project_id),
            **analysis,
        })
    return out, truncated


@router.get("/api/v1/legal/cl/projects/{project_id}/case")
def case_data(
    project_id: uuid.UUID,
    organization_id: str,
    request: Request,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """ROL/RIT/RUC, tribunal, partes y materia del expediente, cada dato con documento, página y
    fragmento literal; ``conflicts`` cuando dos documentos dan identificadores distintos."""
    enforce(request, "legal_cl", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    require_project(db, org_id, user, project_id)
    project = db.scalar(select(Project).where(Project.id == project_id, Project.organization_id == org_id))
    docs, more_documents = _documents(db, org_id, [project_id])
    analyzed, text_truncated = _analyze(db, org_id, docs)
    case = legal_cl.aggregate_case(analyzed)
    audit(db, "legal.cl.case", "project", str(project_id), user, org_id)
    db.commit()
    return {
        "project_id": str(project_id),
        "project_name": project.name if project else None,
        "documents_analyzed": len(analyzed),
        "documents_truncated": more_documents,
        "text_truncated": text_truncated,
        **case,
    }


def _deadline_rows(
    analyzed: list[dict[str, Any]], projects: dict[uuid.UUID, str], today: date,
    date_from: date | None, date_to: date | None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    filtered = date_from is not None or date_to is not None
    for doc in analyzed:
        for item in doc["deadlines"]:
            due = date.fromisoformat(item["due_date"]) if item["due_date"] else None
            if filtered and (due is None or (date_from and due < date_from) or (date_to and due > date_to)):
                continue
            rows.append({
                **item,
                "document_id": doc["document_id"],
                "filename": doc["filename"],
                "project_id": doc["project_id"],
                "project_name": projects.get(uuid.UUID(doc["project_id"])),
                "days_remaining": (due - today).days if due else None,
            })
    rows.sort(key=lambda r: (r["due_date"] is None, r["due_date"] or "", r["filename"], r["page"]))
    return rows


_EXPORT_COLUMNS = (
    "vencimiento", "dias_restantes", "estado", "plazo", "dias", "tipo_de_dias", "regla", "fecha_base",
    "tipo_fecha_base", "proyecto", "documento", "pagina", "fragmento", "razon", "avisos",
)


def _export_row(row: dict[str, Any], clean: Callable[[str], str] | None = None) -> list[object]:
    values: list[object] = [
        row["due_date"] or "", row["days_remaining"] if row["days_remaining"] is not None else "",
        row["status"], row["phrase"], row["days"], row["day_type"], row["rule"], row["base_date"] or "",
        row["base_kind"] or "", row["project_name"] or "", row["filename"], row["page"], row["context"],
        row["reason"] or "", " | ".join(row["warnings"]),
    ]
    if clean is not None:  # strip characters XLSX cannot hold first, so nothing hides a leading "="
        values = [clean(v) if isinstance(v, str) else v for v in values]
    return [neutralize_formula(v) for v in values]  # document text: may start with = + - @


def _export(rows: list[dict[str, Any]], fmt: str) -> Response:
    note = [neutralize_formula(legal_cl.DISCLAIMER)]
    if fmt == "csv":
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(note)
        writer.writerow(_EXPORT_COLUMNS)
        writer.writerows(_export_row(r) for r in rows)
        return Response(out.getvalue().encode("utf-8"), media_type="text/csv",
                        headers={"Content-Disposition": api_support.content_disposition("plazos.csv")})
    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    workbook = Workbook()
    sheet = workbook.active
    if sheet is None:  # a new Workbook always has one sheet
        raise RuntimeError("openpyxl workbook without a sheet")
    sheet.title = "Plazos"
    sheet.append(note)
    sheet.append(list(_EXPORT_COLUMNS))
    for r in rows:
        sheet.append(_export_row(r, clean=lambda v: ILLEGAL_CHARACTERS_RE.sub("", v)))
    buffer = io.BytesIO()
    workbook.save(buffer)
    return Response(
        buffer.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": api_support.content_disposition("plazos.xlsx")},
    )


@router.get("/api/v1/legal/cl/deadlines", response_model=None)
def deadlines(
    organization_id: str,
    request: Request,
    project_id: uuid.UUID | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    format: Literal["json", "csv", "xlsx"] = Query(default="json"),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any] | Response:
    """Plazos procesales detectados en los documentos visibles (o de un proyecto), ordenados por
    vencimiento. Con ``date_from``/``date_to`` solo los que vencen en ese rango."""
    enforce(request, "legal_cl", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read" if format == "json" else "exports:read")
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, "DATE_RANGE_INVALID")
    if project_id is not None:
        require_project(db, org_id, user, project_id)
        project_ids = [project_id]
    else:
        project_ids = accessible_project_ids(db, org_id, user)
    docs, more_documents = _documents(db, org_id, project_ids)
    analyzed, text_truncated = _analyze(db, org_id, docs)
    projects = dict(db.execute(
        select(Project.id, Project.name).where(Project.organization_id == org_id, Project.id.in_(project_ids))
    ).all()) if project_ids else {}
    today = _today_cl()
    rows = _deadline_rows(analyzed, projects, today, date_from, date_to)
    rows_truncated = len(rows) > MAX_DEADLINES
    rows = rows[:MAX_DEADLINES]
    action = "legal.cl.deadlines" if format == "json" else "legal.cl.deadlines.export"
    target_type, target = ("project", str(project_id)) if project_id else ("organization", str(org_id))
    audit(db, action, target_type, target, user, org_id)
    db.commit()
    if format != "json":
        return _export(rows, format)
    return {
        "as_of": today.isoformat(),
        "project_id": str(project_id) if project_id else None,
        "documents_analyzed": len(analyzed),
        "documents_truncated": more_documents,
        "text_truncated": text_truncated,
        "items_truncated": rows_truncated,
        "holiday_table": {"from": legal_cl.TABLE_START.isoformat(), "to": legal_cl.TABLE_END.isoformat()},
        "items": rows,
        "needs_human_review": True,
        "disclaimer": legal_cl.DISCLAIMER,
    }
