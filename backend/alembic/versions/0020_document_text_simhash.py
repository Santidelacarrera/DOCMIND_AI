"""Text fingerprint for near-duplicate detection (documents.text_simhash), with backfill.

Revision ID: 0020_document_text_simhash
Revises: 0019_extraction_field_corrections

Additive only: one nullable BIGINT column (a catalog-only change on PostgreSQL, no table rewrite). The
backfill computes the SimHash of each live document from its stored page text and leaves it null when the
text is too short; it reads pages document by document and changes no other column.

The fingerprint function is a frozen copy of ``app.duplicates.simhash`` as of this revision, so this
migration keeps computing the same values even if the application code changes later
(tests/test_duplicates.py checks that both agree today).
"""

import hashlib
import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa

from alembic import op

revision = "0020_document_text_simhash"
down_revision = "0019_extraction_field_corrections"
branch_labels = None
depends_on = None

# Frozen copy of app.duplicates (revision 0020): do not import application code from a migration.
_MIN_WORDS = 20
_MAX_WORDS = 20_000
_SHINGLES = (1, 2)
_WORD = re.compile(r"\w+", re.UNICODE)


def simhash(pages_text: Sequence[str]) -> int | None:
    """Signed 64-bit SimHash of the text (fits a BIGINT), or None when there are too few words."""
    folded = unicodedata.normalize("NFKD", " ".join(pages_text))
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch)).lower()
    words = _WORD.findall(folded)[:_MAX_WORDS]
    if len(words) < _MIN_WORDS:
        return None
    features: Counter[str] = Counter()
    for size in _SHINGLES:
        features.update(" ".join(words[i : i + size]) for i in range(len(words) - size + 1))
    weights = [0] * 64
    for feature, count in features.items():
        value = int.from_bytes(hashlib.blake2b(feature.encode(), digest_size=8).digest(), "big")
        for bit in range(64):
            weights[bit] += count if value >> bit & 1 else -count
    unsigned = sum(1 << bit for bit in range(64) if weights[bit] > 0)
    return unsigned - (1 << 64) if unsigned >= 1 << 63 else unsigned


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
