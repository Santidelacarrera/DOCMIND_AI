"""processing_jobs.document_version: the document version each processing job processes.

Revision ID: 0025_processing_job_document_version
Revises: 0024_automation_rules

Additive: one nullable integer column on ``processing_jobs`` (a tenant table that already has its policy;
the column changes nothing there) and a backfill. From #264 the API sets it when it queues a job: 1 on
upload, the new number on a new version, the current number on a reprocess. Approvals compare it with the
document's newest version (app.approvals.run_superseded), so whether a run read the current content never
depends on a clock: neither the worker's nor that of one API replica against another.

Backfill: for each existing job, the newest version of its document created no later than one second after
the job. The version uploaded in the same request as its job is written within microseconds of it, and a
new version is refused while a job is active, so the next version always comes after its job has finished.
A job with no such version keeps the column null (approvals then fall back to comparing timestamps).

Downgrade drops the column.
"""

from datetime import timedelta

import sqlalchemy as sa

from alembic import op

revision = "0025_processing_job_document_version"
down_revision = "0024_automation_rules"
branch_labels = None
depends_on = None

_SAME_UPLOAD = timedelta(seconds=1)
_BATCH = 1000


def _has_column() -> bool:
    return "document_version" in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("processing_jobs")}


def upgrade() -> None:
    if _has_column():
        return
    op.add_column("processing_jobs", sa.Column("document_version", sa.Integer(), nullable=True))
    bind = op.get_bind()
    jobs = sa.table(
        "processing_jobs",
        sa.column("id"),
        sa.column("document_id"),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("document_version", sa.Integer()),
    )
    versions = sa.table(
        "document_versions",
        sa.column("document_id"),
        sa.column("version", sa.Integer()),
        sa.column("created_at", sa.DateTime(timezone=True)),
    )
    last_id = None
    while True:
        query = sa.select(jobs.c.id, jobs.c.document_id, jobs.c.created_at).order_by(jobs.c.id)
        if last_id is not None:
            query = query.where(jobs.c.id > last_id)
        rows = bind.execute(query.limit(_BATCH)).all()
        if not rows:
            break
        for job_id, document_id, created_at in rows:
            if created_at is None:
                continue
            number = bind.execute(
                sa.select(sa.func.max(versions.c.version)).where(
                    versions.c.document_id == document_id,
                    versions.c.created_at <= created_at + _SAME_UPLOAD,
                )
            ).scalar()
            if number is not None:
                bind.execute(sa.update(jobs).where(jobs.c.id == job_id).values(document_version=int(number)))
        last_id = rows[-1][0]


def downgrade() -> None:
    if _has_column():
        with op.batch_alter_table("processing_jobs") as batch:
            batch.drop_column("document_version")
