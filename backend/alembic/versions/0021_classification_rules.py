"""Configurable classification per organization (classification_rules) and its review state on documents.

Revision ID: 0021_classification_rules
Revises: 0020_document_text_simhash

Additive only: a new table with its tenant policy, and two columns on documents. ``category_source`` is
nullable (null = classified before this existed); ``category_needs_review`` is NOT NULL with a server
default of false, a catalog-only change on PostgreSQL 11+ (no table rewrite). No existing value changes.
"""

import sqlalchemy as sa

from alembic import op
from app import rls

revision = "0021_classification_rules"
down_revision = "0020_document_text_simhash"
branch_labels = None
depends_on = None

TABLE = "classification_rules"


def _document_columns() -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns("documents")}


def upgrade() -> None:
    bind = op.get_bind()
    if TABLE not in set(sa.inspect(bind).get_table_names()):
        op.create_table(
            TABLE,
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id"), nullable=False),
            sa.Column("category", sa.String(64), nullable=False),
            sa.Column("label", sa.String(120), nullable=False),
            sa.Column("keywords", sa.JSON(), nullable=False),
            sa.Column("min_hits", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("priority", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("organization_id", "category", name="uq_classification_rule_category"),
        )
        op.create_index("ix_classification_rules_organization_id", TABLE, ["organization_id"])
    columns = _document_columns()
    if "category_source" not in columns:
        op.add_column("documents", sa.Column("category_source", sa.String(16), nullable=True))
    if "category_needs_review" not in columns:
        op.add_column(
            "documents",
            sa.Column("category_needs_review", sa.Boolean(), nullable=False, server_default=sa.false()),
        )
    if bind.dialect.name == "postgresql":
        for statement in rls.policy_statements(rls.TENANT_TABLES_0021, {}):
            op.execute(statement)


def downgrade() -> None:
    columns = _document_columns()
    for name in ("category_needs_review", "category_source"):
        if name in columns:
            op.drop_column("documents", name)
    if TABLE in set(sa.inspect(op.get_bind()).get_table_names()):
        op.drop_table(TABLE)
