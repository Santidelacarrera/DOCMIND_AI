"""Multi-step approval workflows (DocuMind 2.0, M13): approval_workflows, approval_requests, approval_decisions.

Revision ID: 0023_approval_workflows
Revises: 0022_alert_rules

Additive only: three new tables, their indexes and their tenant policies. No existing table or row
changes. Each table carries its own organization_id (no child table), so each gets the plain tenant
policy of app.rls.

* ``approval_workflows``: an organization's flow (1-6 steps, validated by app.approvals).
* ``approval_requests``: one document going through a flow. It keeps a copy of the steps and of
  separation_of_duties taken when it was opened, so editing the flow never changes a request already
  under way. At most one pending request per document (partial unique index).
* ``approval_decisions``: one approve or reject per person, step and request (unique).

Downgrade drops the three tables, children first.
"""

import sqlalchemy as sa

from alembic import op
from app import rls

revision = "0023_approval_workflows"
down_revision = "0022_alert_rules"
branch_labels = None
depends_on = None

WORKFLOWS = "approval_workflows"
REQUESTS = "approval_requests"
DECISIONS = "approval_decisions"
WORKFLOW_INDEXES = {
    "ix_approval_workflows_organization_id": ["organization_id"],
    "ix_approval_workflows_project_id": ["project_id"],
    "ix_approval_workflows_org_active": ["organization_id", "active"],
}
REQUEST_INDEXES = {
    "ix_approval_requests_organization_id": ["organization_id"],
    "ix_approval_requests_workflow_id": ["workflow_id"],
    "ix_approval_requests_document_id": ["document_id"],
    "ix_approval_requests_org_status_created": ["organization_id", "status", "created_at"],
}
DECISION_INDEXES = {
    "ix_approval_decisions_organization_id": ["organization_id"],
    "ix_approval_decisions_request_id": ["request_id"],
    "ix_approval_decisions_user_id": ["user_id"],
}
OPEN_INDEX = "uq_approval_requests_open_document"
OPEN_WHERE = "status = 'pending'"


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    bind = op.get_bind()
    if WORKFLOWS not in _tables():
        op.create_table(
            WORKFLOWS,
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id"), nullable=False),
            sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("applies_to", sa.String(64), nullable=False),
            sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("separation_of_duties", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("steps", sa.JSON(), nullable=False),
            sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        for name, columns in WORKFLOW_INDEXES.items():
            op.create_index(name, WORKFLOWS, columns)
    if REQUESTS not in _tables():
        op.create_table(
            REQUESTS,
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id"), nullable=False),
            sa.Column(
                "workflow_id", sa.Uuid(), sa.ForeignKey("approval_workflows.id", ondelete="SET NULL"), nullable=True
            ),
            sa.Column("document_id", sa.Uuid(), sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
            sa.Column(
                "extraction_run_id", sa.Uuid(), sa.ForeignKey("extraction_runs.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("status", sa.String(16), nullable=False),
            sa.Column("current_step", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("steps", sa.JSON(), nullable=False),
            sa.Column("separation_of_duties", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
            sa.CheckConstraint(
                "status IN ('pending', 'approved', 'rejected', 'cancelled')", name="ck_approval_request_status"
            ),
            sa.CheckConstraint("current_step >= 0", name="ck_approval_request_step"),
        )
        for name, columns in REQUEST_INDEXES.items():
            op.create_index(name, REQUESTS, columns)
        op.create_index(
            OPEN_INDEX, REQUESTS, ["document_id"], unique=True,
            postgresql_where=sa.text(OPEN_WHERE), sqlite_where=sa.text(OPEN_WHERE),
        )
    if DECISIONS not in _tables():
        op.create_table(
            DECISIONS,
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id"), nullable=False),
            sa.Column(
                "request_id", sa.Uuid(), sa.ForeignKey("approval_requests.id", ondelete="CASCADE"), nullable=False
            ),
            sa.Column("step", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("decision", sa.String(8), nullable=False),
            sa.Column("comment", sa.String(500), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("request_id", "step", "user_id", name="uq_approval_decision_once"),
            sa.CheckConstraint("decision IN ('approve', 'reject')", name="ck_approval_decision_value"),
        )
        for name, columns in DECISION_INDEXES.items():
            op.create_index(name, DECISIONS, columns)
    if bind.dialect.name == "postgresql":
        for statement in rls.policy_statements(rls.TENANT_TABLES_0023, {}):
            op.execute(statement)


def downgrade() -> None:
    tables = _tables()
    for table in (DECISIONS, REQUESTS, WORKFLOWS):
        if table in tables:
            op.drop_table(table)
