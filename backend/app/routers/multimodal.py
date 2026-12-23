"""Multimodal endpoints for DocMind Assistant: voice STT, grounded TTS, chat attachments and realtime config."""

from __future__ import annotations

import base64
import logging
import time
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
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import api_support, conversations, plans
from app.agent import cost, orchestrator
from app.api_support import audit
from app.core import settings
from app.db import SessionLocal, get_db
from app.ingestion.embeddings import EmbedderUnavailable
from app.ingestion.vectorstore import EmbeddingModelMismatch
from app.models import Conversation, ConversationMessage, Role, User
from app.multimodal import realtime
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
        "transport": "websocket",
        "ws_path": "/api/v1/assistant/voice/realtime",
        "max_concurrent_sessions": cfg.voice_realtime_max_concurrent_sessions,
        "provider": cfg.audio_provider,
        "max_session_seconds": cfg.audio_max_duration_seconds,
        "barge_in_supported": True,
        "audio_retention_enabled": False,
    }


def _ws_execute_grounded_turn(
    db: Session,
    *,
    org_id: uuid.UUID,
    user: User | ApiPrincipal,
    question: str,
    conversation_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    document_ids: list[uuid.UUID] | None,
    synthesize: bool,
    voice: str,
    interrupted: bool,
    stt_ms: float = 0.0,
) -> list[dict[str, Any]]:
    """Run grounded assistant turn + optional TTS over WebSocket; returns ordered event payloads."""
    events: list[dict[str, Any]] = []
    t_rag_start = time.perf_counter()
    res = orchestrator.run_assistant_turn(
        db,
        org_id,
        user,
        question=question,
        conversation_id=conversation_id,
        project_id=project_id,
        document_ids=document_ids,
    )
    rag_ms = round((time.perf_counter() - t_rag_start) * 1000.0, 2)
    events.append(
        {
            "type": "answer",
            "conversation_id": res.conversation_id,
            "seq": res.seq,
            "answer": res.answer,
            "abstained": res.abstained,
            "citations": res.citations,
            "conflicts": res.conflicts,
            "tables": res.tables,
        }
    )
    tts_ms = 0.0
    if synthesize and not interrupted and res.answer:
        t_tts_start = time.perf_counter()
        spoken = redact_leaked_secrets(res.answer)
        synth = get_audio_adapter().synthesize(spoken, voice=voice[:32])
        tts_ms = round((time.perf_counter() - t_tts_start) * 1000.0, 2)
        cost.record_ai_usage(
            db,
            org_id=org_id,
            user_id=user.id if isinstance(user, User) else None,
            conversation_id=uuid.UUID(res.conversation_id) if res.conversation_id else None,
            provider=synth.provider,
            model=synth.model,
            operation="tts",
            audio_seconds=synth.duration_seconds,
        )
        db.commit()
        events.append(
            {
                "type": "audio",
                "media_type": synth.media_type,
                "duration_seconds": synth.duration_seconds,
                "audio_b64": base64.b64encode(synth.audio_bytes).decode("ascii"),
            }
        )
    first_ms = round(stt_ms + rag_ms, 2)
    total_ms = round(first_ms + tts_ms, 2)
    events.append(
        {
            "type": "metrics",
            "stt_ms": stt_ms,
            "rag_ms": rag_ms,
            "tts_ms": tts_ms,
            "first_response_ms": first_ms,
            "total_ms": total_ms,
        }
    )
    return events


@router.websocket("/api/v1/assistant/voice/realtime")
async def realtime_voice_ws(websocket: WebSocket) -> None:
    """Bidirectional WebSocket voice session with barge-in interrupt, isolation and budget control."""
    cfg = settings()
    if not cfg.feature_realtime_voice_enabled:
        await websocket.close(code=4403, reason="REALTIME_VOICE_DISABLED")
        return

    raw_org = websocket.query_params.get("organization_id", "")
    try:
        org_id = api_support.organization_id(raw_org)
    except HTTPException:
        await websocket.close(code=4400, reason="INVALID_ORGANIZATION_ID")
        return

    db = SessionLocal()
    slot_key: str | None = None
    try:
        auth = realtime.authenticate_realtime_websocket(websocket, org_id, db)
        if auth is None:
            await websocket.close(code=4403, reason="AUTH_OR_TENANT_FORBIDDEN")
            return
        user, slot_key = auth

        try:
            plans.check_query_quota(db, org_id)
            cost.enforce_ai_budget(db, org_id)
        except HTTPException as exc:
            await websocket.close(code=4402, reason=str(exc.detail or "QUOTA_OR_BUDGET"))
            return

        if not realtime.session_registry.acquire(slot_key, cfg.voice_realtime_max_concurrent_sessions):
            slot_key = None
            await websocket.close(code=4429, reason="CONCURRENCY_LIMIT_EXCEEDED")
            return

        await websocket.accept()
        await websocket.send_json(
            {
                "type": "ready",
                "audio_retention_enabled": False,
                "max_duration_seconds": cfg.audio_max_duration_seconds,
                "max_bytes": cfg.audio_max_upload_bytes,
            }
        )

        audio_buffer = bytearray()
        interrupted = False

        while True:
            msg = await websocket.receive_json()
            msg_type = str(msg.get("type") or "").strip().lower()

            if msg_type == "ping":
                await websocket.send_json({"type": "pong"})
            elif msg_type == "interrupt":
                audio_buffer.clear()
                interrupted = True
                await websocket.send_json({"type": "interrupted"})
            elif msg_type == "audio_chunk":
                interrupted = False
                raw_b64 = str(msg.get("data_b64") or "")
                try:
                    chunk = base64.b64decode(raw_b64.encode("ascii"), validate=True)
                except Exception:
                    await websocket.send_json({"type": "error", "detail": "INVALID_AUDIO_CHUNK"})
                    continue
                if len(audio_buffer) + len(chunk) > cfg.audio_max_upload_bytes:
                    audio_buffer.clear()
                    await websocket.send_json({"type": "error", "detail": "AUDIO_TOO_LARGE"})
                    continue
                audio_buffer.extend(chunk)
            elif msg_type in {"commit", "text_turn"}:
                interrupted = False
                conv_id: uuid.UUID | None = None
                proj_id: uuid.UUID | None = None
                doc_uuids: list[uuid.UUID] | None = None
                try:
                    if msg.get("conversation_id"):
                        conv_id = uuid.UUID(str(msg["conversation_id"]))
                    if msg.get("project_id"):
                        proj_id = uuid.UUID(str(msg["project_id"]))
                    if isinstance(msg.get("document_ids"), list):
                        doc_uuids = [uuid.UUID(str(d)) for d in msg["document_ids"][:25]]
                except ValueError:
                    await websocket.send_json({"type": "error", "detail": "INVALID_UUID_SCOPE"})
                    continue

                try:
                    plans.check_query_quota(db, org_id)
                    cost.enforce_ai_budget(db, org_id)
                except HTTPException as exc:
                    await websocket.send_json({"type": "error", "detail": str(exc.detail)})
                    continue

                stt_ms = 0.0
                if msg_type == "commit":
                    raw_audio = bytes(audio_buffer)
                    audio_buffer.clear()  # zero raw audio retention
                    try:
                        _, duration = validate_audio_upload(
                            raw_audio,
                            content_type=str(msg.get("content_type") or "audio/wav"),
                            declared_duration_seconds=msg.get("duration_seconds"),
                        )
                        t_stt = time.perf_counter()
                        tr = get_audio_adapter().transcribe(
                            raw_audio,
                            filename="realtime.wav",
                            language=str(msg.get("language") or "es-CL")[:16],
                        )
                        stt_ms = round((time.perf_counter() - t_stt) * 1000.0, 2)
                    except HTTPException as exc:
                        await websocket.send_json({"type": "error", "detail": str(exc.detail)})
                        continue

                    question = redact_leaked_secrets(tr.transcript)
                    cost.record_ai_usage(
                        db,
                        org_id=org_id,
                        user_id=user.id if isinstance(user, User) else None,
                        conversation_id=conv_id,
                        provider=tr.provider,
                        model=tr.model,
                        operation="stt",
                        audio_seconds=tr.duration_seconds or duration,
                    )
                    db.commit()
                    await websocket.send_json(
                        {
                            "type": "transcript",
                            "transcript": question,
                            "language": tr.language,
                            "audio_retained": False,
                        }
                    )
                else:
                    question = str(msg.get("question") or "").strip()
                    if len(question) < 2:
                        await websocket.send_json({"type": "error", "detail": "QUESTION_TOO_SHORT"})
                        continue

                try:
                    out_events = _ws_execute_grounded_turn(
                        db,
                        org_id=org_id,
                        user=user,
                        question=question,
                        conversation_id=conv_id,
                        project_id=proj_id,
                        document_ids=doc_uuids,
                        synthesize=bool(msg.get("synthesize", False)),
                        voice=str(msg.get("voice") or "alloy"),
                        interrupted=interrupted,
                        stt_ms=stt_ms,
                    )
                    audit(db, "assistant.voice.realtime", "organization", str(org_id), user, org_id)
                    db.commit()
                    for ev in out_events:
                        await websocket.send_json(ev)
                except HTTPException as exc:
                    await websocket.send_json({"type": "error", "detail": str(exc.detail)})
                except EmbedderUnavailable as exc:
                    # The HTTP exception handler does not reach a WebSocket: same code, reason only in the log.
                    logging.getLogger("docmind").error("embedder unavailable", extra={"error": str(exc), "path": "realtime"})
                    await websocket.send_json({"type": "error", "detail": "EMBEDDER_UNAVAILABLE"})
                except EmbeddingModelMismatch:
                    logging.getLogger("docmind").error("embedding model mismatch", extra={"path": "realtime"})
                    await websocket.send_json({"type": "error", "detail": "EMBEDDING_MODEL_MISMATCH"})
            elif msg_type == "close":
                await websocket.close(code=1000)
                return
            else:
                await websocket.send_json({"type": "error", "detail": "UNKNOWN_WS_MESSAGE"})
    except WebSocketDisconnect:
        return
    finally:
        if slot_key is not None:
            realtime.session_registry.release(slot_key)
        db.close()
