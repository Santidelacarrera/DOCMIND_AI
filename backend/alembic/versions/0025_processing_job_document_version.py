"""processing_jobs.document_version: the document version each processing job processes.

Revision ID: 0025_processing_job_document_version
Revises: 0024_automation_rules

Additive: one nullable integer column on ``processing_jobs`` (a tenant table that already has its policy;
the column changes nothing there) and a backfill. From #264 the API sets it when it queues a job: 1 on
upload, the new number on a new version, the current number on a reprocess. Approvals compare it with the
document's newest version (app.approvals.run_superseded), so whether a run read the current content never
depends on a clock: neither the worker's nor that of one API replica against another.

Backfill, one UPDATE with correlated subqueries (no row is loaded into Python): for each existing job, the
newest version of its document created within the second after the job, as long as no other job of the same
document was created between the two (that job is the one that version's upload queued); otherwise the newest
version created no later than the job. The version uploaded in the same request as its job is written within
microseconds of it, before or after, and a new version is refused while a job is active, so the next version
always comes after its job has finished. A reprocess that finished just before the next upload therefore
keeps the version it read when the next upload's own job sits between them. A job with no such version keeps
the column null (approvals then fall back to comparing timestamps).

Downgrade drops the column.
"""

import sqlalchemy as sa

from alembic import op

revision = "0025_processing_job_document_version"
down_revision = "0024_automation_rules"
branch_labels = None
depends_on = None

_SAME_UPLOAD_SECONDS = 1


def _has_column() -> bool:
    return "document_version" in {
        c["name"] for c in sa.inspect(op.get_bind()).get_columns("processing_jobs")
    }


def _within_same_upload(
    later: sa.ColumnElement, earlier: sa.ColumnElement, dialect: str
) -> sa.ColumnElement:
    """``later`` is at most one second after ``earlier`` (both timestamps; callers also require later > earlier)."""
    if dialect == "sqlite":
        # SQLite keeps timestamps as text: compare the gap in seconds (julianday is precise to well under 1 ms).
        gap = (sa.func.julianday(later) - sa.func.julianday(earlier)) * 86400
        return gap <= _SAME_UPLOAD_SECONDS
    return later <= earlier + sa.literal_column(f"interval '{_SAME_UPLOAD_SECONDS} second'")


def backfill(bind: sa.Connection) -> None:
    """Fill processing_jobs.document_version where it is null (see the module docstring), in one statement."""
    jobs = sa.table(
        "processing_jobs",
        sa.column("id"),
        sa.column("organization_id"),
        sa.column("document_id"),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("document_version", sa.Integer()),
    )
    other = jobs.alias("other_job")
    later = sa.table(
        "document_versions",
        sa.column("document_id"),
        sa.column("version", sa.Integer()),
        sa.column("created_at", sa.DateTime(timezone=True)),
    ).alias("later_version")
    earlier = sa.table(
        "document_versions",
        sa.column("document_id"),
        sa.column("version", sa.Integer()),
        sa.column("created_at", sa.DateTime(timezone=True)),
    ).alias("earlier_version")
    another_job_between = (
        sa.select(other.c.id)
        .where(
            other.c.organization_id == jobs.c.organization_id,
            other.c.document_id == jobs.c.document_id,
            other.c.id != jobs.c.id,
            other.c.created_at > jobs.c.created_at,
            other.c.created_at <= later.c.created_at,
        )
        .correlate(jobs, later)
        .exists()
    )
    uploaded_right_after = (
        sa.select(sa.func.max(later.c.version))
        .where(
            later.c.document_id == jobs.c.document_id,
            later.c.created_at > jobs.c.created_at,
            _within_same_upload(later.c.created_at, jobs.c.created_at, bind.dialect.name),
            ~another_job_between,
        )
        .correlate(jobs)
        .scalar_subquery()
    )
    newest_before = (
        sa.select(sa.func.max(earlier.c.version))
        .where(
            earlier.c.document_id == jobs.c.document_id, earlier.c.created_at <= jobs.c.created_at
        )
        .correlate(jobs)
        .scalar_subquery()
    )
    bind.execute(
        sa.update(jobs)
        .where(jobs.c.document_version.is_(None), jobs.c.created_at.is_not(None))
        .values(document_version=sa.func.coalesce(uploaded_right_after, newest_before))
    )


def upgrade() -> None:
    if _has_column():
        return
    op.add_column("processing_jobs", sa.Column("document_version", sa.Integer(), nullable=True))
    backfill(op.get_bind())


def downgrade() -> None:
    if _has_column():
        with op.batch_alter_table("processing_jobs") as batch:
            batch.drop_column("document_version")
