"""Possible duplicates of a document (DocuMind 2.0, módulo 4). Read-only: nothing is deleted or merged."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app import api_support, duplicates
from app.core import settings
from app.db import get_db
from app.models import Document, DocumentFieldIndex, Project, User
from app.project_access import accessible_project_ids, require_document
from app.rate_limit import enforce
from app.security import ApiPrincipal, current_user, membership

router = APIRouter()

# Newest live documents compared per request; the response says when the organization has more.
MAX_CANDIDATES = 20_000
MAX_RESULTS = 50
_RANK = {"identical": 0, "near_identical": 1, "same_key_fields": 2, "similar": 3}


def _key_rows(db: Session, org_id: uuid.UUID, document_ids: list[uuid.UUID] | None, ruts: set[str] | None = None,
              folios: set[str] | None = None) -> list[Any]:
    index = DocumentFieldIndex
    query = select(index.document_id, index.field_name, index.value_text, index.rut).where(
        index.organization_id == org_id
    )
    if document_ids is not None:
        query = query.where(index.document_id.in_(document_ids))
    if ruts is not None or folios is not None:
        query = query.where(or_(index.rut.in_(ruts or set()), index.value_text.in_(folios or set())))
    return list(db.execute(query).all())


# Documents per IN (...) list when reading key fields (SQLite and PostgreSQL both take this comfortably).
_ID_CHUNK = 500


def _key_value_rows(db: Session, org_id: uuid.UUID, document_ids: list[uuid.UUID]) -> list[Any]:
    """Folio- and total-like index rows of these documents (the names are re-checked in Python)."""
    index = DocumentFieldIndex
    name_filter = or_(
        *(index.field_name.contains(h, autoescape=True) for h in duplicates.FOLIO_CONTAINS),
        *(index.field_name.contains(h, autoescape=True) for h in duplicates.TOTAL_CONTAINS),
        index.field_name.in_(duplicates.FOLIO_EXACT),
    )
    rows: list[Any] = []
    for i in range(0, len(document_ids), _ID_CHUNK):
        chunk = document_ids[i : i + _ID_CHUNK]
        rows.extend(
            db.execute(
                select(index.document_id, index.field_name, index.value_text, index.value_number).where(
                    index.organization_id == org_id, index.document_id.in_(chunk), name_filter
                )
            ).all()
        )
    return rows


@router.get("/api/v1/documents/{document_id}/duplicates")
def document_duplicates(
    document_id: uuid.UUID,
    organization_id: str,
    request: Request,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Documents of the caller's visible projects that may be the same document: identical bytes,
    near-identical or similar text (SimHash distance), or the same folio and RUT in their extractions."""
    enforce(request, "duplicates", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    doc = require_document(db, org_id, user, document_id)
    visible = accessible_project_ids(db, org_id, user)
    rows = db.execute(
        select(Document.id, Document.filename, Document.project_id, Document.checksum,
               Document.text_simhash, Document.created_at)
        .where(
            Document.organization_id == org_id,
            Document.project_id.in_(visible),
            Document.deleted_at.is_(None),
            Document.id != doc.id,
        )
        .order_by(Document.created_at.desc())
        .limit(MAX_CANDIDATES + 1)
    ).all()
    truncated = len(rows) > MAX_CANDIDATES
    rows = rows[:MAX_CANDIDATES]

    found: dict[uuid.UUID, dict[str, Any]] = {}

    def hit(row: Any, reason: str, **extra: Any) -> None:
        entry = found.setdefault(row.id, {
            "document_id": str(row.id), "filename": row.filename, "project_id": str(row.project_id),
            "created_at": row.created_at, "reasons": [], "distance_bits": None, "similarity": None,
            "shared_keys": [], "different_key_fields": [],
        })
        if reason not in entry["reasons"]:
            entry["reasons"].append(reason)
        for key, value in extra.items():
            if key == "shared_keys":
                entry["shared_keys"] = sorted(set(map(tuple, entry["shared_keys"])) | value)
            else:
                entry[key] = value

    by_id = {row.id: row for row in rows}
    text_hits: list[tuple[Any, str, int]] = []
    for row in rows:
        if row.checksum == doc.checksum:
            hit(row, "identical")
        if doc.text_simhash is not None and row.text_simhash is not None:
            bits = duplicates.distance(doc.text_simhash, row.text_simhash)
            kind = duplicates.classify(bits)
            if kind:
                text_hits.append((row, kind, bits))
    if text_hits:
        # Same template, different invoice: with different folios a text match is at most "similar".
        keys = duplicates.key_values(_key_value_rows(db, org_id, [doc.id, *(r.id for r, _, _ in text_hits)]))
        own_keys = keys.get(doc.id, {})
        for row, kind, bits in text_hits:
            different = duplicates.different_key_fields(own_keys, keys.get(row.id, {}))
            hit(row, duplicates.guard_text_kind(kind, different), distance_bits=bits,
                similarity=round(1 - bits / 64, 3), different_key_fields=different)

    own_pairs = duplicates.key_pairs(_key_rows(db, org_id, [doc.id])).get(doc.id, set())
    if own_pairs:
        candidates = _key_rows(
            db, org_id, None, ruts={r for _, r in own_pairs}, folios={f for f, _ in own_pairs}
        )
        # Only documents that matched both a folio and a RUT can share a pair; re-read their own rows.
        matched_ids = [d for d in {r[0] for r in candidates} if d in by_id]
        for other_id, pairs in duplicates.key_pairs(_key_rows(db, org_id, matched_ids)).items():
            shared = pairs & own_pairs
            if shared:
                hit(by_id[other_id], "same_key_fields", shared_keys=shared)

    projects = dict(
        db.execute(
            select(Project.id, Project.name).where(
                Project.organization_id == org_id,
                Project.id.in_({uuid.UUID(e["project_id"]) for e in found.values()}),
            )
        ).all()
    ) if found else {}
    out = sorted(
        found.values(),
        key=lambda e: (min(_RANK[r] for r in e["reasons"]), e["distance_bits"] or 0, str(e["created_at"])),
    )[:MAX_RESULTS]
    for entry in out:
        entry["project_name"] = projects.get(uuid.UUID(entry["project_id"]))
        entry["shared_keys"] = [{"folio": f, "rut": r} for f, r in entry["shared_keys"]]
    return {
        "document_id": str(doc.id),
        "text_fingerprint": doc.text_simhash is not None,
        "candidates": out,
        "truncated": truncated,
        "note": "Solo candidatos: DocuMind no borra ni fusiona documentos por su cuenta.",
    }
