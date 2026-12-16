"""Add composite tenant-time performance indexes for documents, audit logs, query history and AI usage.

Revision ID: 0016_performance_indexes
Revises: 0015_enterprise_security_agent_costs
"""

import sqlalchemy as sa

from alembic import op

revision = "0016_performance_indexes"
down_revision = "0015_enterprise_security_agent_costs"
branch_labels = None
depends_on = None

_INDEX_SPECS: tuple[tuple[str, str, list[str]], ...] = (
    ("documents", "ix_documents_org_deleted_created", ["organization_id", "deleted_at", "created_at"]),
    ("audit_logs", "ix_audit_logs_org_created", ["organization_id", "created_at"]),
    ("query_history", "ix_query_history_org_created", ["organization_id", "created_at"]),
    ("ai_usage_events", "ix_ai_usage_events_org_created", ["organization_id", "created_at"]),
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    for table, index_name, columns in _INDEX_SPECS:
        if table not in tables:
            continue
        existing = {idx["name"] for idx in inspector.get_indexes(table)}
        if index_name not in existing:
            op.create_index(index_name, table, columns)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    for table, index_name, _columns in reversed(_INDEX_SPECS):
        if table not in tables:
            continue
        existing = {idx["name"] for idx in inspector.get_indexes(table)}
        if index_name in existing:
            op.drop_index(index_name, table_name=table)
