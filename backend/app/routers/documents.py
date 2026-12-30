"""Upload, processing, download, extraction review and export."""

import difflib
import hashlib
import io
import json
import logging
import uuid
from datetime import UTC, date, datetime
from typing import Any

from fastapi import (
    APIRouter,
    Body,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from pypdf import PdfReader
from sqlalchemy import exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import (
    api_support,
    approvals,
    automations,
    clause_compare,
    exporting,
    field_index,
    plans,
    vector_index,
)
from app.antivirus import antivirus
from app.api_support import (
    MAX_FIELD_VALUE_BYTES,
    audit,
    content_disposition,
    live_document,
    sanitize_filename,
)
from app.core import settings
from app.db import get_db
from app.ingestion import formats
from app.ingestion.docx import DOCX_MIME
from app.models import (
    Document,
    DocumentFieldIndex,
    DocumentPage,
    DocumentVersion,
    ExtractionField,
    ExtractionFieldCorrection,
    ExtractionRun,
    ExtractionSchema,
    ExtractionSchemaVersion,
    JobStatus,
    ProcessingJob,
    Project,
    Role,
    RunStatus,
    UsageRecord,
    User,
    utcnow,
)
from app.processing import ProcessingError, extract_any_pages, extract_docx_pages, extract_pdf_pages
from app.project_access import accessible_project_ids, require_document, require_project
from app.rate_limit import enforce
from app.retention import delete_objects, scrub_derived_text
from app.security import (
    ApiPrincipal,
    current_user,
    membership,
    require_user,
)
from app.storage import StorageAccessError, owned_key, storage
from app.worker import process_document, process_vector_deletions

logger = logging.getLogger("docmind")
_config = settings()
_production = _config.is_production

router = APIRouter()


def _resolve_requested_schema_version(
    db: Session, org_id: uuid.UUID, schema_id: uuid.UUID | None
) -> ExtractionSchemaVersion | None:
    """Pin the schema's *latest* version at the moment the user picked it, so a
    later edit to the schema doesn't silently retarget an in-flight job."""
    if schema_id is None:
        return None
    schema = db.scalar(
        select(ExtractionSchema).where(
            ExtractionSchema.id == schema_id, ExtractionSchema.organization_id == org_id
        )
    )
    if not schema:
        raise HTTPException(404, "SCHEMA_NOT_FOUND")
    version = db.scalar(
        select(ExtractionSchemaVersion)
        .where(ExtractionSchemaVersion.schema_id == schema.id)
        .order_by(ExtractionSchemaVersion.version.desc())
    )
    if not version:
        raise HTTPException(422, "SCHEMA_HAS_NO_VERSIONS")
    return version


def _duplicate_response(existing: Document) -> JSONResponse:
    """409 that tells a retrying client which document it already has (idempotent retry)."""
    return JSONResponse(
        status_code=409,
        content={"detail": "DUPLICATE_DOCUMENT", "document_id": str(existing.id)},
    )


def _enqueue(job_id: uuid.UUID) -> None:
    """Hand the job to the broker. The job row is already committed as QUEUED, so a broker
    outage must not fail the request: ``recover_stuck_jobs`` re-enqueues it."""
    try:
        process_document.delay(str(job_id))
    except Exception:
        logger.warning(
            "broker unavailable; job stays queued for recovery", extra={"job_id": str(job_id)}
        )


def _kick_vector_deletions() -> None:
    """Run the outbox soon instead of waiting for the next beat tick; the row is durable anyway."""
    if not vector_index.enabled():
        return
    try:
        process_vector_deletions.delay()
    except Exception:
        logger.warning("could not enqueue vector deletion run; beat will pick it up")


def _validated_upload(file: UploadFile) -> tuple[bytes, str, str, int]:
    """Read and check an uploaded file: size, type by name and magic bytes, page count, antivirus.
    Returns ``(content, mime_type, extension, page_count)``. Shared by new documents and new versions."""
    content = file.file.read(settings().max_upload_bytes + 1)
    if len(content) > settings().max_upload_bytes:
        raise HTTPException(413, "FILE_TOO_LARGE")
    try:
        spec = formats.detect_format(file.filename, content)
    except formats.UnsafeFormat as exc:
        code = 415 if exc.code == "UNSUPPORTED_FILE_TYPE" else 422
        raise HTTPException(code, exc.code) from None

    if spec.format_name == "docx":
        try:
            page_count = len(extract_docx_pages(content))
        except ProcessingError as exc:
            raise HTTPException(422, exc.code) from None
    elif spec.format_name == "pdf":
        try:
            reader = PdfReader(io.BytesIO(content))
            if reader.is_encrypted:
                raise HTTPException(422, "PDF_ENCRYPTED")
            page_count = len(reader.pages)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(422, "DOCUMENT_INVALID") from None
    else:
        try:
            extracted = extract_any_pages(content, spec.mime_type)
            page_count = len(extracted.ocr_images) if extracted.ocr_images else len(extracted.pages)
        except ProcessingError as exc:
            raise HTTPException(422, exc.code) from None

    if page_count < 1:
        raise HTTPException(422, "DOCUMENT_INVALID")
    if page_count > settings().max_pdf_pages:
        raise HTTPException(422, "PDF_PAGE_LIMIT_EXCEEDED")
    try:
        antivirus().scan(content)
    except RuntimeError as exc:
        raise HTTPException(503 if str(exc) == "ANTIVIRUS_UNAVAILABLE" else 422, str(exc)) from None
    return content, spec.mime_type, spec.extension, page_count


def _check_page_quota(db: Session, org_id: uuid.UUID, page_count: int, *, file_bytes: int = 0) -> None:
    """Backward-compatible wrapper around SaaS plan quota enforcement."""
    plans.check_upload_quota(db, org_id, file_bytes=file_bytes, page_count=page_count, is_new_document=True)


@router.post("/api/v1/documents", status_code=status.HTTP_202_ACCEPTED, response_model=None)
def upload_document(
    organization_id: str,
    project_id: uuid.UUID,
    request: Request,
    schema_id: uuid.UUID | None = None,
    file: UploadFile = File(...),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, object] | JSONResponse:
    enforce(request, "upload", settings().rate_limit_upload)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.member, scope="documents:write")
    requested_schema_version = _resolve_requested_schema_version(db, org_id, schema_id)
    declared = request.headers.get("content-length")
    # Multipart framing adds a small overhead; reject clearly oversized bodies before reading.
    if declared and declared.isdigit() and int(declared) > settings().max_upload_bytes + 65_536:
        raise HTTPException(413, "FILE_TOO_LARGE")
    require_project(db, org_id, user, project_id, write=True)  # phase 3B: a grant with write access, or a key for it
    content, mime, ext, page_count = _validated_upload(file)
    plans.check_upload_quota(db, org_id, file_bytes=len(content), page_count=page_count, is_new_document=True)
    checksum = hashlib.sha256(content).hexdigest()
    existing = db.scalar(
        select(Document).where(
            Document.project_id == project_id,
            Document.checksum == checksum,
            Document.deleted_at.is_(None),
        )
    )
    if existing:
        return _duplicate_response(existing)
    key = owned_key(org_id, f"{org_id}/{uuid.uuid4()}{ext}")
    storage.put(key, content)
    try:
        document = Document(
            organization_id=org_id,
            project_id=project_id,
            filename=sanitize_filename(file.filename),
            storage_key=key,
            mime_type=mime,
            size_bytes=len(content),
            checksum=checksum,
            page_count=page_count,
        )
        db.add(document)
        db.flush()
        # The version and its processing job share one timestamp (API clock): approvals compare a run's job
        # with the document's newest version (app.approvals.run_superseded).
        queued_at = utcnow()
        db.add(DocumentVersion(document_id=document.id, storage_key=key, checksum=checksum, created_at=queued_at))
        job = ProcessingJob(
            organization_id=org_id,
            document_id=document.id,
            status=JobStatus.queued,
            document_version=1,
            created_at=queued_at,
            requested_schema_version_id=requested_schema_version.id
            if requested_schema_version
            else None,
        )
        db.add(job)
        db.add(
            UsageRecord(
                organization_id=org_id,
                metric="pages_reserved",
                quantity=page_count,
                document_id=document.id,
            )
        )
        audit(db, "document.upload", "document", str(document.id), user, org_id)
        db.commit()
    except IntegrityError:
        # A concurrent upload of the same bytes won the race (unique live-checksum index).
        db.rollback()
        storage.delete(key)
        winner = db.scalar(
            select(Document).where(
                Document.project_id == project_id,
                Document.checksum == checksum,
                Document.deleted_at.is_(None),
            )
        )
        if winner is None:
            raise
        return _duplicate_response(winner)
    except Exception:
        db.rollback()
        storage.delete(key)
        raise
    _enqueue(job.id)
    return {"document_id": str(document.id), "job_id": str(job.id), "status": job.status.value}


# Pages read to confirm a RUT found in page text; a RUT is specific enough that this is not reached.
MAX_RUT_TEXT_PAGES = 2000


def _field_filters(
    db: Session,
    org_id: uuid.UUID,
    rut: str | None,
    folio: str | None,
    field: str | None,
    value: str | None,
    amount_min: float | None,
    amount_max: float | None,
    date_from: date | None,
    date_to: date | None,
) -> list[Any]:
    """SQL conditions for the extracted-value filters of ``list_documents``; 422 on a bad filter."""
    index = DocumentFieldIndex

    def has(*conditions: Any) -> Any:
        return exists(
            select(index.id).where(
                index.document_id == Document.id, index.organization_id == org_id, *conditions
            )
        )

    def named(contains: tuple[str, ...], tokens: tuple[str, ...] = (), exact: tuple[str, ...] = ()) -> Any:
        # Same rule as field_index.name_matches: a "contains" hint anywhere, a token only as a whole
        # "_"-separated part, an exact name as itself.
        tests = [index.field_name.contains(h, autoescape=True) for h in contains]
        for token in tokens:
            tests += [
                index.field_name == token,
                index.field_name.startswith(f"{token}_", autoescape=True),
                index.field_name.endswith(f"_{token}", autoescape=True),
                index.field_name.contains(f"_{token}_", autoescape=True),
            ]
        if exact:
            tests.append(index.field_name.in_(exact))
        return or_(*tests)

    out: list[Any] = []
    name = field.strip().lower() if field and field.strip() else None
    if rut is not None and rut.strip():
        canonical = field_index.parse_rut(rut)
        if canonical is None:
            raise HTTPException(422, "RUT_INVALID")
        body, dv = canonical.split("-")
        dotted = f"{int(body):,}".replace(",", ".") + f"-{dv}"
        # SQL finds pages that contain the RUT's text; Python then keeps only those where it stands as a
        # whole RUT, so 2.345.678-5 never matches inside 12.345.678-5.
        candidates = db.execute(
            select(DocumentPage.document_id, DocumentPage.text)
            .join(Document, Document.id == DocumentPage.document_id)
            .where(
                Document.organization_id == org_id,
                Document.deleted_at.is_(None),
                or_(DocumentPage.text.contains(canonical, autoescape=True),
                    DocumentPage.text.contains(dotted, autoescape=True)),
            )
            .limit(MAX_RUT_TEXT_PAGES)
        ).all()
        in_text = {doc_id for doc_id, text in candidates if text and field_index.rut_in_text(text, canonical)}
        out.append(or_(has(index.rut == canonical), Document.id.in_(in_text)))
    if folio is not None and folio.strip():
        wanted = field_index.normalize_text(folio)
        same = [index.value_text == wanted]
        if folio.strip().isdigit():
            same.append(index.value_number == float(folio.strip()))
        out.append(has(named(field_index.FOLIO_CONTAINS, exact=field_index.FOLIO_EXACT), or_(*same)))
    if value is not None and value.strip():
        conditions = [index.value_text == field_index.normalize_text(value)]
        if name:
            conditions.append(index.field_name == name)
        out.append(has(*conditions))
    elif name and amount_min is None and amount_max is None and date_from is None and date_to is None:
        out.append(has(index.field_name == name, index.value_text.is_not(None)))
    if amount_min is not None or amount_max is not None:
        if amount_min is not None and amount_max is not None and amount_min > amount_max:
            raise HTTPException(422, "AMOUNT_RANGE_INVALID")
        conditions = [index.field_name == name if name else named(field_index.AMOUNT_CONTAINS, field_index.AMOUNT_TOKENS)]
        if amount_min is not None:
            conditions.append(index.value_number >= amount_min)
        if amount_max is not None:
            conditions.append(index.value_number <= amount_max)
        out.append(has(*conditions))
    if date_from is not None or date_to is not None:
        if date_from is not None and date_to is not None and date_from > date_to:
            raise HTTPException(422, "DATE_RANGE_INVALID")
        conditions = [index.value_date.is_not(None)]
        if name:
            conditions.append(index.field_name == name)
        if date_from is not None:
            conditions.append(index.value_date >= date_from)
        if date_to is not None:
            conditions.append(index.value_date <= date_to)
        out.append(has(*conditions))
    return out


def _visible_document_rows(
    db: Session,
    org_id: uuid.UUID,
    user: User | ApiPrincipal,
    *,
    status: JobStatus | None,
    project_id: uuid.UUID | None,
    category: str | None,
    tag: str | None,
    q: str | None,
    include_deleted: bool,
    field_filters: list[Any],
    limit: int,
) -> tuple[list[Any], bool]:
    """``(document, latest job status, failure code)`` rows of ``list_documents``, newest first.

    Shared by the listing and its export (M16). Callers authorize first and build ``field_filters``
    with ``_field_filters``. At most ``limit`` rows are read; the flag says whether that limit was reached
    (the ``tag`` filter runs on those rows afterwards, as it always has).
    """
    # Phase 3C: filter in the query, so hidden documents are neither returned nor counted.
    visible = accessible_project_ids(db, org_id, user)
    if not visible:
        return [], False
    if project_id is not None:
        if project_id not in visible:
            return [], False
        visible = [project_id]
    # Latest job per document in one query (avoids N+1).
    latest = (
        select(ProcessingJob.document_id, func.max(ProcessingJob.attempt).label("attempt"))
        .where(ProcessingJob.organization_id == org_id)
        .group_by(ProcessingJob.document_id)
        .subquery()
    )
    query = (
        select(Document, ProcessingJob.status, ProcessingJob.failure_code)
        .outerjoin(latest, latest.c.document_id == Document.id)
        .outerjoin(
            ProcessingJob,
            (ProcessingJob.document_id == latest.c.document_id)
            & (ProcessingJob.attempt == latest.c.attempt),
        )
        .where(
            Document.organization_id == org_id,
            Document.project_id.in_(visible),
        )
    )
    if not include_deleted:
        query = query.where(Document.deleted_at.is_(None))
    if status is not None:
        query = query.where(ProcessingJob.status == status)
    if category is not None and category.strip():
        query = query.where(Document.category == category.strip().lower())
    for condition in field_filters:
        query = query.where(condition)
    if q is not None and q.strip():
        term = f"%{q.strip()}%"
        page_match = exists(
            select(DocumentPage.id).where(
                DocumentPage.document_id == Document.id,
                DocumentPage.text.ilike(term),
            )
        )
        query = query.where(or_(Document.filename.ilike(term), Document.category.ilike(term), page_match))
    rows = db.execute(query.order_by(Document.created_at.desc()).limit(limit)).all()
    clean_tag = tag.strip().lower() if tag and tag.strip() else None
    kept = [
        row for row in rows
        if not clean_tag or clean_tag in [str(t).lower() for t in (row[0].tags or [])]
    ]
    return kept, len(rows) >= limit


@router.get("/api/v1/documents")
def list_documents(
    organization_id: str,
    status: JobStatus | None = Query(
        default=None, description="Only documents whose latest job is in this state, e.g. FAILED"
    ),
    project_id: uuid.UUID | None = Query(default=None),
    category: str | None = Query(default=None, max_length=64),
    tag: str | None = Query(default=None, max_length=64),
    q: str | None = Query(default=None, max_length=200),
    include_deleted: bool = Query(default=False),
    rut: str | None = Query(default=None, max_length=20, description="A RUT in any spelling (12.345.678-5)"),
    folio: str | None = Query(default=None, max_length=64, description="Folio or document number"),
    field: str | None = Query(default=None, max_length=64, description="Extracted field name, e.g. total_amount"),
    value: str | None = Query(default=None, max_length=200, description="Exact value of the field (or of any field)"),
    amount_min: float | None = Query(default=None),
    amount_max: float | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    """Documents the caller can see, newest first (at most 100).

    Filters combine with AND. ``q`` searches the file name, category and page text. The extracted-value
    filters (``rut``, ``folio``, ``field``/``value``, ``amount_min``/``amount_max``,
    ``date_from``/``date_to``) read the normalized values of each document's latest extraction
    (``app.field_index``), with any reviewer correction applied. An amount or date filter applies to
    ``field`` when given, otherwise to amount-like fields (total, monto, neto, IVA...) or to any date field.
    """
    org_id = api_support.organization_id(organization_id)
    if include_deleted:
        membership(org_id, user, db, Role.admin, scope="documents:read")
    else:
        membership(org_id, user, db, scope="documents:read")
    field_filters = _field_filters(db, org_id, rut, folio, field, value, amount_min, amount_max, date_from, date_to)
    rows, _ = _visible_document_rows(
        db, org_id, user, status=status, project_id=project_id, category=category, tag=tag, q=q,
        include_deleted=include_deleted, field_filters=field_filters, limit=100,
    )
    out: list[dict[str, object]] = []
    for d, job_status, failure_code in rows:
        doc_tags = [str(t) for t in (d.tags or [])]
        out.append(
            {
                "id": str(d.id),
                "filename": d.filename,
                "mime_type": d.mime_type,
                "size_bytes": d.size_bytes,
                "pages": d.page_count,
                "category": d.category,
                "tags": doc_tags,
                "tables_detected": d.tables_detected,
                "status": job_status.value if job_status else None,
                "failure_code": failure_code,
                "created_at": d.created_at,
                "deleted_at": d.deleted_at,
                "project_id": str(d.project_id),
            }
        )
    return out


MAX_EXPORT_ROWS = 5000
_STATUS_LABELS = {
    JobStatus.uploaded: "Subido",
    JobStatus.queued: "En cola",
    JobStatus.processing: "Procesando",
    JobStatus.ocr_processing: "Procesando OCR",
    JobStatus.extracting: "Extrayendo",
    JobStatus.validating: "Validando",
    JobStatus.completed: "Completado",
    JobStatus.failed: "Con error",
    JobStatus.cancelled: "Cancelado",
}
_DOCUMENT_EXPORT_COLUMNS = [
    "ID", "Archivo", "Proyecto", "Categoría", "Etiquetas", "Estado", "Código de error",
    "Páginas", "Tamaño (bytes)", "Tipo", "Creado (UTC)",
]
_DOCUMENT_EXPORT_WIDTHS = [1.7, 2.0, 1.2, 0.9, 1.1, 0.9, 1.1, 0.55, 0.75, 1.3, 1.2]


# Declared before GET /api/v1/documents/{document_id}: routes match in order, and "export" is not a UUID.
@router.get("/api/v1/documents/export")
def export_documents(
    organization_id: str,
    request: Request,
    format: str = Query(default="csv", pattern=exporting.FORMAT_PATTERN, description="csv, xlsx, docx or pdf"),
    status: JobStatus | None = Query(default=None),
    project_id: uuid.UUID | None = Query(default=None),
    category: str | None = Query(default=None, max_length=64),
    tag: str | None = Query(default=None, max_length=64),
    q: str | None = Query(default=None, max_length=200),
    rut: str | None = Query(default=None, max_length=20),
    folio: str | None = Query(default=None, max_length=64),
    field: str | None = Query(default=None, max_length=64),
    value: str | None = Query(default=None, max_length=200),
    amount_min: float | None = Query(default=None),
    amount_max: float | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    """The documents of ``GET /api/v1/documents`` with the same filters, as a file (M16).

    Same visibility as the listing (organization, the caller's projects, never deleted documents). An API
    key needs both ``exports:read`` and ``documents:read``: the export lists and searches documents like
    ``GET /api/v1/documents`` does. At most ``MAX_EXPORT_ROWS`` rows in CSV/XLSX and
    ``exporting.MAX_RENDERED_ROWS`` in DOCX/PDF; a truncated export says so inside the file and in
    ``X-Export-Truncated``.
    """
    enforce(request, "export", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="exports:read")
    # Both scopes: an export is also a listing.
    membership(org_id, user, db, scope="documents:read", exporting=True)
    limit = exporting.row_limit(format, MAX_EXPORT_ROWS)
    field_filters = _field_filters(db, org_id, rut, folio, field, value, amount_min, amount_max, date_from, date_to)
    rows, reached = _visible_document_rows(
        db, org_id, user, status=status, project_id=project_id, category=category, tag=tag, q=q,
        include_deleted=False, field_filters=field_filters, limit=limit + 1,
    )
    truncated = reached or len(rows) > limit
    rows = rows[:limit]
    project_names = dict(
        db.execute(
            select(Project.id, Project.name).where(
                Project.organization_id == org_id, Project.id.in_({d.project_id for d, _, _ in rows})
            )
        ).all()
    ) if rows else {}
    table = [
        [
            str(d.id),
            d.filename,
            project_names.get(d.project_id, ""),
            d.category,
            ", ".join(str(t) for t in (d.tags or [])),
            _STATUS_LABELS.get(job_status, job_status.value) if job_status else "",
            failure_code,
            d.page_count,
            d.size_bytes,
            d.mime_type,
            d.created_at,
        ]
        for d, job_status, failure_code in rows
    ]
    notice = (
        f"La exportación se cortó en {limit} documentos y puede haber más que coincidan; "
        + (
            "acota los filtros para exportar el resto."
            if limit == MAX_EXPORT_ROWS
            else f"acota los filtros o exporta en CSV o XLSX (hasta {MAX_EXPORT_ROWS} documentos)."
        )
        if truncated
        else None
    )
    filters = {
        "texto": q, "estado": status.value if status else None, "proyecto": str(project_id) if project_id else None,
        "categoría": category, "etiqueta": tag, "RUT": rut, "folio": folio, "campo": field, "valor": value,
        "monto desde": amount_min, "monto hasta": amount_max, "fecha desde": date_from, "fecha hasta": date_to,
    }
    active = [f"{name}: {val}" for name, val in filters.items() if val is not None and str(val).strip()]
    now = datetime.now(UTC)
    file = exporting.export_table(
        table,
        _DOCUMENT_EXPORT_COLUMNS,
        format,
        "Documentos",
        notice,
        filename=f"documentos-{now:%Y%m%d-%H%M}",
        details=[
            f"Generado el {now:%Y-%m-%d %H:%M} UTC · {len(table)} documento(s)",
            "Filtros: " + ("; ".join(active) if active else "ninguno"),
        ],
        widths=_DOCUMENT_EXPORT_WIDTHS,
    )
    audit(db, "documents.export", "organization", str(org_id), user, org_id)
    db.commit()
    return exporting.export_response(
        file, {"X-Export-Truncated": "true" if truncated else "false", "X-Export-Rows": str(len(table))}
    )


@router.post("/api/v1/documents/{document_id}/process", status_code=status.HTTP_202_ACCEPTED)
def process_existing_document(
    document_id: uuid.UUID,
    organization_id: str,
    request: Request,
    schema_id: uuid.UUID | None = None,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Queue one logical process at a time, including across concurrent requests."""
    enforce(request, "process", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.member, scope="documents:write")
    require_document(db, org_id, user, document_id, write=True)  # phase 3C: project write access
    requested_schema_version = _resolve_requested_schema_version(db, org_id, schema_id)
    # The document row lock is the database-level serialization point. It is
    # deliberately not an application-only existence check.
    item = db.scalar(
        select(Document)
        .where(
            Document.id == document_id,
            Document.organization_id == org_id,
            Document.deleted_at.is_(None),
        )
        .with_for_update()
    )
    if not item:
        raise HTTPException(404, "DOCUMENT_NOT_FOUND")
    active_states = [
        JobStatus.queued,
        JobStatus.processing,
        JobStatus.ocr_processing,
        JobStatus.extracting,
        JobStatus.validating,
    ]
    active = db.scalar(
        select(ProcessingJob)
        .where(
            ProcessingJob.document_id == item.id,
            ProcessingJob.organization_id == org_id,
            ProcessingJob.status.in_(active_states),
        )
        .order_by(ProcessingJob.created_at.desc())
    )
    if active:
        return {
            "document_id": str(item.id),
            "job_id": str(active.id),
            "status": active.status.value,
            "reused": True,
        }
    prior_attempt = db.scalar(
        select(func.coalesce(func.max(ProcessingJob.attempt), 0)).where(
            ProcessingJob.document_id == item.id, ProcessingJob.organization_id == org_id
        )
    )
    current_version = db.scalar(
        select(func.max(DocumentVersion.version)).where(DocumentVersion.document_id == item.id)
    )
    job = ProcessingJob(
        organization_id=org_id,
        document_id=item.id,
        status=JobStatus.queued,
        attempt=int(prior_attempt or 0) + 1,
        document_version=int(current_version) if current_version is not None else None,
        requested_schema_version_id=requested_schema_version.id
        if requested_schema_version
        else None,
    )
    db.add(job)
    db.flush()
    audit(db, "document.process", "document", str(item.id), user, org_id)
    db.commit()
    _enqueue(job.id)
    return {
        "document_id": str(item.id),
        "job_id": str(job.id),
        "status": job.status.value,
        "reused": False,
    }


@router.post("/api/v1/documents/{document_id}/versions", status_code=status.HTTP_202_ACCEPTED)
def upload_document_version(
    document_id: uuid.UUID,
    organization_id: str,
    request: Request,
    file: UploadFile = File(...),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Replace a document's content with a new version and reprocess it (ADR-005, document update).

    The previous file stays in ``document_versions`` (history; removed with the document). Processing
    replaces the pages and extractions; indexing removes the previous version's vectors before adding the
    new ones (``vector_index._index_document``), so no answer cites text that is no longer in the document.
    Refused with 409 while a processing job is active. The same bytes as the current version: no-op.
    A category a person chose is let go (``category_released``) while an approval flow for a specific
    category could apply to the document (M13, :func:`app.approvals.release_category_for_new_content`).
    A pending approval request is cancelled (``approval_request_cancelled``, audited as
    ``approval_request.cancelled_by_new_version``; M13, :func:`app.approvals.cancel_for_new_version`).
    """
    enforce(request, "upload", settings().rate_limit_upload)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.member, scope="documents:write")
    require_document(db, org_id, user, document_id, write=True)
    content, mime, ext, page_count = _validated_upload(file)
    plans.check_upload_quota(db, org_id, file_bytes=len(content), page_count=page_count, is_new_document=False)
    item = db.scalar(
        select(Document)
        .where(Document.id == document_id, Document.organization_id == org_id, Document.deleted_at.is_(None))
        .with_for_update()
    )
    if item is None:
        raise HTTPException(404, "DOCUMENT_NOT_FOUND")
    busy = db.scalar(
        select(ProcessingJob.id).where(
            ProcessingJob.document_id == item.id,
            ProcessingJob.status.in_([JobStatus.queued, JobStatus.processing, JobStatus.ocr_processing,
                                      JobStatus.extracting, JobStatus.validating]),
        )
    )
    if busy is not None:
        raise HTTPException(409, "DOCUMENT_BUSY")
    checksum = hashlib.sha256(content).hexdigest()
    if checksum == item.checksum:
        return {"document_id": str(item.id), "status": "unchanged"}
    key = owned_key(org_id, f"{org_id}/{uuid.uuid4()}{ext}")
    storage.put(key, content)
    try:
        prior_attempt = db.scalar(
            select(func.coalesce(func.max(ProcessingJob.attempt), 0)).where(ProcessingJob.document_id == item.id)
        )
        item.storage_key, item.checksum, item.page_count = key, checksum, page_count
        item.mime_type = mime
        item.size_bytes = len(content)
        item.filename = sanitize_filename(file.filename)
        item.indexed_at = None
        last_version = db.scalar(
            select(func.coalesce(func.max(DocumentVersion.version), 0)).where(DocumentVersion.document_id == item.id)
        )
        version_number = int(last_version or 0) + 1
        queued_at = utcnow()  # shared by the version and its job (see the upload above)
        db.add(DocumentVersion(document_id=item.id, version=version_number, storage_key=key, checksum=checksum,
                               created_at=queued_at))
        job = ProcessingJob(organization_id=org_id, document_id=item.id, status=JobStatus.queued,
                            attempt=int(prior_attempt or 0) + 1, document_version=version_number,
                            created_at=queued_at)
        db.add(job)
        db.add(UsageRecord(organization_id=org_id, metric="pages_reserved", quantity=page_count, document_id=item.id))
        # M13: a category a person chose (a member, or an admin under an audited override) was chosen for
        # the previous content. While a flow for a specific category could apply, the new content gets its
        # category from processing, not from that choice (audited); meanwhile no one-step approval.
        category_released = approvals.release_category_for_new_content(
            db,
            org_id,
            item,
            actor_id=user.id if isinstance(user, User) else None,
            api_key_id=user.key.id if isinstance(user, ApiPrincipal) else None,
        )
        # M13: a pending approval request was opened on the previous content. It is cancelled now, not when
        # the new version is processed: if processing fails no newer run appears, and the old flow could
        # still approve the previous content's data while the document shows the new file (audited).
        cancelled_request = approvals.cancel_for_new_version(
            db,
            org_id,
            item.id,
            version=version_number,
            actor_id=user.id if isinstance(user, User) else None,
            api_key_id=user.key.id if isinstance(user, ApiPrincipal) else None,
        )
        audit(db, "document.version", "document", str(item.id), user, org_id)
        db.commit()
    except IntegrityError:
        db.rollback()
        storage.delete(key)
        raise HTTPException(409, "DUPLICATE_DOCUMENT") from None
    except Exception:
        db.rollback()
        storage.delete(key)
        raise
    _enqueue(job.id)
    return {
        "document_id": str(item.id),
        "job_id": str(job.id),
        "status": job.status.value,
        "category_released": category_released,
        "approval_request_cancelled": str(cancelled_request) if cancelled_request else None,
    }


@router.get("/api/v1/documents/{document_id}/versions")
def list_document_versions(
    document_id: uuid.UUID,
    organization_id: str,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    """Chronological immutable version history for a document."""
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    item = require_document(db, org_id, user, document_id)
    versions = db.scalars(
        select(DocumentVersion)
        .where(DocumentVersion.document_id == item.id)
        .order_by(DocumentVersion.created_at.desc())
    ).all()
    return [
        {
            "id": str(v.id),
            "document_id": str(v.document_id),
            "version": v.version,
            "checksum": v.checksum,
            "created_at": v.created_at,
        }
        for v in versions
    ]


def _extract_version_pages(blob: bytes, filename: str, fallback_mime: str) -> list[str]:
    try:
        mime = formats.detect_format(filename, blob).mime_type
    except formats.UnsafeFormat:
        mime = fallback_mime
    fmt = formats.format_from_mime(mime)
    if fmt == "docx":
        return list(extract_docx_pages(blob))
    if fmt == "pdf":
        return list(extract_pdf_pages(blob))
    return list(extract_any_pages(blob, mime).pages)


def _version_lines(pages: list[str]) -> list[str]:
    lines: list[str] = []
    for idx, page in enumerate(pages, start=1):
        lines.append(f"[Página {idx}]")
        lines.extend(line.rstrip() for line in (page or "").splitlines())
    return lines


@router.get("/api/v1/documents/{document_id}/versions/diff")
def diff_document_versions(
    document_id: uuid.UUID,
    organization_id: str,
    from_version: int | None = None,
    to_version: int | None = None,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Compare extracted textual lines between two immutable versions of an authorized document."""
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    item = require_document(db, org_id, user, document_id)
    versions = list(
        db.scalars(
            select(DocumentVersion)
            .where(DocumentVersion.document_id == item.id)
            .order_by(DocumentVersion.version.asc())
        ).all()
    )
    if len(versions) < 2:
        raise HTTPException(409, "MULTIPLE_VERSIONS_REQUIRED")
    by_num = {v.version: v for v in versions}
    v_from = by_num.get(from_version) if from_version is not None else versions[-2]
    v_to = by_num.get(to_version) if to_version is not None else versions[-1]
    if v_from is None or v_to is None:
        raise HTTPException(404, "DOCUMENT_VERSION_NOT_FOUND")
    try:
        blob_from = storage.get(owned_key(org_id, v_from.storage_key))
        blob_to = storage.get(owned_key(org_id, v_to.storage_key))
    except (StorageAccessError, FileNotFoundError):
        raise HTTPException(404, "DOCUMENT_VERSION_NOT_FOUND") from None

    try:
        pages_from = _extract_version_pages(blob_from, item.filename, item.mime_type)
        pages_to = _extract_version_pages(blob_to, item.filename, item.mime_type)
    except ProcessingError as exc:
        raise HTTPException(422, exc.code) from None
    lines_from = _version_lines(pages_from)
    lines_to = _version_lines(pages_to)

    raw_diff = list(
        difflib.unified_diff(
            lines_from,
            lines_to,
            fromfile=f"v{v_from.version}",
            tofile=f"v{v_to.version}",
            lineterm="",
            n=2,
        )
    )
    diff_rows: list[dict[str, str]] = []
    added = 0
    removed = 0
    for row in raw_diff[2:]:  # skip --- / +++ file headers
        if row.startswith("+"):
            added += 1
            kind = "add"
        elif row.startswith("-"):
            removed += 1
            kind = "remove"
        elif row.startswith("@@"):
            kind = "hunk"
        else:
            kind = "context"
        if len(diff_rows) < 400:
            diff_rows.append({"type": kind, "text": row})

    return {
        "document_id": str(item.id),
        "filename": item.filename,
        "from_version": v_from.version,
        "to_version": v_to.version,
        "stats": {
            "added": added,
            "removed": removed,
            "changed": added + removed,
            "truncated": len(raw_diff) - 2 > 400,
        },
        "lines": diff_rows,
        "clause_diff": clause_compare.compare_clause_sets(pages_from, pages_to),
    }


@router.get("/api/v1/documents/{document_id}/status")
def document_status(
    document_id: uuid.UUID,
    organization_id: str,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    require_document(db, org_id, user, document_id)
    job = db.scalar(
        select(ProcessingJob)
        .where(ProcessingJob.document_id == document_id, ProcessingJob.organization_id == org_id)
        .order_by(ProcessingJob.created_at.desc())
    )
    if not job:
        raise HTTPException(404, "DOCUMENT_NOT_FOUND")
    return {
        "document_id": str(document_id),
        "job_id": str(job.id),
        "status": job.status.value,
        "failure_code": job.failure_code,
        "failure_message": job.failure_message,
        "attempt": job.attempt,
        "retry_count": job.retry_count,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "completed_at": job.completed_at,
    }


@router.get("/api/v1/documents/{document_id}")
def document(
    document_id: uuid.UUID,
    organization_id: str,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    item = require_document(db, org_id, user, document_id)
    return {
        "id": str(item.id),
        "filename": item.filename,
        "mime_type": item.mime_type,
        "size_bytes": item.size_bytes,
        "pages": item.page_count,
        "category": item.category,
        "category_source": item.category_source,
        "category_needs_review": bool(item.category_needs_review),
        "tags": list(item.tags or []),
        "tables_detected": item.tables_detected,
        "protected": bool(item.protected),
        "project_id": str(item.project_id),
        "created_at": item.created_at,
    }


@router.get("/api/v1/documents/{document_id}/preview")
def document_preview(
    document_id: uuid.UUID,
    organization_id: str,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Extracted page text and OCR confidence for safe in-app preview across all formats."""
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    item = require_document(db, org_id, user, document_id)
    pages = db.scalars(
        select(DocumentPage)
        .where(DocumentPage.document_id == item.id)
        .order_by(DocumentPage.page_number.asc())
    ).all()
    return {
        "document_id": str(item.id),
        "filename": item.filename,
        "mime_type": item.mime_type,
        "category": item.category,
        "tags": list(item.tags or []),
        "tables_detected": item.tables_detected,
        "pages": [
            {
                "page_number": p.page_number,
                "text": p.text or "",
                "ocr_used": p.ocr_used,
                "ocr_confidence": p.ocr_confidence,
            }
            for p in pages
        ],
    }


class DocumentMetadataInput(BaseModel):
    category: str | None = Field(default=None, max_length=64)
    tags: list[str] | None = Field(default=None, max_length=20)
    protected: bool | None = None


@router.patch("/api/v1/documents/{document_id}/metadata")
def update_document_metadata(
    document_id: uuid.UUID,
    organization_id: str,
    payload: DocumentMetadataInput,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    org_id = api_support.organization_id(organization_id)
    member = membership(org_id, user, db, Role.member, scope="documents:write")
    item = require_document(db, org_id, user, document_id, write=True)
    is_admin_person = isinstance(user, User) and member is not None and member.role in (Role.owner, Role.admin)
    category_verdict = approvals.CATEGORY_FREE
    if payload.category is not None:
        # M13: the category decides which approval flow signs the document off. Under a flow (one applies,
        # or a request is pending), or with no category yet while a flow for a specific category could
        # apply, only an admin signed in as a person changes it, audited apart.
        category_verdict = approvals.category_change(db, org_id, item, admin_person=is_admin_person)
        if category_verdict == approvals.CATEGORY_REFUSED:
            raise HTTPException(409, "APPROVAL_WORKFLOW_REQUIRED")
    if payload.protected is not None:
        if not is_admin_person:
            raise HTTPException(403, "FORBIDDEN")
        item.protected = bool(payload.protected)
    previous_category = item.category
    if payload.category is not None:
        previous_category = item.category
        item.category = payload.category.strip().lower()[:64] or None
        # A person's choice (M3): processing and reclassification never replace it, and it leaves the
        # classification review queue. Clearing it hands the document back to automatic classification.
        item.category_source = "manual" if item.category else None
        item.category_needs_review = False
        if category_verdict == approvals.CATEGORY_ADMIN_OVERRIDE:
            assert isinstance(user, User)
            approvals.audit_category_override(db, org_id, item, previous_category, user)
    if payload.tags is not None:
        cleaned = sorted({t.strip().lower()[:40] for t in payload.tags if t.strip()})[:20]
        item.tags = cleaned
    audit(db, "document.metadata", "document", str(item.id), user, org_id)
    db.commit()
    if item.category != previous_category:
        automations.emit(automations.CLASSIFICATION_CHANGED, org_id, item.id, uuid.uuid4())
        db.refresh(item)  # an automation may have tagged the document meanwhile
    return {
        "id": str(item.id),
        "category": item.category,
        "category_source": item.category_source,
        "tags": list(item.tags or []),
        "protected": bool(item.protected),
    }


@router.delete("/api/v1/documents/{document_id}", status_code=204)
def delete_document(
    document_id: uuid.UUID,
    organization_id: str,
    confirm: bool = Query(default=False),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Delete a document: the stored objects and extracted text go now; the remaining
    derived records (extraction values, jobs) are hard-deleted by the retention job
    after ``retention_deleted_days`` (see docs/DATA_RETENTION.md)."""
    org_id = api_support.organization_id(organization_id)
    delete_scopes: str | tuple[str, ...] = (
        "documents:delete"
        if settings().require_explicit_delete_scope
        else ("documents:delete", "documents:write")
    )
    member = membership(org_id, user, db, Role.member, scope=delete_scopes)
    require_document(db, org_id, user, document_id, write=True)  # phase 3C: project write access
    item = db.scalar(
        select(Document)
        .where(
            Document.id == document_id,
            Document.organization_id == org_id,
            Document.deleted_at.is_(None),
        )
        .with_for_update()
    )
    if not item:
        raise HTTPException(404, "DOCUMENT_NOT_FOUND")
    if item.protected:
        if isinstance(user, ApiPrincipal) or member is None or member.role not in (Role.owner, Role.admin):
            raise HTTPException(409, "DOCUMENT_PROTECTED")
        if not confirm:
            raise HTTPException(409, "DOCUMENT_PROTECTED_CONFIRM_REQUIRED")
    keys = {item.storage_key} | set(
        db.scalars(
            select(DocumentVersion.storage_key).where(DocumentVersion.document_id == item.id)
        )
    )
    item.deleted_at = datetime.now(UTC)
    scrub_derived_text(db, item.id)
    vector_index.queue_deletion(db, org_id, item.id)  # same transaction: cannot be lost
    audit(db, "document.delete", "document", str(item.id), user, org_id)
    db.commit()
    _kick_vector_deletions()
    if delete_objects(org_id, keys):
        # The record is already gone; the orphaned object is reconciled by operations.
        logger.warning("storage cleanup incomplete for deleted document %s", document_id)
    return Response(status_code=204)


@router.post("/api/v1/documents/{document_id}/restore")
def restore_document(
    document_id: uuid.UUID,
    organization_id: str,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Restore a soft-deleted document shell within the retention grace window (admin/owner only)."""
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.admin)
    item = db.scalar(
        select(Document)
        .where(
            Document.id == document_id,
            Document.organization_id == org_id,
            Document.deleted_at.is_not(None),
        )
        .with_for_update()
    )
    if item is None:
        raise HTTPException(404, "DOCUMENT_NOT_FOUND")
    item.deleted_at = None
    # The delete dropped the searchable field values; the extraction itself was kept.
    field_index.reindex_document(db, org_id, item.id)
    audit(db, "document.restore", "document", str(item.id), user, org_id)
    db.commit()
    return {"id": str(item.id), "restored": True, "filename": item.filename}


@router.get("/api/v1/documents/{document_id}/download")
def download(
    document_id: uuid.UUID,
    organization_id: str,
    inline: bool = False,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    item = require_document(db, org_id, user, document_id)
    frame_ancestors = " ".join(o.strip() for o in settings().cors_origins.split(",") if o.strip())
    try:
        # The key must live under the caller's organization prefix, independently of the
        # database lookup above.
        content = storage.get(owned_key(org_id, item.storage_key))
    except (StorageAccessError, FileNotFoundError):
        raise HTTPException(404, "DOCUMENT_NOT_FOUND") from None
    return Response(
        content,
        media_type=item.mime_type,
        headers={
            "Content-Disposition": content_disposition(item.filename, inline=inline),
            # Only the configured web origins may embed the PDF viewer.
            "Content-Security-Policy": f"default-src 'none'; frame-ancestors {frame_ancestors}",
            "Cache-Control": "private, no-store",
        },
    )


def _latest_run(db: Session, org_id: uuid.UUID, document_id: uuid.UUID) -> ExtractionRun:
    run = db.scalar(
        select(ExtractionRun)
        .where(
            ExtractionRun.document_id == document_id,
            ExtractionRun.organization_id == org_id,
            ExtractionRun.status == RunStatus.completed,
        )
        .order_by(ExtractionRun.created_at.desc())
    )
    if not run:
        raise HTTPException(404, "EXTRACTION_NOT_FOUND")
    return run


def _flagged_fields(run: ExtractionRun) -> set[str]:
    issues = run.validation_issues or []
    flagged = {str(i["field"]) for i in issues if i.get("field")}
    for issue in issues:
        if issue.get("rule") != "low_ocr_confidence":
            continue
        # An unreliable scan taints every value read from it. On a mixed PDF the issue lists those
        # fields; without the list (fully scanned documents, older runs) that is every field.
        scope = issue.get("fields")
        if isinstance(scope, list):
            flagged |= {name for name in scope if isinstance(name, str)}
        else:
            flagged |= set((run.result or {}).get("fields", {}))
    return flagged


def _review_state(run: ExtractionRun, fields: list[ExtractionField]) -> dict[str, object]:
    """``not_required`` | ``pending`` | ``approved`` plus the fields still awaiting a human."""
    flagged = _flagged_fields(run)
    pending = sorted(f.name for f in fields if f.name in flagged and not f.manually_verified)
    if run.reviewed_at is not None:
        state = "approved"
    elif run.requires_review:
        state = "pending"
    else:
        state = "not_required"
    return {
        "status": state,
        "pending_fields": pending if state == "pending" else [],
        "approved_at": run.reviewed_at,
    }


def _field_trust(f: ExtractionField, flagged: set[str], source: str | None = None) -> str:
    """What a consumer may assume about a value, strongest first.

    ``human_reviewed``          a person confirmed or corrected it;
    ``automatic_evidenced``     extracted by the model, found in the document's own text (embedded
                                text or DOCX), no open issue;
    ``automatic_evidenced_ocr`` the same, but the text it was found in came from OCR: the value
                                matches what the OCR read, which does not prove the scan was read
                                right (an OCR misreading copied by the model matches too);
    ``automatic_unverified``    extracted by the model without that support (not located in the
                                text, flagged by validation, or from a run predating provenance).
    """
    if f.manually_verified:
        return "human_reviewed"
    if f.evidence_status in ("exact", "normalized") and f.name not in flagged:
        return "automatic_evidenced_ocr" if source == "ocr" else "automatic_evidenced"
    return "automatic_unverified"


def _evidence_source(page: int | None, ocr_pages: set[int], text_source: str) -> str | None:
    if page is None:
        return None
    if text_source == "docx":
        return "docx"
    return "ocr" if page in ocr_pages else "embedded_text"


def _extraction_payload(db: Session, org_id: uuid.UUID, document_id: uuid.UUID) -> dict[str, Any]:
    """The extraction view shared by the read and export endpoints. Callers authorize first."""
    document = live_document(db, org_id, document_id)
    run = _latest_run(db, org_id, document_id)
    fields = list(
        db.scalars(select(ExtractionField).where(ExtractionField.extraction_run_id == run.id)).all()
    )
    flagged = _flagged_fields(run)
    corrections: dict[uuid.UUID, int] = {}
    if fields:
        counted = db.execute(
            select(ExtractionFieldCorrection.field_id, func.count())
            .where(
                ExtractionFieldCorrection.field_id.in_([f.id for f in fields]),
                ExtractionFieldCorrection.organization_id == org_id,
            )
            .group_by(ExtractionFieldCorrection.field_id)
        ).all()
        corrections = {field_id: int(count) for field_id, count in counted}
    ocr_pages = set(
        db.scalars(
            select(DocumentPage.page_number).where(
                DocumentPage.document_id == document.id, DocumentPage.ocr_used.is_(True)
            )
        ).all()
    )
    ocr_used = bool(ocr_pages)
    text_source = (
        "docx" if document.mime_type == DOCX_MIME else ("ocr" if ocr_used else "embedded_text")
    )
    return {
        "run_id": str(run.id),
        "document_id": str(document.id),
        "result": run.result,
        "requires_review": run.requires_review,
        "validation_issues": run.validation_issues,
        "review": _review_state(run, fields),
        "method": {
            "kind": "rules" if run.provider == "rules" else "llm",
            "text_source": text_source,
            "confidence_calibrated": bool((run.result or {}).get("confidence_calibration")),
        },
        "model": {
            "provider": run.provider,
            "name": run.model,
            "prompt_tokens": run.prompt_tokens,
            "completion_tokens": run.completion_tokens,
            "estimated_cost_usd": run.estimated_cost,
        },
        "fields": [
            {
                "id": str(f.id),
                "name": f.name,
                "value": f.value,
                "original_value": f.original_value,
                # Self-reported by the model and not calibrated: a ranking hint, not a probability.
                "confidence": f.confidence,
                "manually_verified": f.manually_verified,
                "needs_review": f.name in flagged and not f.manually_verified,
                "correction_reason": f.correction_reason,
                "corrected_at": f.corrected_at,
                "correction_count": corrections.get(f.id, 0),
                "trust": _field_trust(f, flagged, _evidence_source(f.page_number, ocr_pages, text_source)),
                "evidence": {
                    "status": f.evidence_status or "unavailable",
                    "document_id": str(document.id),
                    "page": f.page_number,
                    "snippet": f.source_text,
                    # Where the cited text came from. "ocr": the value matches what the OCR read,
                    # which shows the model copied the scan, not that the scan was read right.
                    "source": _evidence_source(f.page_number, ocr_pages, text_source),
                },
            }
            for f in fields
        ],
    }


@router.get("/api/v1/documents/{document_id}/extraction")
def extraction(
    document_id: uuid.UUID,
    organization_id: str,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    require_document(db, org_id, user, document_id)
    return _extraction_payload(db, org_id, document_id)


@router.patch("/api/v1/extraction-fields/{field_id}")
def edit_field(
    field_id: uuid.UUID,
    organization_id: str,
    request: Request,
    value: object = Body(None),
    reason: str | None = Query(default=None, max_length=200),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Correct (or, with an unchanged value, confirm) one extracted field.

    ``original_value`` is never overwritten, so every correction stays comparable with
    what the model produced; ``reason`` records why a person changed it. A JSON ``null``
    body clears the value (e.g. a hallucinated field); an empty body is rejected.
    """
    if request.headers.get("content-length") in (None, "", "0"):
        raise HTTPException(422, "VALUE_REQUIRED")
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.member, scope="documents:write")
    if len(json.dumps(value, default=str)) > MAX_FIELD_VALUE_BYTES:
        raise HTTPException(413, "FIELD_VALUE_TOO_LARGE")
    row = db.execute(
        select(ExtractionField, ExtractionRun)
        .join(ExtractionRun, ExtractionRun.id == ExtractionField.extraction_run_id)
        .join(Document, Document.id == ExtractionRun.document_id)
        .where(
            ExtractionField.id == field_id,
            ExtractionRun.organization_id == org_id,
            Document.deleted_at.is_(None),
        )
    ).first()
    if not row:
        raise HTTPException(404, "FIELD_NOT_FOUND")
    # Phase 3C: the field's document decides, and changing it needs project write access.
    require_document(db, org_id, user, row[1].document_id, write=True, not_found="FIELD_NOT_FOUND")
    field = row[0]
    cleaned_reason = (reason or "").strip() or None
    changed = value != field.original_value
    previous = field.value
    field.value = value
    field.manually_verified = True
    field.correction_reason = cleaned_reason or ("unspecified" if changed else "confirmed")
    field.corrected_by = user.id if isinstance(user, User) else None
    field.corrected_at = utcnow()
    # Every step is kept, not only the last one (GET /extraction-fields/{id}/history).
    correction = ExtractionFieldCorrection(
        organization_id=org_id,
        document_id=row[1].document_id,
        field_id=field.id,
        previous_value=previous,
        new_value=value,
        reason=field.correction_reason,
        corrected_by=field.corrected_by,
        created_at=field.corrected_at,
    )
    db.add(correction)
    field_index.update_field(db, row[1], field)
    audit(db, "extraction.edit", "extraction_field", str(field.id), user, org_id)
    # M13: a new value (not a confirmation) leaves a pending approval request unable to be approved
    # (APPROVAL_FIELDS_CHANGED); record on the request who corrected which field, and tell the caller.
    blocked_request = None
    if previous != value:
        blocked_request = approvals.audit_correction_under_request(
            db,
            org_id,
            row[1].document_id,
            field_id=field.id,
            field_name=field.name,
            actor_id=user.id if isinstance(user, User) else None,
            api_key_id=user.key.id if isinstance(user, ApiPrincipal) else None,
        )
    db.commit()
    if value != previous:
        # Automations (M18), after the commit, in their own transaction; a confirmation is no correction.
        automations.emit(automations.EXTRACTION_CORRECTED, org_id, row[1].document_id, correction.id)
    return {
        "id": str(field.id),
        "value": field.value,
        "manually_verified": True,
        "changed": changed,
        "correction_reason": field.correction_reason,
        "approval_request_blocked": str(blocked_request) if blocked_request else None,
    }


@router.get("/api/v1/extraction-fields/{field_id}/history")
def field_history(
    field_id: uuid.UUID,
    organization_id: str,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """The model's value and every correction of one field, oldest first."""
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    row = db.execute(
        select(ExtractionField, ExtractionRun)
        .join(ExtractionRun, ExtractionRun.id == ExtractionField.extraction_run_id)
        .join(Document, Document.id == ExtractionRun.document_id)
        .where(
            ExtractionField.id == field_id,
            ExtractionRun.organization_id == org_id,
            Document.deleted_at.is_(None),
        )
    ).first()
    if not row:
        raise HTTPException(404, "FIELD_NOT_FOUND")
    require_document(db, org_id, user, row[1].document_id, not_found="FIELD_NOT_FOUND")
    field = row[0]
    steps = db.execute(
        select(ExtractionFieldCorrection, User.email)
        .outerjoin(User, User.id == ExtractionFieldCorrection.corrected_by)
        .where(
            ExtractionFieldCorrection.field_id == field.id,
            ExtractionFieldCorrection.organization_id == org_id,
        )
        .order_by(ExtractionFieldCorrection.created_at, ExtractionFieldCorrection.id)
    ).all()
    return {
        "field_id": str(field.id),
        "name": field.name,
        "original_value": field.original_value,
        "value": field.value,
        "corrections": [
            {
                "previous_value": step.previous_value,
                "new_value": step.new_value,
                "changed": step.previous_value != step.new_value,
                "reason": step.reason,
                # The person's email only for a signed-in member; an API key gets the user id alone, so
                # an integration never collects staff emails. Both are None for a change made with a key.
                "corrected_by": email if isinstance(user, User) else None,
                "corrected_by_user_id": str(step.corrected_by) if step.corrected_by else None,
                "corrected_at": step.created_at,
            }
            for step, email in steps
        ],
    }


def sign_off_extraction(
    db: Session, org_id: uuid.UUID, run: ExtractionRun, user: User | ApiPrincipal
) -> list[str]:
    """Sign off one extraction run: the one-step approval, also used by approval workflows (M13).

    Returns the flagged fields still awaiting a human and changes nothing while there are any; otherwise
    marks the run approved by ``user`` and audits it. The caller checks access and commits."""
    fields = list(
        db.scalars(select(ExtractionField).where(ExtractionField.extraction_run_id == run.id)).all()
    )
    pending = _review_state(run, fields)["pending_fields"]
    if isinstance(pending, list) and pending:
        return [str(name) for name in pending]
    run.reviewed_at = utcnow()
    run.reviewed_by = user.id if isinstance(user, User) else None
    audit(db, "extraction.approve", "extraction_run", str(run.id), user, org_id)
    return []


@router.post("/api/v1/documents/{document_id}/review/approve", response_model=None)
def approve_review(
    document_id: uuid.UUID,
    organization_id: str,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, object] | JSONResponse:
    """Human sign-off. Refused while any flagged field is still unverified.

    Refused (409 ``APPROVAL_WORKFLOW_REQUIRED``) for everyone, people and API keys, admins included, while
    the document has a pending approval request or an active approval flow (M13) applies to it: then
    only the flow's final approval signs the extraction off. Refused too (409 ``APPROVAL_CATEGORY_REQUIRED``)
    while the document has no category and a flow for a specific category could apply to it: which flow
    signs it off is not decided yet (an admin sets the category, audited). Refused (409
    ``APPROVAL_CONTENT_CHANGED``) when the newest completed run predates the document's newest version
    (the version failed to process or is still processing): its data are the previous content's, which the
    document no longer shows."""
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.member, scope="documents:write")
    document = require_document(db, org_id, user, document_id, write=True)
    if approvals.workflow_required(db, org_id, document):
        raise HTTPException(409, "APPROVAL_WORKFLOW_REQUIRED")
    if approvals.category_unsettled(db, org_id, document):
        raise HTTPException(409, "APPROVAL_CATEGORY_REQUIRED")
    run = _latest_run(db, org_id, document_id)
    if approvals.run_superseded(db, org_id, document_id, run.id):
        raise HTTPException(409, "APPROVAL_CONTENT_CHANGED")
    pending = sign_off_extraction(db, org_id, run, user)
    if pending:
        return JSONResponse(
            status_code=409,
            content={"detail": "REVIEW_INCOMPLETE", "pending_fields": pending},
        )
    db.commit()
    return {"run_id": str(run.id), "status": "approved", "approved_at": run.reviewed_at}


@router.get("/api/v1/review/queue")
def review_queue(
    organization_id: str,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    """Documents whose latest extraction needs a human and has not been signed off."""
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    latest = (
        select(ExtractionRun.document_id, func.max(ExtractionRun.created_at).label("at"))
        .where(ExtractionRun.organization_id == org_id, ExtractionRun.status == RunStatus.completed)
        .group_by(ExtractionRun.document_id)
        .subquery()
    )
    rows = db.execute(
        select(ExtractionRun, Document)
        .join(Document, Document.id == ExtractionRun.document_id)
        .join(
            latest,
            (latest.c.document_id == ExtractionRun.document_id)
            & (latest.c.at == ExtractionRun.created_at),
        )
        .where(
            ExtractionRun.organization_id == org_id,
            ExtractionRun.requires_review.is_(True),
            ExtractionRun.reviewed_at.is_(None),
            Document.deleted_at.is_(None),
            Document.project_id.in_(accessible_project_ids(db, org_id, user)),
        )
        .order_by(ExtractionRun.created_at.asc())
        .limit(100)
    ).all()
    return [
        {
            "document_id": str(doc.id),
            "filename": doc.filename,
            "run_id": str(run.id),
            "issue_count": len(run.validation_issues or []),
            "flagged_fields": sorted(_flagged_fields(run)),
            "created_at": run.created_at,
        }
        for run, doc in rows
    ]


_FIELD_REVIEW_LABELS = {
    "human_reviewed": "Revisado por una persona",
    "needs_review": "Pendiente de revisión",
    "automatic": "Automático, sin revisión pendiente",
}
_DOCUMENT_REVIEW_LABELS = {"approved": "Aprobada", "pending": "Pendiente", "not_required": "No requerida"}


def _field_review_label(f: dict[str, Any]) -> str:
    if f["manually_verified"]:
        return _FIELD_REVIEW_LABELS["human_reviewed"]
    return _FIELD_REVIEW_LABELS["needs_review" if f["needs_review"] else "automatic"]


@router.get("/api/v1/documents/{document_id}/export")
def export(
    document_id: uuid.UUID,
    organization_id: str,
    request: Request,
    format: str = Query(default="json", pattern="^(json|csv|xlsx|docx|pdf)$"),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    """The latest extraction as JSON, CSV, XLSX (one row per field, every column) or DOCX/PDF (M16: field,
    value, review state, page and the literal evidence snippet of each field)."""
    if format in ("docx", "pdf"):  # the rendered formats cost more; json/csv/xlsx keep their old limits
        enforce(request, "export", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="exports:read")
    document = require_document(db, org_id, user, document_id)
    data = _extraction_payload(db, org_id, document_id)
    fields: list[dict[str, Any]] = data["fields"]
    review_status = data["review"]["status"]
    audit(db, "document.export", "document", str(document.id), user, org_id)
    db.commit()
    stem = "extraccion-" + document.filename.rsplit(".", 1)[0]

    if format == "json":
        return exporting.export_response(
            exporting.ExportFile(
                json.dumps(data, default=str).encode("utf-8"),
                "application/json",
                exporting.export_filename(stem, "json"),
            )
        )
    if format in ("csv", "xlsx"):
        columns = [
            "name",
            "value",
            "original_value",
            "confidence",
            "manually_verified",
            "needs_review",
            "correction_reason",
            "review_status",
            "trust",
            "evidence_status",
            "evidence_page",
            "evidence_snippet",
        ]
        # exporting cleans control characters, then neutralizes formulas (document text may start
        # with = + - @) and writes dicts and lists as JSON text.
        rows: list[list[object]] = [
            [
                f["name"],
                f["value"],
                f["original_value"],
                f["confidence"],
                f["manually_verified"],
                f["needs_review"],
                f["correction_reason"],
                review_status,
                f["trust"],
                f["evidence"]["status"],
                f["evidence"]["page"],
                f["evidence"]["snippet"],
            ]
            for f in fields
        ]
        return exporting.export_response(exporting.export_table(rows, columns, format, "Extraction", filename=stem))
    rows = [
        [
            f["name"],
            f["value"],
            _field_review_label(f),
            f["evidence"]["page"] if f["evidence"]["page"] is not None else "—",
            f["evidence"]["snippet"] or "Sin fragmento localizado en el documento",
            f["evidence"]["status"],
        ]
        for f in fields
    ]
    file = exporting.export_table(
        rows,
        ["Campo", "Valor", "Revisión", "Página", "Fragmento de evidencia", "Estado de evidencia"],
        format,
        "Extracción de datos",
        filename=stem,
        details=[
            f"Documento: {document.filename}",
            "Estado de revisión del documento: " + _DOCUMENT_REVIEW_LABELS.get(review_status, review_status),
            (
                "Cada valor lleva la página y el fragmento literal del documento que lo respalda; un valor "
                "sin fragmento no tiene evidencia localizada y debe revisarse."
            ),
        ],
        widths=[1.3, 1.8, 1.4, 0.5, 4.0, 1.0],
    )
    return exporting.export_response(file)
