"""Multimodal endpoints for DocMind Assistant: voice STT, grounded TTS, chat attachments and realtime config."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import api_support, conversations, plans
from app.agent import cost
from app.api_support import audit
from app.core import settings
from app.db import get_db
from app.models import Conversation, ConversationMessage, Role, User
from app.multimodal.audio import get_audio_adapter, validate_audio_upload
from app.rag.safety import redact_leaked_secrets
from app.rate_limit import enforce
from app.routers import documents as documents_router
from app.security import ApiPrincipal, current_user, membership

router = APIRouter()


class SynthesizeInput(BaseModel):
    text: str | None = Field(default=None, max_length=4000)
    conversation_id: uuid.UUID | None = None
    turn_seq: int | None = Field(default=None, ge=1)
    voice: str = Field(default="alloy", max_length=32)


@router.post("/api/v1/assistant/voice/transcribe")
async def transcribe_voice(
    organization_id: str,
    request: Request,
    file: UploadFile = File(...),
    language: str = Form(default="es-CL"),
    duration_seconds: int | None = Form(default=None),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Transcribe short audio in memory (zero raw audio retention by default)."""
    enforce(request, "assistant_stt", settings().rate_limit_api)
    cfg = settings()
    if not cfg.feature_voice_enabled:
        raise HTTPException(503, "VOICE_DISABLED")

    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    plans.check_query_quota(db, org_id)
    cost.enforce_ai_budget(db, org_id)

    raw_bytes = await file.read(cfg.audio_max_upload_bytes + 1)
    _, duration = validate_audio_upload(
        raw_bytes,
        content_type=file.content_type,
        declared_duration_seconds=duration_seconds,
    )

    adapter = get_audio_adapter()
    result = adapter.transcribe(
        raw_bytes,
        filename=api_support.sanitize_filename(file.filename),
        language=language[:16],
    )
    safe_transcript = redact_leaked_secrets(result.transcript)

    cost.record_ai_usage(
        db,
        org_id=org_id,
        user_id=user.id if isinstance(user, User) else None,
        provider=result.provider,
        model=result.model,
        operation="stt",
        audio_seconds=result.duration_seconds or duration,
    )
    audit(
        db,
        "assistant.voice.transcribe",
        "organization",
        str(org_id),
        user,
        org_id,
    )
    db.commit()
    return {
        "transcript": safe_transcript,
        "language": result.language,
        "duration_seconds": result.duration_seconds,
        "provider": result.provider,
        "audio_retained": False,
        "editable": True,
    }


@router.post("/api/v1/assistant/voice/synthesize")
def synthesize_voice(
    organization_id: str,
    payload: SynthesizeInput,
    request: Request,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Synthesize spoken audio strictly from verified assistant text (no unbacked generation)."""
    enforce(request, "assistant_tts", settings().rate_limit_api)
    cfg = settings()
    if not cfg.feature_voice_enabled:
        raise HTTPException(503, "VOICE_DISABLED")

    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    cost.enforce_ai_budget(db, org_id)

    spoken_text = (payload.text or "").strip()
    if payload.conversation_id is not None:
        if not isinstance(user, User):
            raise HTTPException(403, "SESSION_USER_REQUIRED")
        conv = db.scalar(
            select(Conversation).where(
                Conversation.id == payload.conversation_id,
                Conversation.organization_id == org_id,
                Conversation.user_id == user.id,
            )
        )
        if conv is None:
            raise HTTPException(404, "CONVERSATION_NOT_FOUND")
        if payload.turn_seq is not None and conversations.enabled():
            msg = db.scalar(
                select(ConversationMessage).where(
                    ConversationMessage.conversation_id == conv.id,
                    ConversationMessage.seq == payload.turn_seq,
                    ConversationMessage.role == "assistant",
                )
            )
            if msg is None:
                raise HTTPException(404, "ASSISTANT_TURN_NOT_FOUND")
            turn_data = conversations.open_turn(org_id, conv.id, msg.seq, msg.role, msg.payload)
            spoken_text = str(turn_data.get("text") or "").strip()

    if not spoken_text:
        raise HTTPException(422, "SYNTHESIS_TEXT_REQUIRED")

    spoken_text = redact_leaked_secrets(spoken_text)
    adapter = get_audio_adapter()
    result = adapter.synthesize(spoken_text, voice=payload.voice)

    cost.record_ai_usage(
        db,
        org_id=org_id,
        user_id=user.id if isinstance(user, User) else None,
        conversation_id=payload.conversation_id,
        provider=result.provider,
        model=result.model,
        operation="tts",
        audio_seconds=result.duration_seconds,
    )
    audit(
        db,
        "assistant.voice.synthesize",
        "conversation" if payload.conversation_id else "organization",
        str(payload.conversation_id or org_id),
        user,
        org_id,
    )
    db.commit()
    return Response(
        result.audio_bytes,
        media_type=result.media_type,
        headers={
            "X-Audio-Provider": result.provider,
            "X-Audio-Duration-Seconds": str(result.duration_seconds),
            "Cache-Control": "no-store",
        },
    )


@router.post("/api/v1/assistant/attachments", status_code=status.HTTP_202_ACCEPTED, response_model=None)
def attach_document_in_chat(
    organization_id: str,
    project_id: uuid.UUID,
    request: Request,
    file: UploadFile = File(...),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, object] | JSONResponse:
    """Attach an image, PDF, Word, Excel or PPT directly in DocMind Assistant via validated ingestion."""
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.member, scope="documents:write")
    return documents_router.upload_document(
        organization_id=organization_id,
        project_id=project_id,
        request=request,
        schema_id=None,
        file=file,
        user=user,
        db=db,
    )


@router.get("/api/v1/assistant/realtime/config")
def realtime_voice_config(
    organization_id: str,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Expose feature-flagged realtime WebRTC/WebSocket readiness without fake telemetry."""
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    cfg = settings()
    return {
        "enabled": bool(cfg.feature_realtime_voice_enabled),
        "turn_based_voice_enabled": bool(cfg.feature_voice_enabled),
        "transport": "webrtc-or-websocket",
        "provider": cfg.audio_provider,
        "max_session_seconds": cfg.audio_max_duration_seconds,
        "barge_in_supported": True,
        "audio_retention_enabled": False,
    }
