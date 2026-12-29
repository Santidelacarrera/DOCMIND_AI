"""organizations.rut: the organization's own RUT.

Revision ID: 0026_organization_rut
Revises: 0025_processing_job_document_version

Additive: one nullable text column on ``organizations``. It holds the canonical RUT (``app.rut.normalize``:
"76123456-7", no dots, upper-case K) that an owner or admin sets through
``PATCH /api/v1/organizations/profile``; the purchase book of the Chilean tax module keeps only the documents
whose receiver is that RUT. No backfill: every organization starts without one, and the purchase book then
behaves as before. Idempotent (the column may already exist, as in a database built from the models).

Downgrade drops the column.
"""

import sqlalchemy as sa

from alembic import op

revision = "0026_organization_rut"
down_revision = "0025_processing_job_document_version"
branch_labels = None
depends_on = None


def _has_column() -> bool:
    return "rut" in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("organizations")}


def upgrade() -> None:
    if _has_column():
        return
    op.add_column("organizations", sa.Column("rut", sa.String(length=12), nullable=True))


def downgrade() -> None:
    if _has_column():
        with op.batch_alter_table("organizations") as batch:
            batch.drop_column("rut")
