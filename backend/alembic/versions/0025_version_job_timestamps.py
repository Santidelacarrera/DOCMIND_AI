"""Align the timestamp of each document version with the processing job queued with it.

Revision ID: 0025_version_job_timestamps
Revises: 0024_automation_rules

Data only, no schema change. Since #264 a new version and the job that processes it are written with one
shared timestamp (API clock), and the approval checks (app.approvals.run_superseded) treat a version newer
than a run's job as content the run did not read. Rows written before that took ``utcnow()`` separately, so
a job could be a few microseconds older than the version uploaded in the same request, and the document's
newest run would look superseded (409 on the one-step approval and on opening a request).

For each version, a job of the same document created less than one second before it is the job of that
same upload (a new version is refused while a job is active, so the next version always comes after its
job has finished): its ``created_at`` takes the version's. Downgrade changes nothing (the old timestamps are
not kept, and the aligned ones are valid under the previous code too).
"""

from datetime import timedelta

import sqlalchemy as sa

from alembic import op

revision = "0025_version_job_timestamps"
down_revision = "0024_automation_rules"
branch_labels = None
depends_on = None

_SAME_UPLOAD = timedelta(seconds=1)
_BATCH = 1000


def upgrade() -> None:
    bind = op.get_bind()
    versions = sa.table(
        "document_versions",
        sa.column("id"),
        sa.column("document_id"),
        sa.column("created_at", sa.DateTime(timezone=True)),
    )
    jobs = sa.table(
        "processing_jobs",
        sa.column("id"),
        sa.column("document_id"),
        sa.column("created_at", sa.DateTime(timezone=True)),
    )
    last_id = None
    while True:
        query = sa.select(versions.c.id, versions.c.document_id, versions.c.created_at).order_by(versions.c.id)
        if last_id is not None:
            query = query.where(versions.c.id > last_id)
        rows = bind.execute(query.limit(_BATCH)).all()
        if not rows:
            break
        for version_id, document_id, created_at in rows:
            if created_at is None:
                continue
            bind.execute(
                sa.update(jobs)
                .where(
                    jobs.c.document_id == document_id,
                    jobs.c.created_at < created_at,
                    jobs.c.created_at >= created_at - _SAME_UPLOAD,
                )
                .values(created_at=created_at)
            )
        last_id = rows[-1][0]


def downgrade() -> None:
    pass
