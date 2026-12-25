"""Report endpoints (DocuMind 2.0, module M7): list templates and generate a report as JSON, DOCX or PDF."""

import uuid
from datetime import UTC, date, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import api_support, reports
from app.api_support import content_disposition
from app.core import settings
from app.db import get_db
from app.models import AuditLog, User
from app.rate_limit import enforce
from app.security import ApiPrincipal, current_user, membership

router = APIRouter()


def _audit_report(
    db: Session, org_id: uuid.UUID, actor: User | ApiPrincipal, report: reports.Report, fmt: str
) -> None:
    """Same record as ``api_support.audit``, plus what the report covered (ids only, no content)."""
    scope = report.scope
    metadata: dict[str, Any] = {
        "template": report.template,
        "format": fmt,
        "sections": [s.id for s in report.sections],
        "scope": scope["kind"],
        "document_ids": scope["document_ids"],
        "cutoff_date": report.cutoff_date,
    }
    if isinstance(actor, ApiPrincipal):
        metadata["api_key_id"] = str(actor.key.id)
    db.add(
        AuditLog(
            organization_id=org_id,
            actor_id=actor.id if isinstance(actor, User) else None,
            action="report.generate",
            target_type="project" if scope["kind"] == "project" else "organization",
            target_id=scope["project_id"] if scope["kind"] == "project" else str(org_id),
            metadata_=metadata,
        )
    )


class ReportInput(BaseModel):
    template: Literal["ejecutivo", "vencimientos", "financiero", "auditoria"]
    project_id: uuid.UUID | None = None
    document_ids: list[uuid.UUID] | None = Field(default=None, max_length=reports.MAX_REPORT_DOCUMENTS)
    # Section ids of the template, in any order; omitted = every section of the template.
    sections: list[str] | None = Field(default=None, min_length=1, max_length=20)
    title: str = Field(default="", max_length=160)
    notes: str = Field(default="", max_length=4000)
    cutoff_date: date | None = None
    format: Literal["json", "docx", "pdf"] = "json"


@router.get("/api/v1/reports/templates")
def report_templates(
    organization_id: str,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """Report templates with their sections (ids, titles) and disclaimer."""
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    return reports.list_templates()


@router.post("/api/v1/reports", response_model=None)
def generate_report(
    organization_id: str,
    payload: ReportInput,
    request: Request,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any] | Response:
    """Build a report over one project or up to 50 documents the caller can see."""
    enforce(request, "reports", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    template = reports.TEMPLATES[payload.template]
    known = {s.id for s in template.sections}
    wanted = list(dict.fromkeys(payload.sections)) if payload.sections is not None else [s.id for s in template.sections]
    unknown = [s for s in wanted if s not in known]
    if unknown:
        raise HTTPException(422, "REPORT_UNKNOWN_SECTION")
    cutoff = payload.cutoff_date or datetime.now(UTC).date()
    if not 1900 <= cutoff.year <= 2200:
        raise HTTPException(422, "REPORT_CUTOFF_OUT_OF_RANGE")
    report = reports.build_report(
        db,
        org_id,
        user,
        template_id=template.id,
        sections=wanted,
        project_id=payload.project_id,
        document_ids=payload.document_ids,
        title=payload.title,
        notes=payload.notes,
        cutoff=cutoff,
    )
    _audit_report(db, org_id, user, report, payload.format)
    db.commit()
    if payload.format == "json":
        return report.to_dict()
    content = reports.render(report, payload.format)
    return Response(
        content,
        media_type=reports.MEDIA_TYPES[payload.format],
        headers={
            "Content-Disposition": content_disposition(reports.report_filename(report, payload.format)),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
