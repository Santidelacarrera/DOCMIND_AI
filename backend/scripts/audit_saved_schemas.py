"""List saved extraction schema versions that today's save checks would refuse.

Read-only: it changes nothing. A version saved before a check existed (an unknown type, a pattern that
doesn't compile, a ``$ref`` outside the schema, a reference loop, too much expansion) no longer fails
the job, but every document that uses it goes to review with ``SCHEMA_DEFINITION_INVALID``. This finds
them so they can be fixed, with a new version, before documents arrive.

    cd backend && python scripts/audit_saved_schemas.py

Requires DATABASE_URL. Prints one JSON line per refused version (organization, schema, version, whether
it is the schema's latest version and whether the schema is active, and the reason), then a JSON line of
counts. Neither the schema nor any value from it is printed: the reason names only the check that
failed. Exit status 1 when any version would be refused.

It reads every organization's schemas through the system database session (no row-level security), so
it is for an operator to run by hand, with the operation DATABASE_URL, never from the API or a scheduled
job. Its output names organizations and schemas: keep it out of tickets and the repository.

It also helps the review of #199 (documind/revision-ssrf-ref.md): a version reported with "has a
reference outside the schema" is one the worker may have fetched before #199, to cross-check against
the worker's outbound network logs from before that merge.
"""

import json
import sys
from typing import Any

from sqlalchemy import func, select

from app.db import SystemSessionLocal as SessionLocal  # every organization's schemas
from app.models import ExtractionSchema, ExtractionSchemaVersion
from app.routers.schemas import schema_problem

MAX_REASON = 200


def audit() -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    with SessionLocal() as db:
        latest = dict(db.execute(select(ExtractionSchemaVersion.schema_id, func.max(ExtractionSchemaVersion.version))
                                 .group_by(ExtractionSchemaVersion.schema_id)).all())
        rows = db.execute(
            select(ExtractionSchemaVersion, ExtractionSchema)
            .join(ExtractionSchema, ExtractionSchema.id == ExtractionSchemaVersion.schema_id)
            .order_by(ExtractionSchema.organization_id, ExtractionSchema.id, ExtractionSchemaVersion.version)
        ).all()
        for version, schema in rows:
            problem = schema_problem(version.json_schema)
            if problem:
                found.append({
                    "organization_id": str(schema.organization_id),
                    "schema_id": str(schema.id),
                    "version": version.version,
                    "latest": version.version == latest.get(schema.id),
                    "active": schema.active,
                    "reason": problem[:MAX_REASON],
                })
    return found


def main() -> int:
    found = audit()
    for item in found:
        print(json.dumps(item))
    print(json.dumps({"refused_versions": len(found),
                      "refused_latest_active": sum(1 for f in found if f["latest"] and f["active"])}))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
