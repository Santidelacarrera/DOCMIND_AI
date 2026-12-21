"""Add MFA columns, password_reset_tokens, agent_pending_actions, and ai_usage_events.

Revision ID: 0015_enterprise_security_agent_costs
Revises: 0014_hybrid_memory_and_feedback
"""

import sqlalchemy as sa

from alembic import op
from app import rls

revision = "0015_enterprise_security_agent_costs"
down_revision = "0014_hybrid_memory_and_feedback"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "users" in tables:
        cols = {c["name"] for c in inspector.get_columns("users")}
        if "mfa_enabled" not in cols:
            op.add_column(
                "users",
                sa.Column("mfa_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
            )
        if "mfa_secret_encrypted" not in cols:
            op.add_column("users", sa.Column("mfa_secret_encrypted", sa.LargeBinary(), nullable=True))

    if "password_reset_tokens" not in tables:
        op.create_table(
            "password_reset_tokens",
            sa.Column("id", sa.UUID(), primary_key=True),
            sa.Column("user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("token_hash", sa.String(128), nullable=False, unique=True),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )

    if "agent_pending_actions" not in tables:
        op.create_table(
            "agent_pending_actions",
            sa.Column("id", sa.UUID(), primary_key=True),
            sa.Column("organization_id", sa.UUID(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("conversation_id", sa.UUID(), sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=True, index=True),
            sa.Column("tool_name", sa.String(80), nullable=False),
            sa.Column("arguments_json", sa.JSON(), nullable=False),
            sa.Column("summary", sa.String(500), nullable=False),
            sa.Column("status", sa.String(24), nullable=False, server_default="pending", index=True),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )

    if "ai_usage_events" not in tables:
        op.create_table(
            "ai_usage_events",
            sa.Column("id", sa.UUID(), primary_key=True),
            sa.Column("organization_id", sa.UUID(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
            sa.Column("conversation_id", sa.UUID(), sa.ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True, index=True),
            sa.Column("document_id", sa.UUID(), sa.ForeignKey("documents.id", ondelete="SET NULL"), nullable=True, index=True),
            sa.Column("provider", sa.String(40), nullable=False),
            sa.Column("model", sa.String(120), nullable=False),
            sa.Column("operation", sa.String(32), nullable=False, index=True),
            sa.Column("prompt_tokens", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("completion_tokens", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("audio_seconds", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("estimated_cost_microusd", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, index=True),
        )

    if bind.dialect.name == "postgresql":
        for statement in rls.policy_statements(rls.TENANT_TABLES_0015, {}):
            op.execute(statement)


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "ai_usage_events" in tables:
        op.drop_table("ai_usage_events")
    if "agent_pending_actions" in tables:
        op.drop_table("agent_pending_actions")
    if "password_reset_tokens" in tables:
        op.drop_table("password_reset_tokens")
    if "users" in tables:
        cols = {c["name"] for c in sa.inspect(bind).get_columns("users")}
        with op.batch_alter_table("users") as batch_op:
            if "mfa_secret_encrypted" in cols:
                batch_op.drop_column("mfa_secret_encrypted")
            if "mfa_enabled" in cols:
                batch_op.drop_column("mfa_enabled")
