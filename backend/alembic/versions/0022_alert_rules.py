"""Automatic alerts (DocuMind 2.0, M12): alert_rules and alert_notifications.

Revision ID: 0022_alert_rules
Revises: 0021_classification_rules

Additive only: two new tables, their indexes and their tenant policies. No existing table or row
changes. Each table carries its own organization_id (no child table), so each gets the plain tenant
policy of app.rls. Downgrade drops both tables (notifications first: they reference the rules).
"""

import sqlalchemy as sa

from alembic import op
from app import rls

revision = "0022_alert_rules"
down_revision = "0021_classification_rules"
branch_labels = None
depends_on = None

RULES = "alert_rules"
NOTIFICATIONS = "alert_notifications"
RULE_INDEXES = {
    "ix_alert_rules_organization_id": ["organization_id"],
    "ix_alert_rules_project_id": ["project_id"],
    "ix_alert_rules_org_active": ["organization_id", "active"],
}
NOTIFICATION_INDEXES = {
    "ix_alert_notifications_organization_id": ["organization_id"],
    "ix_alert_notifications_rule_id": ["rule_id"],
    "ix_alert_notifications_user_id": ["user_id"],
    "ix_alert_notifications_document_id": ["document_id"],
    "ix_alert_notifications_org_user_created": ["organization_id", "user_id", "created_at"],
}


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    bind = op.get_bind()
    if RULES not in _tables():
        op.create_table(
            RULES,
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id"), nullable=False),
            sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("kind", sa.String(32), nullable=False),
            sa.Column("params", sa.JSON(), nullable=False),
            sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        for name, columns in RULE_INDEXES.items():
            op.create_index(name, RULES, columns)
    if NOTIFICATIONS not in _tables():
        op.create_table(
            NOTIFICATIONS,
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id"), nullable=False),
            sa.Column("rule_id", sa.Uuid(), sa.ForeignKey("alert_rules.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("document_id", sa.Uuid(), sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=True),
            sa.Column("title", sa.String(200), nullable=False),
            sa.Column("body", sa.String(500), nullable=False),
            sa.Column("payload", sa.JSON(), nullable=False),
            sa.Column("dedupe_key", sa.String(64), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint("rule_id", "user_id", "dedupe_key", name="uq_alert_notification_dedupe"),
        )
        for name, columns in NOTIFICATION_INDEXES.items():
            op.create_index(name, NOTIFICATIONS, columns)
    if bind.dialect.name == "postgresql":
        for statement in rls.policy_statements(rls.TENANT_TABLES_0022, {}):
            op.execute(statement)


def downgrade() -> None:
    tables = _tables()
    if NOTIFICATIONS in tables:
        op.drop_table(NOTIFICATIONS)
    if RULES in tables:
        op.drop_table(RULES)
