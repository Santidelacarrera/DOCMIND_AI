"""Event automations (DocuMind 2.0, M18): automation_rules and automation_runs.

Revision ID: 0024_automation_rules
Revises: 0023_approval_workflows

Additive only: two new tables, their indexes and their tenant policies. No existing table or row
changes. Each table carries its own organization_id (no child table), so each gets the plain tenant
policy of app.rls.

* ``automation_rules``: an organization's rule "event -> conditions -> actions". ``conditions`` and
  ``actions`` are JSON lists from a closed vocabulary, validated by app.automations on every write
  (no regular expression, no user expression, no URL). ``project_id`` null means every project.
* ``automation_runs``: one row per rule and occurrence of an event (ok, skipped or failed) with a short
  detail. ``dedupe_key`` (rule + document + event + occurrence) is unique per rule, so the same event
  delivered twice never runs a rule twice. Rows go with their rule and with their document.

Downgrade drops the two tables, runs first.
"""

import sqlalchemy as sa

from alembic import op
from app import rls

revision = "0024_automation_rules"
down_revision = "0023_approval_workflows"
branch_labels = None
depends_on = None

RULES = "automation_rules"
RUNS = "automation_runs"
RULE_INDEXES = {
    "ix_automation_rules_organization_id": ["organization_id"],
    "ix_automation_rules_project_id": ["project_id"],
    "ix_automation_rules_org_event_active": ["organization_id", "event", "active"],
}
RUN_INDEXES = {
    "ix_automation_runs_organization_id": ["organization_id"],
    "ix_automation_runs_rule_id": ["rule_id"],
    "ix_automation_runs_document_id": ["document_id"],
    "ix_automation_runs_org_created": ["organization_id", "created_at"],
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
            sa.Column("event", sa.String(40), nullable=False),
            sa.Column("conditions", sa.JSON(), nullable=False),
            sa.Column("actions", sa.JSON(), nullable=False),
            sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        for name, columns in RULE_INDEXES.items():
            op.create_index(name, RULES, columns)
    if RUNS not in _tables():
        op.create_table(
            RUNS,
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id"), nullable=False),
            sa.Column(
                "rule_id", sa.Uuid(), sa.ForeignKey("automation_rules.id", ondelete="CASCADE"), nullable=False
            ),
            sa.Column(
                "document_id", sa.Uuid(), sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=True
            ),
            sa.Column("event", sa.String(40), nullable=False),
            sa.Column("status", sa.String(8), nullable=False),
            sa.Column("detail", sa.String(300), nullable=True),
            sa.Column("dedupe_key", sa.String(64), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("rule_id", "dedupe_key", name="uq_automation_run_dedupe"),
            sa.CheckConstraint("status IN ('ok', 'skipped', 'failed')", name="ck_automation_run_status"),
        )
        for name, columns in RUN_INDEXES.items():
            op.create_index(name, RUNS, columns)
    if bind.dialect.name == "postgresql":
        for statement in rls.policy_statements(rls.TENANT_TABLES_0024, {}):
            op.execute(statement)


def downgrade() -> None:
    tables = _tables()
    for table in (RUNS, RULES):
        if table in tables:
            op.drop_table(table)
