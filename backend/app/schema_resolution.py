"""Which extraction schema version a processing job uses (always scoped to its organization)."""

import uuid

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import (
    Document,
    ExtractionSchema,
    ExtractionSchemaVersion,
    ProcessingJob,
)


def active_schema_version(
    db: Session, organization_id: uuid.UUID, project_id: uuid.UUID
) -> ExtractionSchemaVersion | None:
    """Latest version of the newest active schema for the project, else the org-wide one.

    Every lookup is scoped to the job's organization, so a tenant can never receive
    another tenant's schema.
    """
    schema = db.scalar(
        select(ExtractionSchema)
        .where(
            ExtractionSchema.organization_id == organization_id,
            ExtractionSchema.active.is_(True),
            or_(ExtractionSchema.project_id == project_id, ExtractionSchema.project_id.is_(None)),
        )
        # Project-specific schemas win over organization-wide ones.
        .order_by(ExtractionSchema.project_id.is_(None), ExtractionSchema.created_at.desc())
    )
    if schema is None:
        return None
    return db.scalar(
        select(ExtractionSchemaVersion)
        .where(ExtractionSchemaVersion.schema_id == schema.id)
        .order_by(ExtractionSchemaVersion.version.desc())
    )


def resolve_schema_version(db: Session, job: ProcessingJob, document: Document) -> ExtractionSchemaVersion | None:
    """The version pinned at upload/reprocess time wins; otherwise fall back to
    whatever schema is active for the project/organization right now."""
    if job.requested_schema_version_id is not None:
        version = db.scalar(
            select(ExtractionSchemaVersion)
            .join(ExtractionSchema)
            .where(
                ExtractionSchemaVersion.id == job.requested_schema_version_id,
                ExtractionSchema.organization_id == job.organization_id,
            )
        )
        if version is not None:
            return version
    return active_schema_version(db, job.organization_id, document.project_id)
