"""Keep the LLM usage that failed attempts of a processing job already paid for.

Revision ID: 0017_job_spent_usage
Revises: 0016_performance_indexes
"""

import sqlalchemy as sa

from alembic import op

revision = "0017_job_spent_usage"
down_revision = "0016_performance_indexes"
branch_labels = None
depends_on = None


def _has_column() -> bool:
    # Like 0016, tolerate a schema built from the models (tests create_all, then stamp).
    return "spent_usage" in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("processing_jobs")}


def upgrade() -> None:
    # Nullable and without a default: adding it is a catalog-only change, no table rewrite.
    if not _has_column():
        op.add_column("processing_jobs", sa.Column("spent_usage", sa.JSON(), nullable=True))


def downgrade() -> None:
    if _has_column():
        op.drop_column("processing_jobs", "spent_usage")
