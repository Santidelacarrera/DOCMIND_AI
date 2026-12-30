"""Close an organization at the end of its contract: count it, hand everything over, delete everything.

Operator tool (``scripts/close_organization.py``; guide: docs/CIERRE_DE_CLIENTE.md). It reads and deletes
across tables with the system session, so it is never called from the API or a scheduled task.

* :func:`describe` only counts: rows per table, files, bytes and what would stop the deletion.
* :func:`export_organization` writes one zip: the original files with their versions, each live document's
  latest extraction with its corrections (JSON and one CSV), projects, members, rules, approvals and the
  audit history, plus an index with the SHA-256 of every file. Columns are listed one by one
  (``_TABLE_FILES``), so a secret can only get in by being added there. :data:`NOT_EXPORTED` says what
  stays out and why, and the index repeats it.
* :func:`close_organization` deletes. The order makes it resumable: entry is closed first (members become
  viewers, keys revoked), then vectors, then stored objects, and the rows go last, all in one
  transaction. A failure of the vector store or of storage stops it with every row still there, and the
  rows are what a second run needs to find the objects again.

Which rows belong to the organization is read from the models (:func:`organization_tables`), so a new
table with ``organization_id``, or one hanging from such a table, is counted and deleted without a change
here; ``tests/test_offboarding.py`` fails until it is seeded there and declared exported or not.
"""

import csv
import hashlib
import io
import json
import logging
import os
import re
import secrets
import tempfile
import uuid
import zipfile
import zlib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from typing import IO, Any, cast
from urllib.parse import urlsplit

from sqlalchemy import Column, ColumnElement, CursorResult, Table, delete, func, or_, select, update
from sqlalchemy.orm import Session

from app import vector_index
from app.agent.plan_runner import PLAN_TOOL, QUEUED, RUNNING
from app.api_support import sanitize_filename
from app.db import Base, SystemSessionLocal
from app.exporting import spreadsheet_cell
from app.job_state import TERMINAL_STATUSES
from app.models import (
    AgentPendingAction,
    ApiKey,
    AuditLog,
    Document,
    DocumentVersion,
    ExtractionField,
    ExtractionFieldCorrection,
    ExtractionRun,
    Invitation,
    InvitationStatus,
    Organization,
    OrganizationMember,
    OrganizationSubscription,
    PasswordResetToken,
    ProcessingJob,
    Project,
    ProjectMember,
    Role,
    RunStatus,
    User,
    VectorDeletion,
    Webhook,
    as_aware_utc,
    utcnow,
)
from app.plans import canonical_plan
from app.retention import delete_objects
from app.security import hash_password
from app.storage import StorageAccessError, owned_key, storage

logger = logging.getLogger("docmind.offboarding")

EXPORT_FORMAT = "documind-organization-export"
EXPORT_VERSION = 1
INDEX_NAME = "indice.json"
CLOSED_ACTION = "organization.closed"  # the one row that stays, with no organization and no personal data
CLOSING_ACTION = "organization.closing"  # a deletion has started; goes away with the organization
_BATCH = 50  # documents whose extraction is held in memory at once (files are read one at a time)
_CHUNK = 1024 * 1024

MESSAGES = {
    "ORGANIZATION_NOT_FOUND": "No existe una organización con ese id.",
    "NAME_MISMATCH": "El nombre de --confirm-name no es exactamente el de la organización. No se borró nada.",
    "EXPORT_REQUIRED": "Falta un export verificado (--export-file) o --skip-export. No se borró nada.",
    "EXPORT_FILE_EXISTS": "El archivo de destino ya existe; elija otro nombre.",
    "EXPORT_PATH_INVALID": "La carpeta de destino no existe.",
    "EXPORT_INVALID": "El archivo no es un export completo: falta algo o un hash no coincide. No se borró nada.",
    "EXPORT_OTHER_ORGANIZATION": "El export es de otra organización. No se borró nada.",
    "EXPORT_INCOMPLETE": "Al export le faltan originales o alguno no coincide con su hash (vea «problems» en su "
                         "índice). No se borró nada.",
    "EXPORT_OUTDATED": "Hay documentos, correcciones, proyectos, reglas o aprobaciones que el export no tiene. "
                       "No se borró nada: genere otro export y repita.",
    "JOBS_RUNNING": "Hay documentos en cola o en proceso. Espere a que terminen.",
    "PLANS_RUNNING": "Hay planes del asistente en ejecución. Espere a que terminen.",
    "ACTIVE_SUBSCRIPTION": "Hay una suscripción activa en una pasarela de pago. Cancélela primero.",
    "VECTOR_STORE_NOT_CONFIGURED": "Hay documentos indexados y QDRANT_URL no está configurado en este entorno.",
    "STORAGE_MISMATCH": "El almacenamiento configurado no tiene ningún archivo de esta organización: parece ser "
                        "otro. No se borró nada.",
    "VECTOR_STORE_UNAVAILABLE": "Qdrant no respondió. No se borró ninguna fila: repita el mismo comando.",
    "STORAGE_UNAVAILABLE": "El almacenamiento no respondió. No se borró ninguna fila: repita el mismo comando.",
    "STORAGE_DELETE_FAILED": "Quedaron archivos sin borrar. No se borró ninguna fila: repita el mismo comando.",
    "CHANGED_DURING_CLOSE": "Hubo cambios mientras se cerraba. No se borró ninguna fila: repita el mismo comando.",
}

# Zip path, table and the only columns that leave. Never a hash, a key, a token or a webhook address.
_TABLE_FILES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("proyectos.json", "projects", ("id", "name", "description", "created_at", "updated_at")),
    ("reglas/esquemas.json", "extraction_schemas",
     ("id", "project_id", "name", "description", "active", "created_at")),
    ("reglas/esquemas_versiones.json", "extraction_schema_versions",
     ("id", "schema_id", "version", "json_schema", "prompt_instructions", "created_at")),
    ("reglas/clasificacion.json", "classification_rules",
     ("id", "category", "label", "keywords", "min_hits", "priority", "active", "created_at", "updated_at")),
    ("reglas/alertas.json", "alert_rules",
     ("id", "project_id", "name", "kind", "params", "active", "created_at", "updated_at")),
    ("reglas/automatizaciones.json", "automation_rules",
     ("id", "project_id", "name", "event", "conditions", "actions", "active", "created_at", "updated_at")),
    ("reglas/flujos_de_aprobacion.json", "approval_workflows",
     ("id", "project_id", "name", "applies_to", "active", "separation_of_duties", "steps", "created_at",
      "updated_at")),
    ("aprobaciones/solicitudes.json", "approval_requests",
     ("id", "workflow_id", "document_id", "extraction_run_id", "status", "current_step", "steps",
      "separation_of_duties", "created_by", "created_at", "closed_at")),
    ("aprobaciones/decisiones.json", "approval_decisions",
     ("id", "request_id", "step", "user_id", "decision", "comment", "created_at")),
    ("auditoria.json", "audit_logs",
     ("id", "created_at", "action", "actor_id", "target_type", "target_id", "metadata")),
)
# Compared again before deleting. Not the audit history: exporting and closing add rows to it.
_CHECKED_TABLE_FILES = tuple(entry for entry in _TABLE_FILES if entry[1] != AuditLog.__tablename__)
# Tables the export covers: the generic ones above and those written by the functions below.
EXPORTED = frozenset({table for _, table, _ in _TABLE_FILES}) | {
    "organizations", "organization_members", "project_members", "webhooks", "documents", "document_versions",
    "extraction_runs", "extraction_fields", "extraction_field_corrections",
}
_PRIVATE = "Es privado de cada persona, que lo exporta en Privacidad antes del cierre."
_DERIVED = "Es una copia de trabajo o un registro interno que sale de los originales y las extracciones."
_CREDENTIAL = "Son credenciales de acceso."
_BILLING = "Es el consumo y la facturación del servicio."
NOT_EXPORTED: dict[str, str] = {
    "conversations": _PRIVATE,
    "conversation_messages": _PRIVATE,
    "user_semantic_memories": _PRIVATE,
    "query_history": _PRIVATE,
    "answer_feedback": _PRIVATE,
    "agent_pending_actions": _PRIVATE,
    "alert_notifications": _DERIVED,
    "document_pages": _DERIVED,
    "document_field_index": _DERIVED,
    "processing_jobs": _DERIVED,
    "processing_steps": _DERIVED,
    "automation_runs": _DERIVED,
    "webhook_deliveries": _DERIVED,
    "vector_deletions": _DERIVED,
    "api_keys": _CREDENTIAL,
    "invitations": _CREDENTIAL,
    "usage_records": _BILLING,
    "ai_usage_events": _BILLING,
    "organization_subscriptions": _BILLING,
    "billing_transactions": _BILLING,
    "billing_webhook_events": _BILLING,
}
_NOTICES = (
    (
        "Las conversaciones con el asistente, sus consultas y sus memorias son privadas de cada persona y no "
        "están aquí: cada quien exporta las suyas en Privacidad, con su cuenta, antes del cierre."
    ),
    "De los webhooks se entrega solo el servidor de destino, porque la dirección completa puede llevar una clave.",
    "Los documentos que ya se habían eliminado no se entregan.",
)
_CSV_COLUMNS = (
    "document_id", "filename", "project_id", "field", "value", "original_value", "confidence",
    "manually_verified", "page", "evidence_status", "evidence_snippet", "correction_reason", "corrected_at",
)


class CloseError(RuntimeError):
    """The export or the deletion stopped. ``code`` is a key of :data:`MESSAGES`."""

    def __init__(self, code: str, **details: object) -> None:
        super().__init__(code)
        self.code = code
        self.message = MESSAGES[code]
        self.details = details


# ------------------------------------------------------------------------------ what belongs to it
def _scope(table: Table, organization_id: uuid.UUID) -> ColumnElement[bool] | None:
    """The condition that selects this organization's rows of ``table``; None when it holds none."""
    if table.name == "organizations":
        return table.c.id == organization_id
    if "organization_id" in table.c:
        return table.c.organization_id == organization_id
    for fk in sorted(table.foreign_keys, key=lambda f: f.target_fullname):
        parent = Base.metadata.tables[fk.target_fullname.rsplit(".", 1)[0]]
        parent_scope = None if parent is table else _scope(parent, organization_id)
        if parent_scope is not None:
            return fk.parent.in_(select(fk.column).where(parent_scope))
    return None


def organization_tables(organization_id: uuid.UUID) -> list[tuple[Table, ColumnElement[bool]]]:
    """Every table with rows of an organization and the condition that selects them, parents first."""
    found = []
    for table in Base.metadata.sorted_tables:
        scope = _scope(table, organization_id)
        if scope is not None:
            found.append((table, scope))
    return found


def _organization(db: Session, organization_id: uuid.UUID, *, lock: bool = False) -> str:
    """The organization's name; :class:`CloseError` when it does not exist (or was already closed)."""
    query = select(Organization.name).where(Organization.id == organization_id)
    name = db.scalar(query.with_for_update() if lock else query)
    if name is None:
        closed_at = db.scalar(
            select(AuditLog.created_at)
            .where(AuditLog.action == CLOSED_ACTION, AuditLog.target_id == str(organization_id))
            .limit(1)
        )
        raise CloseError("ORGANIZATION_NOT_FOUND", closed_at=closed_at.isoformat() if closed_at else None)
    return name


def _referenced_keys(db: Session, organization_id: uuid.UUID) -> set[str]:
    versions = (
        select(DocumentVersion.storage_key)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(Document.organization_id == organization_id)
    )
    current = select(Document.storage_key).where(Document.organization_id == organization_id)
    return set(db.scalars(current)) | set(db.scalars(versions))


def _stored_keys(organization_id: uuid.UUID) -> set[str]:
    """Objects under the organization's prefix, those no row refers to included. Lists the whole store, as
    the daily reconciliation does."""
    prefix = f"{organization_id}/"
    try:
        return {key for key, _ in storage.list_objects() if key.startswith(prefix)}
    except Exception as exc:
        raise CloseError("STORAGE_UNAVAILABLE") from exc


def blockers(db: Session, organization_id: uuid.UUID) -> list[str]:
    """Why the organization cannot be deleted now (codes of :data:`MESSAGES`); empty when it can."""
    found = []
    if db.scalar(
        select(ProcessingJob.id)
        .where(ProcessingJob.organization_id == organization_id, ProcessingJob.status.not_in(TERMINAL_STATUSES))
        .limit(1)
    ) is not None:
        found.append("JOBS_RUNNING")
    if db.scalar(
        select(AgentPendingAction.id)
        .where(
            AgentPendingAction.organization_id == organization_id,
            AgentPendingAction.tool_name == PLAN_TOOL,
            or_(AgentPendingAction.status == QUEUED, AgentPendingAction.status.like(f"{RUNNING}:%")),
        )
        .limit(1)
    ) is not None:
        found.append("PLANS_RUNNING")
    sub = db.scalar(select(OrganizationSubscription).where(OrganizationSubscription.organization_id == organization_id))
    # Only a gateway goes on charging: a direct sale ("manual") has nothing to cancel there. A cancellation
    # "at period end" is over once that end passes, although the stored status does not change. A checkout
    # that was only opened leaves a real provider on a free plan with nothing to charge.
    if (
        sub is not None
        and sub.payment_provider not in ("none", "sandbox", "manual")
        and sub.status not in ("canceled", "expired")
        and not (
            sub.cancel_at_period_end
            and sub.current_period_end is not None
            and as_aware_utc(sub.current_period_end) <= utcnow()
        )
        and (sub.external_subscription_id or canonical_plan(sub.plan) != "FREE")
    ):
        found.append("ACTIVE_SUBSCRIPTION")
    if not vector_index.enabled():
        indexed = db.scalar(
            select(Document.id)
            .where(Document.organization_id == organization_id, Document.indexed_at.is_not(None)).limit(1)
        )
        pending = db.scalar(
            select(VectorDeletion.id)
            .where(VectorDeletion.organization_id == organization_id, VectorDeletion.done_at.is_(None)).limit(1)
        )
        if indexed is not None or pending is not None:
            found.append("VECTOR_STORE_NOT_CONFIGURED")
    return found


def _member_ids(db: Session, organization_id: uuid.UUID) -> list[uuid.UUID]:
    return list(db.scalars(
        select(OrganizationMember.user_id)
        .where(OrganizationMember.organization_id == organization_id)
        .order_by(OrganizationMember.user_id)
    ))


def _belongs_elsewhere(db: Session, user_id: uuid.UUID, organization_id: uuid.UUID) -> bool:
    return db.scalar(
        select(OrganizationMember.id)
        .where(OrganizationMember.user_id == user_id, OrganizationMember.organization_id != organization_id)
        .limit(1)
    ) is not None


def describe(organization_id: uuid.UUID) -> dict[str, Any]:
    """The simulation: what an export and a deletion would cover. Writes nothing."""
    with SystemSessionLocal() as db:
        name = _organization(db, organization_id)
        rows = {
            table.name: int(db.scalar(select(func.count()).select_from(table).where(scope)) or 0)
            for table, scope in organization_tables(organization_id)
        }
        live = (Document.organization_id == organization_id, Document.deleted_at.is_(None))
        size = int(db.scalar(select(func.coalesce(func.sum(Document.size_bytes), 0)).where(*live)) or 0)
        documents = int(db.scalar(select(func.count()).select_from(Document).where(*live)) or 0)
        referenced = _referenced_keys(db, organization_id)
        members = _member_ids(db, organization_id)
        elsewhere = sum(_belongs_elsewhere(db, user_id, organization_id) for user_id in members)
        found = blockers(db, organization_id)
    return {
        "mode": "simulation",
        "organization_id": str(organization_id),
        "name": name,
        "rows": rows,
        "live_documents": documents,
        # The size of an earlier version is not recorded: this is the current version of each document.
        "live_documents_bytes": size,
        "files_referenced": len(referenced),
        "files_stored": len(_stored_keys(organization_id)),
        "accounts_only_here": len(members) - elsewhere,
        "accounts_kept": elsewhere,
        "blockers": {code: MESSAGES[code] for code in found},
    }


# ------------------------------------------------------------------------------ export
@dataclass(frozen=True)
class _StoredFile:
    version: int
    key: str
    checksum: str
    path: str


@dataclass(frozen=True)
class _DocumentExport:
    id: uuid.UUID
    files: list[_StoredFile]
    path: str
    content: bytes  # the JSON of the document and its latest extraction
    rows: list[list[object]]  # the same fields, for the CSV


def _json_default(value: object) -> str:
    return value.isoformat() if isinstance(value, (date, datetime)) else str(value)


def _json(value: object, indent: int | None = None) -> bytes:
    text = json.dumps(value, ensure_ascii=False, default=_json_default, indent=indent)
    return text.encode("utf-8", "backslashreplace")  # a lone surrogate stays as its JSON escape


def _file_path(document: Document, version: int, key: str) -> str:
    """``documentos/<id>/v<n>-<name>``: the id and version make it unique, and the name keeps only letters,
    digits, ``_`` and ``-``, with the extension the server chose for the stored object."""
    stem = re.sub(r"[^\w-]+", "_", sanitize_filename(document.filename).rsplit(".", 1)[0]).strip("_")[:80]
    return f"documentos/{document.id}/v{version}-{stem or 'documento'}{PurePosixPath(key).suffix}"


def _document_export(db: Session, document: Document) -> _DocumentExport:
    versions = db.execute(
        select(DocumentVersion.version, DocumentVersion.storage_key, DocumentVersion.checksum)
        .where(DocumentVersion.document_id == document.id)
        .order_by(DocumentVersion.version)
    ).all()
    stored = [(int(version), str(key), str(checksum)) for version, key, checksum in versions]
    if document.storage_key not in {key for _, key, _ in stored}:  # a document older than its version history
        stored.insert(0, (0, document.storage_key, document.checksum))
    files = [_StoredFile(v, key, checksum, _file_path(document, v, key)) for v, key, checksum in stored]

    run = db.scalar(
        select(ExtractionRun)
        .where(ExtractionRun.document_id == document.id, ExtractionRun.organization_id == document.organization_id,
               ExtractionRun.status == RunStatus.completed)
        .order_by(ExtractionRun.created_at.desc(), ExtractionRun.id)
        .limit(1)
    )
    extraction: dict[str, Any] | None = None
    rows: list[list[object]] = []
    if run is not None:
        corrections: dict[uuid.UUID, list[dict[str, Any]]] = {}
        for item in db.scalars(
            select(ExtractionFieldCorrection)
            .where(ExtractionFieldCorrection.document_id == document.id)
            .order_by(ExtractionFieldCorrection.created_at, ExtractionFieldCorrection.id)
        ):
            corrections.setdefault(item.field_id, []).append({
                "previous_value": item.previous_value, "new_value": item.new_value, "reason": item.reason,
                "corrected_by": item.corrected_by, "created_at": item.created_at,
            })
        fields = db.scalars(
            select(ExtractionField)
            .where(ExtractionField.extraction_run_id == run.id)
            .order_by(ExtractionField.name, ExtractionField.id)
        ).all()
        extraction = {
            "run_id": run.id, "created_at": run.created_at, "provider": run.provider, "model": run.model,
            "requires_review": run.requires_review, "reviewed_by": run.reviewed_by, "reviewed_at": run.reviewed_at,
            "validation_issues": run.validation_issues,
            "fields": [
                {
                    "name": f.name, "value": f.value, "original_value": f.original_value, "confidence": f.confidence,
                    "manually_verified": f.manually_verified, "page": f.page_number,
                    "evidence_status": f.evidence_status, "evidence_snippet": f.source_text,
                    "correction_reason": f.correction_reason, "corrected_by": f.corrected_by,
                    "corrected_at": f.corrected_at, "corrections": corrections.get(f.id, []),
                }
                for f in fields
            ],
        }
        rows = [
            [str(document.id), document.filename, str(document.project_id), f.name, f.value, f.original_value,
             f.confidence, f.manually_verified, f.page_number, f.evidence_status, f.source_text,
             f.correction_reason, f.corrected_at]
            for f in fields
        ]
    content = _json({
        "document_id": document.id, "filename": document.filename, "project_id": document.project_id,
        "mime_type": document.mime_type, "page_count": document.page_count, "category": document.category,
        "tags": document.tags, "created_at": document.created_at,
        "files": [{"version": f.version, "path": f.path} for f in files],
        "extraction": extraction,
    }, indent=2)
    return _DocumentExport(document.id, files, f"extracciones/{document.id}.json", content, rows)


def _documents(organization_id: uuid.UUID) -> Iterator[_DocumentExport]:
    """Every live document, a batch per session so no transaction stays open while files are copied."""
    last_id: uuid.UUID | None = None
    while True:
        query = select(Document).where(Document.organization_id == organization_id, Document.deleted_at.is_(None))
        if last_id is not None:
            query = query.where(Document.id > last_id)
        with SystemSessionLocal() as db:
            batch = [_document_export(db, d) for d in db.scalars(query.order_by(Document.id).limit(_BATCH)).all()]
        if not batch:
            return
        yield from batch
        last_id = batch[-1].id


class _Archive:
    """A zip being written, remembering the size and SHA-256 of each file for the index."""

    def __init__(self, handle: IO[bytes]) -> None:
        self._zip = zipfile.ZipFile(handle, "w")
        now = utcnow()
        self._stamp = (now.year, now.month, now.day, now.hour, now.minute, now.second)
        self.files: dict[str, dict[str, Any]] = {}

    def add(self, path: str, chunks: Iterable[bytes]) -> str:
        if path in self.files:
            raise ValueError("duplicate path in export")
        info = zipfile.ZipInfo(path, date_time=self._stamp)
        info.compress_type = zipfile.ZIP_DEFLATED
        digest, size = hashlib.sha256(), 0
        with self._zip.open(info, "w", force_zip64=True) as out:
            for chunk in chunks:
                out.write(chunk)
                digest.update(chunk)
                size += len(chunk)
        self.files[path] = {"bytes": size, "sha256": digest.hexdigest()}
        return digest.hexdigest()

    def close(self) -> None:
        self._zip.close()


def _table_json(db: Session, organization_id: uuid.UUID, name: str, columns: tuple[str, ...]) -> Iterator[bytes]:
    """The listed columns of the organization's rows as a JSON array, read and written in pieces."""
    table = Base.metadata.tables[name]
    scope = _scope(table, organization_id)
    assert scope is not None
    query = select(*(table.c[column] for column in columns)).where(scope).order_by(table.c.created_at, table.c.id)
    separator = b"[\n"
    for row in db.execute(query.execution_options(yield_per=500)).mappings():
        yield separator + _json(dict(row))
        separator = b",\n"
    yield b"[]\n" if separator == b"[\n" else b"\n]\n"


def _members(db: Session, organization_id: uuid.UUID) -> list[dict[str, Any]]:
    access: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for user_id, project_id, level in db.execute(
        select(ProjectMember.user_id, ProjectMember.project_id, ProjectMember.access)
        .join(Project, Project.id == ProjectMember.project_id)
        .where(Project.organization_id == organization_id)
        .order_by(ProjectMember.project_id)
    ):
        access.setdefault(user_id, []).append({"project_id": project_id, "access": level})
    return [
        {"user_id": user_id, "email": email, "role": role, "member_since": since, "projects": access.get(user_id, [])}
        for user_id, email, role, since in db.execute(
            select(User.id, User.email, OrganizationMember.role, OrganizationMember.created_at)
            .join(OrganizationMember, OrganizationMember.user_id == User.id)
            .where(OrganizationMember.organization_id == organization_id)
            .order_by(User.email)
        )
    ]


def _webhooks(db: Session, organization_id: uuid.UUID) -> list[dict[str, Any]]:
    return [
        {"id": w.id, "host": urlsplit(w.url).hostname, "description": w.description, "events": w.events,
         "project_ids": w.project_ids, "active": w.active, "created_at": w.created_at}
        for w in db.scalars(
            select(Webhook).where(Webhook.organization_id == organization_id).order_by(Webhook.created_at, Webhook.id)
        )
    ]


def _write_export(organization_id: uuid.UUID, handle: IO[bytes], spool: IO[bytes]) -> dict[str, Any]:
    archive = _Archive(handle)
    with SystemSessionLocal() as db:
        name = _organization(db, organization_id)
        org = db.execute(
            select(Organization.id, Organization.name, Organization.plan, Organization.rut, Organization.created_at)
            .where(Organization.id == organization_id)
        ).mappings().one()
        archive.add("organizacion.json", [_json(dict(org), indent=2)])
        archive.add("miembros.json", [_json(_members(db, organization_id), indent=2)])
        archive.add("reglas/webhooks.json", [_json(_webhooks(db, organization_id), indent=2)])
        for path, table, columns in _TABLE_FILES:
            archive.add(path, _table_json(db, organization_id, table, columns))

    def spool_rows(rows: Iterable[Iterable[object]]) -> None:
        text = io.StringIO()
        csv.writer(text).writerows([spreadsheet_cell(value) for value in row] for row in rows)
        spool.write(text.getvalue().encode("utf-8"))

    spool_rows([_CSV_COLUMNS])
    problems: list[dict[str, Any]] = []
    documents = 0
    for document in _documents(organization_id):
        documents += 1
        archive.add(document.path, [document.content])
        spool_rows(document.rows)
        for file in document.files:
            reason = None
            try:
                content = storage.get(owned_key(organization_id, file.key))
            except (FileNotFoundError, StorageAccessError):
                reason = "MISSING"
            except Exception as exc:
                raise CloseError("STORAGE_UNAVAILABLE") from exc
            else:
                if archive.add(file.path, [content]) != file.checksum:
                    reason = "CHECKSUM_MISMATCH"
            if reason is not None:
                problems.append({"document_id": document.id, "version": file.version, "reason": reason})
    spool.seek(0)
    archive.add("extracciones.csv", iter(lambda: spool.read(_CHUNK), b""))
    index = {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "organization": {"id": organization_id, "name": name},
        "exported_at": utcnow(),
        "documents": documents,
        "files": archive.files,
        "problems": problems,
        "not_included": NOT_EXPORTED,
        "notices": _NOTICES,
    }
    archive.add(INDEX_NAME, [_json(index, indent=2)])
    archive.close()
    return {"documents": documents, "problems": problems}


def export_organization(organization_id: uuid.UUID, target: Path) -> dict[str, Any]:
    """Write everything the organization is owed to ``target`` (a new zip) and read it back to check it.

    It is written under a temporary name in the same folder, readable by its owner only, and renamed at
    the end: a file with the final name is always complete. An original that is missing from storage or
    does not match its recorded hash does not stop the export; it is listed in the index's ``problems``."""
    if target.exists():
        raise CloseError("EXPORT_FILE_EXISTS")
    if not target.parent.is_dir():
        raise CloseError("EXPORT_PATH_INVALID")
    descriptor, name = tempfile.mkstemp(dir=target.parent, prefix=".cierre-", suffix=".tmp")
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as handle, tempfile.TemporaryFile(dir=target.parent) as spool:
            result = _write_export(organization_id, handle, spool)
            handle.flush()
            os.fsync(handle.fileno())
        index = read_export(temporary, organization_id)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    with SystemSessionLocal.begin() as db:
        db.add(AuditLog(
            organization_id=organization_id, actor_id=None, action="organization.export",
            target_type="organization", target_id=str(organization_id), metadata_={"files": len(index["files"])},
        ))
    return {
        "mode": "export",
        "organization_id": str(organization_id),
        "file": str(target),
        "documents": result["documents"],
        "files": len(index["files"]),
        "bytes": sum(entry["bytes"] for entry in index["files"].values()),
        "problems": len(result["problems"]),
    }


def read_export(path: Path, organization_id: uuid.UUID) -> dict[str, Any]:
    """The index of an export of this organization, after checking every file in it against its hash."""
    try:
        with zipfile.ZipFile(path) as archive:
            index: dict[str, Any] = json.loads(archive.read(INDEX_NAME))
            if index["format"] != EXPORT_FORMAT or index["version"] != EXPORT_VERSION:
                raise CloseError("EXPORT_INVALID")
            if index["organization"]["id"] != str(organization_id):
                raise CloseError("EXPORT_OTHER_ORGANIZATION")
            files: dict[str, dict[str, Any]] = index["files"]
            if sorted(archive.namelist()) != sorted([*files, INDEX_NAME]):
                raise CloseError("EXPORT_INVALID")
            for name, entry in files.items():
                digest = hashlib.sha256()
                with archive.open(name) as content:
                    while chunk := content.read(_CHUNK):
                        digest.update(chunk)
                if digest.hexdigest() != entry["sha256"]:
                    raise CloseError("EXPORT_INVALID")
    except (OSError, EOFError, zipfile.BadZipFile, zlib.error, KeyError, TypeError, ValueError) as exc:
        raise CloseError("EXPORT_INVALID") from exc
    return index


def _check_covered(organization_id: uuid.UUID, index: dict[str, Any]) -> None:
    """Refuse an export older than the data: every live document must be in it as it is now, with its
    versions, its latest extraction and the corrections, and so must the projects, the rules and the
    approvals (all compared by hash). Members and webhooks are left out: closing the entry changes them."""
    exported = {path: entry["sha256"] for path, entry in index["files"].items()}
    with SystemSessionLocal() as db:
        for path, table, columns in _CHECKED_TABLE_FILES:
            digest = hashlib.sha256()
            for chunk in _table_json(db, organization_id, table, columns):
                digest.update(chunk)
            if exported.get(path) != digest.hexdigest():
                raise CloseError("EXPORT_OUTDATED", file=path)
    for document in _documents(organization_id):
        now = {document.path: hashlib.sha256(document.content).hexdigest()}
        now.update({file.path: file.checksum for file in document.files})
        if any(exported.get(path) != checksum for path, checksum in now.items()):
            raise CloseError("EXPORT_OUTDATED", document_id=str(document.id))


# ------------------------------------------------------------------------------ deletion
def _close_entry(organization_id: uuid.UUID) -> None:
    """Leave the organization read-only, so nothing new is stored while it is being deleted: members become
    viewers, API keys and pending invitations are revoked and webhooks are switched off. The roles they had
    are kept in an ``organization.closing`` audit row, in case the closing is called off."""
    now = utcnow()
    with SystemSessionLocal.begin() as db:
        _organization(db, organization_id, lock=True)
        found = blockers(db, organization_id)
        if found:
            raise CloseError(found[0], blockers=found)
        if not _closing_started(db, organization_id):
            roles = db.execute(
                select(OrganizationMember.user_id, OrganizationMember.role)
                .where(OrganizationMember.organization_id == organization_id)
            ).all()
            db.add(AuditLog(
                organization_id=organization_id, actor_id=None, action=CLOSING_ACTION, target_type="organization",
                target_id=str(organization_id),
                metadata_={"previous_roles": {str(user_id): role.value for user_id, role in roles}},
            ))
        db.execute(
            update(OrganizationMember).where(OrganizationMember.organization_id == organization_id)
            .values(role=Role.viewer)
        )
        db.execute(
            update(ApiKey).where(ApiKey.organization_id == organization_id, ApiKey.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        db.execute(
            update(Invitation)
            .where(Invitation.organization_id == organization_id, Invitation.status == InvitationStatus.pending)
            .values(status=InvitationStatus.revoked)
        )
        db.execute(update(Webhook).where(Webhook.organization_id == organization_id).values(active=False))


def _closing_started(db: Session, organization_id: uuid.UUID) -> bool:
    """Whether the entry is closed right now. The audit row alone does not say it: if a closing was called
    off and somebody has their role back, the next one starts from the beginning."""
    recorded = db.scalar(
        select(AuditLog.id)
        .where(AuditLog.organization_id == organization_id, AuditLog.action == CLOSING_ACTION).limit(1)
    )
    reopened = db.scalar(
        select(OrganizationMember.id)
        .where(OrganizationMember.organization_id == organization_id, OrganizationMember.role != Role.viewer)
        .limit(1)
    )
    return recorded is not None and reopened is None


def _delete_vectors(organization_id: uuid.UUID) -> None:
    if not vector_index.enabled():
        return
    try:
        vector_index.get_store().delete_tenant(str(organization_id))
    except Exception as exc:
        raise CloseError("VECTOR_STORE_UNAVAILABLE") from exc


def _user_references() -> list[Column[Any]]:
    """Every column that names a person, except the reset links that go with the account."""
    return [
        fk.parent
        for table in Base.metadata.sorted_tables
        for fk in table.foreign_keys
        if fk.target_fullname == "users.id" and table.name != PasswordResetToken.__tablename__
    ]


def _close_accounts(db: Session, organization_id: uuid.UUID, user_ids: list[uuid.UUID]) -> dict[str, int]:
    """Accounts of the people who were members, once the organization's rows are gone.

    Someone in another organization is not touched. Of the rest, an account nothing refers to is deleted.
    One that something still names (another organization's history, or the account's own sign-in events,
    which belong to no organization) keeps its row, because those records point at it and must stay
    truthful, but the row stops being a person: random address and password, no second factor, inactive."""
    counts = {"accounts_kept": 0, "accounts_deleted": 0, "accounts_anonymized": 0}
    # Joining another organization needs a lock on the person's row: it waits for this decision.
    db.execute(select(User.id).where(User.id.in_(user_ids)).order_by(User.id).with_for_update()).all()
    references = _user_references()
    unusable = hash_password(secrets.token_urlsafe(32))
    for user_id in user_ids:
        if _belongs_elsewhere(db, user_id, organization_id):
            counts["accounts_kept"] += 1
            continue
        db.execute(delete(PasswordResetToken).where(PasswordResetToken.user_id == user_id))
        if any(db.scalar(select(c).where(c == user_id).limit(1)) is not None for c in references):
            db.execute(
                update(User).where(User.id == user_id).values(
                    email=f"cuenta-cerrada-{uuid.uuid4()}@anonimo.invalid",
                    password_hash=unusable,
                    is_active=False,
                    session_version=User.session_version + 1,
                    mfa_enabled=False,
                    mfa_secret_encrypted=None,
                )
            )
            counts["accounts_anonymized"] += 1
        else:
            db.execute(delete(User).where(User.id == user_id))
            counts["accounts_deleted"] += 1
    return counts


def _delete_rows(organization_id: uuid.UUID, deleted_keys: set[str], export: str) -> dict[str, Any]:
    """Every row, the accounts and the record of the closing, in one transaction: all of it or nothing."""
    with SystemSessionLocal.begin() as db:
        # Documents first and the organization second, the order a periodic task takes them in (it locks a
        # document and then writes a row that names its organization): the two wait, never deadlock.
        db.execute(
            select(Document.id).where(Document.organization_id == organization_id)
            .order_by(Document.id).with_for_update()
        ).all()
        _organization(db, organization_id, lock=True)  # nothing can be added to it from here on
        if blockers(db, organization_id) or not _referenced_keys(db, organization_id) <= deleted_keys:
            raise CloseError("CHANGED_DURING_CLOSE")
        # Again, under the locks: an indexing task may have written vectors since the first pass. One that
        # is still running finds no document when it finishes and removes its own (vector_index._mark).
        _delete_vectors(organization_id)
        members = _member_ids(db, organization_id)
        rows: dict[str, int] = {}
        for table, scope in reversed(organization_tables(organization_id)):
            rows[table.name] = cast(CursorResult[Any], db.execute(delete(table).where(scope))).rowcount
        accounts = _close_accounts(db, organization_id, members)
        db.add(AuditLog(
            organization_id=None, actor_id=None, action=CLOSED_ACTION, target_type="organization",
            target_id=str(organization_id),
            metadata_={"rows": rows, "objects": len(deleted_keys), "export": export, **accounts},
        ))
    return {"rows": rows, **accounts}


def close_organization(
    organization_id: uuid.UUID, *, confirm_name: str, export_file: Path | None = None, skip_export: bool = False
) -> dict[str, Any]:
    """Delete the organization: vectors, stored objects and every row. Run it again if it stops."""
    if export_file is None and not skip_export:
        raise CloseError("EXPORT_REQUIRED")
    with SystemSessionLocal() as db:
        if _organization(db, organization_id) != confirm_name:
            raise CloseError("NAME_MISMATCH")
        found = blockers(db, organization_id)
        if found:
            raise CloseError(found[0], blockers=found)
        resuming = _closing_started(db, organization_id)
        live_keys = set(db.scalars(
            select(Document.storage_key)
            .where(Document.organization_id == organization_id, Document.deleted_at.is_(None))
        ))
    index: dict[str, Any] | None = None
    if export_file is not None:
        index = read_export(export_file, organization_id)
        if index["problems"]:
            raise CloseError("EXPORT_INCOMPLETE", problems=len(index["problems"]))
        _check_covered(organization_id, index)
    # Deleting an object that is not there succeeds, so the wrong bucket would look like a clean deletion.
    # A run that resumes may have removed them all already.
    if live_keys and not resuming and not live_keys & _stored_keys(organization_id):
        raise CloseError("STORAGE_MISMATCH")

    _close_entry(organization_id)
    if index is not None:
        _check_covered(organization_id, index)  # what changed between the first check and closing the entry
    _delete_vectors(organization_id)
    with SystemSessionLocal() as db:
        keys = _referenced_keys(db, organization_id)
    keys |= _stored_keys(organization_id)
    failures = delete_objects(organization_id, keys)
    if failures:
        raise CloseError("STORAGE_DELETE_FAILED", objects=len(keys), failures=failures)
    result = _delete_rows(organization_id, keys, "verified" if index is not None else "skipped")
    logger.info("organization closed", extra={"organization_id": str(organization_id)})
    return {"mode": "delete", "organization_id": str(organization_id), "objects": len(keys), **result}
