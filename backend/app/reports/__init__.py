"""DocuMind reports (module M7): templates built only from data stored in DocuMind, each row backed
by its document, page and literal fragment (or extracted field and verification state), rendered
to JSON, DOCX or PDF by the writers in this package (no third-party document library)."""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime

from sqlalchemy.orm import Session

from app.models import User
from app.reports.data import (
    MAX_PROJECT_DOCUMENTS,
    MAX_REPORT_DOCUMENTS,
    load_documents,
    resolve_scope,
)
from app.reports.docx import render_docx
from app.reports.model import Report, clean_text
from app.reports.pdf import render_pdf
from app.reports.templates import TEMPLATES, build_sections, list_templates
from app.security import ApiPrincipal

__all__ = [
    "MAX_PROJECT_DOCUMENTS",
    "MAX_REPORT_DOCUMENTS",
    "TEMPLATES",
    "Report",
    "build_report",
    "list_templates",
    "render",
    "report_filename",
]

MEDIA_TYPES = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
}


def build_report(
    db: Session,
    org_id: uuid.UUID,
    principal: User | ApiPrincipal,
    *,
    template_id: str,
    sections: Sequence[str],
    project_id: uuid.UUID | None,
    document_ids: Sequence[uuid.UUID] | None,
    title: str,
    notes: str,
    cutoff: date,
) -> Report:
    """Resolve the scope (authorization included), load its data and build the requested sections.

    ``template_id`` and ``sections`` must already be validated against :data:`TEMPLATES`.
    """
    template = TEMPLATES[template_id]
    scope = resolve_scope(db, org_id, principal, project_id=project_id, document_ids=document_ids)
    docs = load_documents(db, org_id, scope, with_pages=template.needs_pages)
    described = scope.describe()
    if template.needs_pages:
        described["text_partial_documents"] = [d.id for d in docs if d.text_partial]
    return Report(
        template=template.id,
        template_name=template.name,
        title=clean_text(title, limit=160) or f"Informe {template.name.lower()}",
        notes=clean_text(notes, limit=4000, keep_newlines=True),
        generated_at=datetime.now(UTC).replace(microsecond=0).isoformat(),
        cutoff_date=cutoff.isoformat(),
        scope=described,
        disclaimer=template.disclaimer,
        sections=build_sections(template, list(sections), docs, cutoff),
    )


def render(report: Report, fmt: str) -> bytes:
    if fmt == "docx":
        return render_docx(report)
    if fmt == "pdf":
        return render_pdf(report)
    raise ValueError(f"unsupported report format: {fmt}")


def report_filename(report: Report, fmt: str) -> str:
    """An ASCII-only file name (letters, digits, dashes) built from the template, title and date."""
    folded = "".join(
        ch for ch in unicodedata.normalize("NFKD", report.title.lower()) if not unicodedata.combining(ch)
    )
    slug = re.sub(r"[^a-z0-9]+", "-", folded).strip("-")[:60].strip("-")
    base = f"informe-{report.template}" + (f"-{slug}" if slug else "")
    return f"{base}-{report.cutoff_date}.{fmt}"
