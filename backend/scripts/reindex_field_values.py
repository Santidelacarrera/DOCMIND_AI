"""Recalculate the searchable field values (document_field_index) with the current readers.

    cd backend && python scripts/reindex_field_values.py [--organization-id <uuid>] [--batch-size 200] [--dry-run]

The search filters (RUT, folio, amount and date ranges), the financial dashboard and the alerts read
``document_field_index``, which keeps each document's values as they were read when they were written.
After a change to how amounts or dates are read (``app.values``), older rows keep the old reading and
can disagree with documents processed since. This rewrites, from each live document's latest completed
extraction (with the people's corrections), the rows that differ from what a fresh write would make,
through the same write path a new extraction takes (``app.field_index.refresh_document``). It needs no
migration and does not call the LLM; extractions, reviews and vectors are not touched.

Idempotent: a document whose rows are already right is left as it is, so a second run reports 0
changed. It never waits on the API or the worker: a document being deleted, given a new version,
processed or corrected at that moment is skipped as busy, to pick up on a later run. Deleted
documents are skipped (their values stay out of search). ``--dry-run`` only counts the
documents whose rows would change and writes nothing. Without ``--organization-id`` it covers every
organization. Commits once per batch of ``--batch-size`` documents.

It reads every organization's documents through the system database session (no row-level security),
so it is for an operator to run by hand, with the operation DATABASE_URL, never from the API or a
scheduled job. Requires DATABASE_URL. Prints one JSON line of counts (documents seen, changed,
unchanged, skipped without a completed extraction, skipped because deleted meanwhile, skipped as busy)
and the elapsed time; no document content is printed.
"""

import argparse
import json
import sys
import time
import uuid
from typing import Any

from sqlalchemy import select

from app import field_index
from app.db import SystemSessionLocal as SessionLocal  # every organization's documents
from app.models import Document


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def reindex(*, organization_id: uuid.UUID | None = None, batch_size: int = 200,
            dry_run: bool = False) -> dict[str, Any]:
    counts = {"documents_seen": 0, "changed": 0, "unchanged": 0, "skipped_no_completed_run": 0,
              "skipped_deleted": 0, "skipped_busy": 0}
    outcome_key = {"changed": "changed", "unchanged": "unchanged", "no_completed_run": "skipped_no_completed_run",
                   "missing": "skipped_deleted", "busy": "skipped_busy"}
    last_id: uuid.UUID | None = None
    while True:
        with SessionLocal() as db:
            query = select(Document.organization_id, Document.id).where(Document.deleted_at.is_(None))
            if organization_id is not None:
                query = query.where(Document.organization_id == organization_id)
            if last_id is not None:
                query = query.where(Document.id > last_id)
            batch = db.execute(query.order_by(Document.id).limit(batch_size)).all()
            if not batch:
                break
            for org_id, document_id in batch:
                counts["documents_seen"] += 1
                counts[outcome_key[field_index.refresh_document(db, org_id, document_id, dry_run=dry_run)]] += 1
            if dry_run:
                db.rollback()
            else:
                db.commit()
            last_id = batch[-1][1]
    return {**counts, "dry_run": dry_run}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--organization-id", type=uuid.UUID, default=None, help="only this organization")
    parser.add_argument("--batch-size", type=_positive, default=200, help="documents per commit (default 200)")
    parser.add_argument("--dry-run", action="store_true", help="count the documents that would change, write nothing")
    args = parser.parse_args(argv)
    started = time.perf_counter()
    report = reindex(organization_id=args.organization_id, batch_size=args.batch_size, dry_run=args.dry_run)
    print(json.dumps({**report, "seconds": round(time.perf_counter() - started, 1)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
