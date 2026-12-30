"""API keys, usage, ContextRAG outbox, audit logs and webhooks."""

import logging
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import (
    APIRouter,
    Body,
    Depends,
    HTTPException,
    Query,
    Response,
)
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import api_support, plans
from app.agent.cost import monthly_spend_microusd
from app.api_support import Name, audit
from app.core import settings
from app.db import get_db
from app.models import (
    ApiKey,
    AuditLog,
    Document,
    ExtractionRun,
    JobStatus,
    Organization,
    ProcessingJob,
    Project,
    QueryHistory,
    Role,
    UsageRecord,
    User,
    Webhook,
)
from app.project_access import accessible_project_ids
from app.security import (
    ALLOWED_SCOPES,
    ApiPrincipal,
    current_user,
    issue_api_key,
    membership,
    require_user,
)
from app.webhooks import WebhookURLError, signing_secret
from app.webhooks import validate_url as validate_webhook_url

logger = logging.getLogger("docmind")
_config = settings()
_production = _config.is_production

router = APIRouter()


@router.post("/api/v1/api-keys", status_code=201)
def create_api_key(
    organization_id: str,
    name: str = Name,
    scopes: list[str] = Body(min_length=1, max_length=len(ALLOWED_SCOPES)),
    # Repeat the parameter to limit the key to those projects. Without it the key is organization-wide
    # (legacy behaviour): it works on organization endpoints but is refused by the project endpoints.
    project_id: list[uuid.UUID] | None = Query(default=None),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.admin)
    plans.require_feature(db, org_id, "api_keys")
    if set(scopes) - ALLOWED_SCOPES:
        raise HTTPException(422, "INVALID_SCOPE")
    scopes = sorted(set(scopes))
    project_ids: list[str] | None = None
    if project_id is not None:
        for pid in set(project_id):
            if not db.scalar(select(Project.id).where(Project.id == pid, Project.organization_id == org_id)):
                raise HTTPException(404, "PROJECT_NOT_FOUND")
        project_ids = sorted(str(pid) for pid in set(project_id))
    secret, prefix, key_hash = issue_api_key()
    key = ApiKey(
        organization_id=org_id, name=name.strip(), prefix=prefix, key_hash=key_hash, scopes=scopes,
        project_ids=project_ids,
    )
    db.add(key)
    db.flush()
    audit(db, "api_key.create", "api_key", str(key.id), user, org_id)
    db.commit()
    return {"id": str(key.id), "key": secret, "prefix": prefix, "scopes": scopes, "project_ids": project_ids}


@router.get("/api/v1/api-keys")
def list_api_keys(
    organization_id: str, user: User = Depends(require_user), db: Session = Depends(get_db)
) -> list[dict[str, object]]:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.admin)
    return [
        {
            "id": str(k.id),
            "name": k.name,
            "prefix": k.prefix,
            "scopes": k.scopes,
            "last_used_at": k.last_used_at,
            "revoked_at": k.revoked_at,
        }
        for k in db.scalars(select(ApiKey).where(ApiKey.organization_id == org_id)).all()
    ]


@router.delete("/api/v1/api-keys/{key_id}", status_code=204)
def revoke_api_key(
    key_id: uuid.UUID,
    organization_id: str,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> Response:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.admin)
    key = db.scalar(select(ApiKey).where(ApiKey.id == key_id, ApiKey.organization_id == org_id))
    if not key:
        raise HTTPException(404, "API_KEY_NOT_FOUND")
    key.revoked_at = datetime.now(UTC)
    audit(db, "api_key.revoke", "api_key", str(key.id), user, org_id)
    db.commit()
    return Response(status_code=204)


@router.get("/api/v1/usage")
def usage(
    organization_id: str,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.admin, scope="usage:read")
    rows = db.execute(
        select(UsageRecord.metric, func.sum(UsageRecord.quantity))
        .where(UsageRecord.organization_id == org_id)
        .group_by(UsageRecord.metric)
    ).all()
    organization = db.get(Organization, org_id)
    if organization is None:
        raise HTTPException(404, "ORGANIZATION_NOT_FOUND")
    snapshot = plans.usage_snapshot(db, organization)
    return {
        "plan": snapshot["plan"]["code"],
        "metrics": {metric: quantity for metric, quantity in rows},
        "free_pages_limit": settings().free_pages_per_month,
        "period": snapshot["period"],
        "limits": snapshot["plan"],
        "consumption": snapshot["consumption"],
        "alerts": snapshot["alerts"],
        "totals": snapshot["totals"],
    }


@router.get("/api/v1/dashboard/summary")
def dashboard_summary(
    organization_id: str,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Real SQL activity metrics and 14-day daily series scoped to accessible projects."""
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    visible = accessible_project_ids(db, org_id, user)
    now = datetime.now(UTC)
    days = [(now - timedelta(days=i)).date() for i in range(13, -1, -1)]
    day_docs: dict[str, int] = {d.isoformat(): 0 for d in days}
    day_queries: dict[str, int] = {d.isoformat(): 0 for d in days}

    if not visible:
        return {
            "documents": {
                "total": 0,
                "completed": 0,
                "processing": 0,
                "failed": 0,
                "pending_review": 0,
                "total_pages": 0,
                "storage_bytes": 0,
            },
            "queries_30d": 0,
            "ai_cost_mtd_usd": 0.0,
            "series_14d": [
                {"date": d.isoformat(), "documents": 0, "queries": 0} for d in days
            ],
        }

    latest = (
        select(ProcessingJob.document_id, func.max(ProcessingJob.attempt).label("attempt"))
        .where(ProcessingJob.organization_id == org_id)
        .group_by(ProcessingJob.document_id)
        .subquery()
    )
    doc_rows = db.execute(
        select(Document, ProcessingJob.status)
        .outerjoin(latest, latest.c.document_id == Document.id)
        .outerjoin(
            ProcessingJob,
            (ProcessingJob.document_id == latest.c.document_id)
            & (ProcessingJob.attempt == latest.c.attempt),
        )
        .where(
            Document.organization_id == org_id,
            Document.deleted_at.is_(None),
            Document.project_id.in_(visible),
        )
    ).all()

    completed = 0
    processing = 0
    failed = 0
    total_pages = 0
    storage_bytes = 0
    doc_ids: list[uuid.UUID] = []

    for doc, job_status in doc_rows:
        doc_ids.append(doc.id)
        total_pages += int(doc.page_count or 0)
        storage_bytes += int(doc.size_bytes or 0)
        if job_status == JobStatus.completed:
            completed += 1
        elif job_status == JobStatus.failed:
            failed += 1
        elif job_status != JobStatus.cancelled:
            processing += 1
        day_key = doc.created_at.date().isoformat()
        if day_key in day_docs:
            day_docs[day_key] += 1

    pending_review = 0
    if doc_ids:
        pending_review = int(
            db.scalar(
                select(func.count(func.distinct(ExtractionRun.document_id))).where(
                    ExtractionRun.organization_id == org_id,
                    ExtractionRun.document_id.in_(doc_ids),
                    ExtractionRun.requires_review.is_(True),
                    ExtractionRun.reviewed_at.is_(None),
                )
            )
            or 0
        )

    since_30 = now - timedelta(days=30)
    q_stmt = select(QueryHistory.created_at).where(
        QueryHistory.organization_id == org_id,
        QueryHistory.created_at >= since_30,
        (QueryHistory.project_id.in_(visible)) | (QueryHistory.project_id.is_(None)),
    )
    q_timestamps = db.scalars(q_stmt).all()
    for ts in q_timestamps:
        day_key = ts.date().isoformat()
        if day_key in day_queries:
            day_queries[day_key] += 1

    ai_cost_usd = round(monthly_spend_microusd(db, org_id) / 1_000_000.0, 6)
    return {
        "documents": {
            "total": len(doc_rows),
            "completed": completed,
            "processing": processing,
            "failed": failed,
            "pending_review": pending_review,
            "total_pages": total_pages,
            "storage_bytes": storage_bytes,
        },
        "queries_30d": len(q_timestamps),
        "ai_cost_mtd_usd": ai_cost_usd,
        "series_14d": [
            {
                "date": d.isoformat(),
                "documents": day_docs[d.isoformat()],
                "queries": day_queries[d.isoformat()],
            }
            for d in days
        ],
    }


@router.get("/api/v1/jobs")
def list_jobs(
    organization_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    """Recent processing jobs and failures for operational visibility."""
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.admin, scope="usage:read")
    rows = db.execute(
        select(ProcessingJob, Document.filename)
        .join(Document, Document.id == ProcessingJob.document_id)
        .where(ProcessingJob.organization_id == org_id, Document.deleted_at.is_(None))
        .order_by(ProcessingJob.created_at.desc())
        .limit(limit)
    ).all()
    return [
        {
            "job_id": str(job.id),
            "document_id": str(job.document_id),
            "filename": filename,
            "status": job.status.value,
            "attempt": job.attempt,
            "retry_count": job.retry_count,
            "failure_code": job.failure_code,
            "failure_message": job.failure_message,
            "created_at": job.created_at,
            "started_at": job.started_at,
            "completed_at": job.completed_at,
        }
        for job, filename in rows
    ]



@router.get("/api/v1/audit-logs")
def audit_logs(
    organization_id: str, user: User = Depends(require_user), db: Session = Depends(get_db)
) -> list[dict[str, object]]:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.admin)
    return [
        {
            "action": x.action,
            "target_type": x.target_type,
            "target_id": x.target_id,
            "created_at": x.created_at,
        }
        for x in db.scalars(
            select(AuditLog)
            .where(AuditLog.organization_id == org_id)
            .order_by(AuditLog.created_at.desc())
            .limit(100)
        ).all()
    ]


class WebhookInput(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    description: str | None = Field(default=None, max_length=160)
    events: list[str] = Field(default_factory=lambda: ["document.completed"])
    project_ids: list[uuid.UUID] | None = None


ALLOWED_WEBHOOK_EVENTS = frozenset({"document.completed", "document.failed"})


def _webhook_view(webhook: Webhook) -> dict[str, object]:
    return {
        "id": str(webhook.id),
        "url": webhook.url,
        "description": webhook.description,
        "events": webhook.events,
        "project_ids": webhook.project_ids,
        "active": webhook.active,
        "last_delivery_at": webhook.last_delivery_at,
        "last_delivery_status": webhook.last_delivery_status,
        "created_at": webhook.created_at,
    }


@router.post("/api/v1/webhooks", status_code=201)
def create_webhook(
    organization_id: str,
    payload: WebhookInput,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.admin)
    plans.require_feature(db, org_id, "webhooks")
    if not payload.events or set(payload.events) - ALLOWED_WEBHOOK_EVENTS:
        raise HTTPException(422, "INVALID_WEBHOOK_EVENT")
    scoped_projects: list[str] | None = None
    if payload.project_ids is not None:
        if not payload.project_ids:
            raise HTTPException(422, "EMPTY_PROJECT_SCOPE")
        for pid in set(payload.project_ids):
            if not db.scalar(select(Project.id).where(Project.id == pid, Project.organization_id == org_id)):
                raise HTTPException(404, "PROJECT_NOT_FOUND")
        scoped_projects = sorted(str(pid) for pid in set(payload.project_ids))
    try:
        validate_webhook_url(
            payload.url, allow_insecure=settings().environment.lower() == "development"
        )
    except WebhookURLError as exc:
        raise HTTPException(422, str(exc)) from None
    webhook = Webhook(
        organization_id=org_id,
        url=payload.url,
        description=payload.description,
        events=sorted(set(payload.events)),
        project_ids=scoped_projects,
        created_by=user.id,
    )
    db.add(webhook)
    db.flush()
    audit(db, "webhook.create", "webhook", str(webhook.id), user, org_id)
    db.commit()
    # The signing secret is derived, never stored (see app.webhooks); this is the
    # only moment it is revealed to the caller.
    return {**_webhook_view(webhook), "signing_secret": signing_secret(webhook.id)}


@router.get("/api/v1/webhooks")
def list_webhooks(
    organization_id: str, user: User = Depends(require_user), db: Session = Depends(get_db)
) -> list[dict[str, object]]:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.admin)
    return [
        _webhook_view(w)
        for w in db.scalars(select(Webhook).where(Webhook.organization_id == org_id)).all()
    ]


@router.delete("/api/v1/webhooks/{webhook_id}", status_code=204)
def delete_webhook(
    webhook_id: uuid.UUID,
    organization_id: str,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> Response:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.admin)
    webhook = db.scalar(
        select(Webhook).where(Webhook.id == webhook_id, Webhook.organization_id == org_id)
    )
    if not webhook:
        raise HTTPException(404, "WEBHOOK_NOT_FOUND")
    db.delete(webhook)
    audit(db, "webhook.delete", "webhook", str(webhook_id), user, org_id)
    db.commit()
    return Response(status_code=204)
