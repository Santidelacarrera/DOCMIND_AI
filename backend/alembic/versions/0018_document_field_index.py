"""Searchable index of extracted field values (document_field_index), with backfill.

Revision ID: 0018_document_field_index
Revises: 0017_job_spent_usage

Additive only: a new table, its indexes and its tenant policy. Its rows are derived data, so their
foreign keys cascade: deleting a document, run or field never fails because of the index. The backfill
reads the latest completed extraction of every live document and writes one normalized row per field
(app.field_index); it never changes existing rows and running it again starts from an empty table.
"""

import uuid
from typing import Any

import sqlalchemy as sa

from alembic import op
from app import rls
from app.field_index import index_values
from app.models import RunStatus

revision = "0018_document_field_index"
down_revision = "0017_job_spent_usage"
branch_labels = None
depends_on = None

TABLE = "document_field_index"
INDEXES = {
    "ix_document_field_index_org_name_text": ["organization_id", "field_name", "value_text"],
    "ix_document_field_index_org_rut": ["organization_id", "rut"],
    "ix_document_field_index_org_number": ["organization_id", "value_number"],
    "ix_document_field_index_org_date": ["organization_id", "value_date"],
    "ix_document_field_index_organization_id": ["organization_id"],
    "ix_document_field_index_document_id": ["document_id"],
    "ix_document_field_index_extraction_run_id": ["extraction_run_id"],
}
BATCH = 500


def _backfill(bind: Any) -> None:
    runs = sa.table(
        "extraction_runs",
        sa.column("id", sa.Uuid()),
        sa.column("organization_id", sa.Uuid()),
        sa.column("document_id", sa.Uuid()),
        sa.column("status", sa.String()),
        sa.column("created_at", sa.DateTime(timezone=True)),
    )
    documents = sa.table("documents", sa.column("id", sa.Uuid()), sa.column("deleted_at", sa.DateTime(timezone=True)))
    fields = sa.table(
        "extraction_fields",
        sa.column("id", sa.Uuid()),
        sa.column("extraction_run_id", sa.Uuid()),
        sa.column("name", sa.String()),
        sa.column("value", sa.JSON()),
    )
    target = sa.table(
        TABLE,
        sa.column("id", sa.Uuid()),
        sa.column("organization_id", sa.Uuid()),
        sa.column("document_id", sa.Uuid()),
        sa.column("extraction_run_id", sa.Uuid()),
        sa.column("field_id", sa.Uuid()),
        sa.column("field_name", sa.String()),
        sa.column("value_text", sa.String()),
        sa.column("value_number", sa.Float()),
        sa.column("value_date", sa.Date()),
        sa.column("rut", sa.String()),
    )
    rows = bind.execute(
        sa.select(runs.c.id, runs.c.organization_id, runs.c.document_id)
        .select_from(runs.join(documents, documents.c.id == runs.c.document_id))
        # SQLAlchemy stores the enum member name; the cast compares it the same way on PostgreSQL and SQLite.
        .where(sa.cast(runs.c.status, sa.String) == RunStatus.completed.name, documents.c.deleted_at.is_(None))
        .order_by(runs.c.document_id, runs.c.created_at.desc())
    ).all()
    latest: dict[Any, tuple[Any, Any]] = {}
    for run_id, org_id, document_id in rows:
        latest.setdefault(document_id, (run_id, org_id))
    pending: list[dict[str, Any]] = []
    for document_id, (run_id, org_id) in latest.items():
        for field_id, name, value in bind.execute(
            sa.select(fields.c.id, fields.c.name, fields.c.value).where(fields.c.extraction_run_id == run_id)
        ):
            pending.append({
                "id": uuid.uuid4(), "organization_id": org_id, "document_id": document_id,
                "extraction_run_id": run_id, "field_id": field_id, **index_values(name, value),
            })
            if len(pending) >= BATCH:
                bind.execute(sa.insert(target), pending)
                pending = []
    if pending:
        bind.execute(sa.insert(target), pending)


def upgrade() -> None:
    bind = op.get_bind()
    if TABLE not in set(sa.inspect(bind).get_table_names()):
        op.create_table(
            TABLE,
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id"), nullable=False),
            sa.Column("document_id", sa.Uuid(), sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
            sa.Column("extraction_run_id", sa.Uuid(), sa.ForeignKey("extraction_runs.id", ondelete="CASCADE"), nullable=False),
            sa.Column("field_id", sa.Uuid(), sa.ForeignKey("extraction_fields.id", ondelete="CASCADE"), nullable=False, unique=True),
            sa.Column("field_name", sa.String(256), nullable=False),
            sa.Column("value_text", sa.String(256), nullable=True),
            sa.Column("value_number", sa.Float(), nullable=True),
            sa.Column("value_date", sa.Date(), nullable=True),
            sa.Column("rut", sa.String(12), nullable=True),
        )
        for name, columns in INDEXES.items():
            op.create_index(name, TABLE, columns)
        _backfill(bind)
    if bind.dialect.name == "postgresql":
        for statement in rls.policy_statements(rls.TENANT_TABLES_0018, {}):
            op.execute(statement)


def downgrade() -> None:
    if TABLE in set(sa.inspect(op.get_bind()).get_table_names()):
        op.drop_table(TABLE)
