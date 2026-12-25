"""Full correction history of extracted fields (extraction_field_corrections), with backfill.

Revision ID: 0019_extraction_field_corrections
Revises: 0018_document_field_index

Additive only: a new table, its index and its tenant policy. Before this table only the last correction
of a field was kept (on extraction_fields); the backfill turns each field a person already touched into
one history row (model value -> current value, with the stored reason, person and time), so nothing
already recorded is lost. Existing rows are not changed.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa

from alembic import op
from app import rls

revision = "0019_extraction_field_corrections"
down_revision = "0018_document_field_index"
branch_labels = None
depends_on = None

TABLE = "extraction_field_corrections"
INDEXES = {
    "ix_extraction_field_corrections_field_created": ["field_id", "created_at"],
    "ix_extraction_field_corrections_organization_id": ["organization_id"],
    "ix_extraction_field_corrections_document_id": ["document_id"],
}
BATCH = 500


def _backfill(bind: Any) -> None:
    runs = sa.table(
        "extraction_runs", sa.column("id", sa.Uuid()), sa.column("organization_id", sa.Uuid()),
        sa.column("document_id", sa.Uuid()),
    )
    fields = sa.table(
        "extraction_fields",
        sa.column("id", sa.Uuid()),
        sa.column("extraction_run_id", sa.Uuid()),
        sa.column("original_value", sa.JSON()),
        sa.column("value", sa.JSON()),
        sa.column("manually_verified", sa.Boolean()),
        sa.column("correction_reason", sa.String()),
        sa.column("corrected_by", sa.Uuid()),
        sa.column("corrected_at", sa.DateTime(timezone=True)),
    )
    target = sa.table(
        TABLE,
        sa.column("id", sa.Uuid()),
        sa.column("organization_id", sa.Uuid()),
        sa.column("document_id", sa.Uuid()),
        sa.column("field_id", sa.Uuid()),
        sa.column("previous_value", sa.JSON()),
        sa.column("new_value", sa.JSON()),
        sa.column("reason", sa.String()),
        sa.column("corrected_by", sa.Uuid()),
        sa.column("created_at", sa.DateTime(timezone=True)),
    )
    now = datetime.now(UTC)
    pending: list[dict[str, Any]] = []
    for row in bind.execute(
        sa.select(
            fields.c.id, runs.c.organization_id, runs.c.document_id, fields.c.original_value, fields.c.value,
            fields.c.correction_reason, fields.c.corrected_by, fields.c.corrected_at,
        )
        .select_from(fields.join(runs, runs.c.id == fields.c.extraction_run_id))
        .where(fields.c.manually_verified.is_(True))
    ):
        pending.append({
            "id": uuid.uuid4(), "organization_id": row.organization_id, "document_id": row.document_id,
            "field_id": row.id, "previous_value": row.original_value, "new_value": row.value,
            "reason": (row.correction_reason or "unspecified")[:200], "corrected_by": row.corrected_by,
            "created_at": row.corrected_at or now,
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
            sa.Column("field_id", sa.Uuid(), sa.ForeignKey("extraction_fields.id", ondelete="CASCADE"), nullable=False),
            sa.Column("previous_value", sa.JSON(), nullable=True),
            sa.Column("new_value", sa.JSON(), nullable=True),
            sa.Column("reason", sa.String(200), nullable=False),
            sa.Column("corrected_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        for name, columns in INDEXES.items():
            op.create_index(name, TABLE, columns)
        _backfill(bind)
    if bind.dialect.name == "postgresql":
        for statement in rls.policy_statements(rls.TENANT_TABLES_0019, {}):
            op.execute(statement)


def downgrade() -> None:
    if TABLE in set(sa.inspect(op.get_bind()).get_table_names()):
        op.drop_table(TABLE)
