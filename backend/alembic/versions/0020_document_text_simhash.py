"""Text fingerprint for near-duplicate detection (documents.text_simhash), with backfill.

Revision ID: 0020_document_text_simhash
Revises: 0019_extraction_field_corrections

Additive only: one nullable BIGINT column (a catalog-only change on PostgreSQL, no table rewrite). The
backfill computes the SimHash of each live document from its stored page text (app.duplicates) and leaves
it null when the text is too short; it reads pages document by document and changes no other column.
"""

from typing import Any

import sqlalchemy as sa

from alembic import op
from app.duplicates import simhash

revision = "0020_document_text_simhash"
down_revision = "0019_extraction_field_corrections"
branch_labels = None
depends_on = None


def _has_column() -> bool:
    return "text_simhash" in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("documents")}


def _backfill(bind: Any) -> None:
    documents = sa.table(
        "documents", sa.column("id", sa.Uuid()), sa.column("deleted_at", sa.DateTime(timezone=True)),
        sa.column("text_simhash", sa.BigInteger()),
    )
    pages = sa.table(
        "document_pages", sa.column("document_id", sa.Uuid()), sa.column("page_number", sa.Integer()),
        sa.column("text", sa.Text()),
    )
    ids = [row[0] for row in bind.execute(sa.select(documents.c.id).where(documents.c.deleted_at.is_(None)))]
    for document_id in ids:
        texts = [
            row[0] or ""
            for row in bind.execute(
                sa.select(pages.c.text).where(pages.c.document_id == document_id).order_by(pages.c.page_number)
            )
        ]
        value = simhash(texts)
        if value is not None:
            bind.execute(sa.update(documents).where(documents.c.id == document_id).values(text_simhash=value))


def upgrade() -> None:
    if not _has_column():
        op.add_column("documents", sa.Column("text_simhash", sa.BigInteger(), nullable=True))
        _backfill(op.get_bind())


def downgrade() -> None:
    if _has_column():
        with op.batch_alter_table("documents") as batch_op:
            batch_op.drop_column("text_simhash")
