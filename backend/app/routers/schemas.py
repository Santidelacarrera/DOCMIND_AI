"""Extraction schemas and their versions."""

import json
import logging
import uuid

from fastapi import (
    APIRouter,
    Body,
    Depends,
    HTTPException,
    Query,
    Request,
)
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import api_support, intelligence, plans, schema_keywords
from app.api_support import MAX_SCHEMA_BYTES, Name, audit
from app.core import settings
from app.db import get_db
from app.models import (
    ExtractionField,
    ExtractionRun,
    ExtractionSchema,
    ExtractionSchemaVersion,
    Project,
    Role,
    RunStatus,
    User,
)
from app.processing import is_strict_compatible
from app.project_access import require_document
from app.rate_limit import enforce
from app.security import (
    ApiPrincipal,
    current_user,
    membership,
    require_user,
)
from app.validation import (
    ValidationUnavailable,
    definition_problem,
    issues_require_review,
    validate_fields,
)

logger = logging.getLogger("docmind")
_config = settings()
_production = _config.is_production

router = APIRouter()


def schema_problem(json_schema: object) -> str | None:
    """Why a tenant schema would be refused on save, or None. It must be an object schema, small enough,
    and valid JSON Schema 2020-12 (known types, numbers where numbers go, patterns that compile). A schema
    that only passed the first two checks used to be saved and then fail every extraction that used it.
    References must point inside the schema. scripts/audit_saved_schemas.py runs the same checks over
    schemas saved before them."""
    if not isinstance(json_schema, dict) or json_schema.get("type") != "object":
        return "not an object schema"
    if len(json.dumps(json_schema)) > MAX_SCHEMA_BYTES:
        return f"larger than {MAX_SCHEMA_BYTES} bytes"
    # Our own checks first: they never recurse, so a schema nested deep enough to break check_schema is
    # refused here. Only references into the schema itself ("#/$defs/x"), no keyword that moves "#", and
    # no reference loop: any of those would fail every extraction that used the schema.
    problem = _structure_problem(json_schema)
    if problem:
        return problem
    keyword = schema_keywords.keyword_problems(json_schema)
    return keyword[0][1] if keyword else None


def _structure_problem(json_schema: dict[str, object]) -> str | None:
    """schema_problem without the size and per-field keyword checks."""
    problem = definition_problem(json_schema)
    if problem:
        return problem
    try:
        Draft202012Validator.check_schema(json_schema)
    except SchemaError as exc:
        # Only the meta-schema keyword that failed: exc.message quotes the tenant's own value (a broken
        # pattern, an enum entry), and the reason is printed by scripts/audit_saved_schemas.py.
        return f"not valid JSON Schema ({exc.validator} check failed)"
    except RecursionError:
        return "too deeply nested to check"
    return None


def _check_schema(json_schema: dict[str, object]) -> None:
    """422 SCHEMA_INVALID when schema_problem finds anything."""
    if schema_problem(json_schema):
        raise HTTPException(422, "SCHEMA_INVALID")


def _check_plan(
    db: Session, org_id: uuid.UUID, json_schema: dict[str, object], prompt_instructions: str | None
) -> None:
    """Fields of the organization's own need the plan's ``custom_schemas``. A built-in template as it is does
    not: every plan extracts with them. Schemas already saved keep working on any plan (docs/VENTA_MANUAL.md)."""
    templates = [t["json_schema"] for t in intelligence.SCHEMA_TEMPLATES.values()]
    if prompt_instructions or json_schema not in templates:
        plans.require_feature(db, org_id, "custom_schemas")


@router.post("/api/v1/schemas", status_code=201)
def create_schema(
    organization_id: str,
    json_schema: dict[str, object] = Body(...),
    name: str = Name,
    project_id: uuid.UUID | None = None,
    description: str | None = Query(default=None, max_length=2000),
    prompt_instructions: str | None = Query(default=None, max_length=4000),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.member)
    _check_plan(db, org_id, json_schema, prompt_instructions)
    _check_schema(json_schema)
    if not name.strip():
        raise HTTPException(422, "Schema name is required")
    if project_id and not db.scalar(
        select(Project).where(Project.id == project_id, Project.organization_id == org_id)
    ):
        raise HTTPException(404, "PROJECT_NOT_FOUND")
    schema = ExtractionSchema(
        organization_id=org_id,
        project_id=project_id,
        name=name.strip(),
        description=description,
        created_by=user.id,
    )
    db.add(schema)
    db.flush()
    version = ExtractionSchemaVersion(
        schema_id=schema.id,
        version=1,
        json_schema=json_schema,
        prompt_instructions=prompt_instructions,
    )
    db.add(version)
    audit(db, "schema.create", "schema", str(schema.id), user, org_id)
    db.commit()
    return {"id": str(schema.id), "version_id": str(version.id), "version": 1}


@router.get("/api/v1/schemas")
def schemas(
    organization_id: str,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="schemas:read")
    return [
        {
            "id": str(s.id),
            "name": s.name,
            "description": s.description,
            "active": s.active,
            "project_id": str(s.project_id) if s.project_id else None,
        }
        for s in db.scalars(
            select(ExtractionSchema).where(ExtractionSchema.organization_id == org_id)
        ).all()
    ]


def _owned_schema(db: Session, org_id: uuid.UUID, schema_id: uuid.UUID) -> ExtractionSchema:
    schema = db.scalar(
        select(ExtractionSchema).where(
            ExtractionSchema.id == schema_id, ExtractionSchema.organization_id == org_id
        )
    )
    if not schema:
        raise HTTPException(404, "SCHEMA_NOT_FOUND")
    return schema


@router.get("/api/v1/schemas/{schema_id}/versions")
def schema_versions(
    schema_id: uuid.UUID,
    organization_id: str,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="schemas:read")
    _owned_schema(db, org_id, schema_id)
    versions = db.scalars(
        select(ExtractionSchemaVersion)
        .where(ExtractionSchemaVersion.schema_id == schema_id)
        .order_by(ExtractionSchemaVersion.version.desc())
    ).all()
    return [
        {
            "id": str(v.id),
            "version": v.version,
            "json_schema": v.json_schema,
            "prompt_instructions": v.prompt_instructions,
            "created_at": v.created_at,
        }
        for v in versions
    ]


@router.post("/api/v1/schemas/{schema_id}/versions", status_code=201)
def create_schema_version(
    schema_id: uuid.UUID,
    organization_id: str,
    json_schema: dict[str, object] = Body(...),
    prompt_instructions: str | None = Query(default=None, max_length=4000),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Publish a new version of an existing schema. Prior versions are kept for
    audit and so in-flight jobs that pinned an old version keep working."""
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.member)
    schema = _owned_schema(db, org_id, schema_id)
    _check_plan(db, org_id, json_schema, prompt_instructions)
    _check_schema(json_schema)
    latest = db.scalar(
        select(func.coalesce(func.max(ExtractionSchemaVersion.version), 0)).where(
            ExtractionSchemaVersion.schema_id == schema_id
        )
    )
    version = ExtractionSchemaVersion(
        schema_id=schema.id,
        version=int(latest or 0) + 1,
        json_schema=json_schema,
        prompt_instructions=prompt_instructions,
    )
    db.add(version)
    db.flush()
    audit(db, "schema.version.create", "schema", str(schema.id), user, org_id)
    db.commit()
    return {"id": str(version.id), "version": version.version}


# Past this many top-level fields a refused schema is reported as a whole, not field by field: each field
# is checked on its own, and the endpoint must stay cheap.
MAX_FIELD_BREAKDOWN = 200


def _uses_reference(node: object) -> bool:
    stack: list[object] = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            if "$ref" in item or "$dynamicRef" in item:
                return True
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return False


def field_problems(json_schema: dict[str, object]) -> list[dict[str, str | None]]:
    """Why the schema would be refused on save, as ``{field, problem}`` rows (``field`` is None for a
    problem that is not about one top-level field). Empty when the schema would be saved. Each field is
    checked on its own with the same checks as the save, so the editor can show the error next to it."""
    problem = schema_problem(json_schema)
    if problem is None:
        return []
    found: list[dict[str, str | None]] = [
        {"field": name, "problem": reason} for name, reason in schema_keywords.keyword_problems(json_schema)]
    props = json_schema.get("properties") if isinstance(json_schema, dict) else None
    size_ok = isinstance(json_schema, dict) and len(json.dumps(json_schema)) <= MAX_SCHEMA_BYTES
    if size_ok and isinstance(props, dict) and len(props) <= MAX_FIELD_BREAKDOWN:
        for name, spec in props.items():
            single: dict[str, object] = {"type": "object", "properties": {name: spec}}
            if "$defs" in json_schema and _uses_reference(spec):
                single["$defs"] = json_schema["$defs"]
            reason = _structure_problem(single)
            if reason and not any(row["field"] == name for row in found):
                found.append({"field": str(name), "problem": reason})
    if not found:
        found.append({"field": None, "problem": problem})
    return found


def _latest_completed_run(db: Session, org_id: uuid.UUID, document_id: uuid.UUID) -> ExtractionRun | None:
    return db.scalar(
        select(ExtractionRun)
        .where(
            ExtractionRun.document_id == document_id,
            ExtractionRun.organization_id == org_id,
            ExtractionRun.status == RunStatus.completed,
        )
        .order_by(ExtractionRun.created_at.desc())
    )


@router.post("/api/v1/schemas/preview")
def preview_schema(
    organization_id: str,
    request: Request,
    json_schema: dict[str, object] = Body(...),
    document_id: uuid.UUID | None = None,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Check a proposed schema without saving anything (M2, editor de campos).

    Returns the problems that would refuse it on save, field by field, and, with ``document_id``, how
    that document's latest completed extraction would come out under it: each value after the field's
    ``x-normalize``, the issues validation would raise and whether it would go to review. No model is
    called (no cost) and nothing is written but the audit entry: the values are the ones the model
    already returned for that document."""
    enforce(request, "schema_preview", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="schemas:read")
    problems = field_problems(json_schema)
    out: dict[str, object] = {
        "valid": not problems,
        "problems": problems,
        "strict_output": not problems and is_strict_compatible(json_schema),
        "document": None,
    }
    if document_id is None:
        return out
    membership(org_id, user, db, scope="documents:read")
    document = require_document(db, org_id, user, document_id)
    if problems:
        return out  # an invalid schema is never run against data
    run = _latest_completed_run(db, org_id, document.id)
    if run is None:
        raise HTTPException(404, "EXTRACTION_NOT_FOUND")
    rows = db.scalars(
        select(ExtractionField)
        .where(ExtractionField.extraction_run_id == run.id)
        .order_by(ExtractionField.name.asc())
    ).all()
    raw = {row.name: row.original_value for row in rows}
    confidence = {row.name: row.confidence for row in rows if row.confidence is not None}
    fields, normalized = schema_keywords.normalize_fields(json_schema, raw)
    # This endpoint runs in the API's thread pool, where no timer can stop a slow pattern: validate_fields
    # then validates in a separate process that is killed at MAX_VALIDATION_SECONDS (the issue says
    # FIELDS_VALIDATION_TIMEOUT). Busy or unable to start one, it answers 503 rather than validate unbounded.
    try:
        issues = validate_fields(json_schema, fields, confidence)
    except ValidationUnavailable:
        raise HTTPException(503, "VALIDATION_UNAVAILABLE", headers={"Retry-After": "5"}) from None
    per_field = schema_keywords.min_confidence(json_schema)
    default = settings().confidence_review_threshold
    declared = json_schema.get("properties")
    declared_names = list(declared) if isinstance(declared, dict) else []
    out["document"] = {
        "document_id": str(document.id),
        "filename": document.filename,
        "run_id": str(run.id),
        "fields": [
            {
                "name": name,
                "value": raw[name],
                "normalized_value": fields[name],
                "normalization": normalized.get(name),
                "confidence": confidence.get(name),
                "review_threshold": max(default, per_field.get(name, 0.0)),
                "issues": [i for i in issues if i.get("field") == name],
            }
            for name in raw
        ],
        "missing": [name for name in declared_names if name not in raw],
        "document_issues": [i for i in issues if not i.get("field")],
        "requires_review": issues_require_review(issues),
    }
    audit(db, "schema.preview", "document", str(document.id), user, org_id)
    db.commit()
    return out
