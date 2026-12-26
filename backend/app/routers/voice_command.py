"""Voice commands for the DocMind agent (M10).

One request: audio in, transcription, the same agent turn a written order runs, and optionally a short
spoken answer. The transcription is untrusted input exactly like typed text: it reaches the agent only
through ``orchestrator.run_assistant_turn``, which applies membership, project scope, quota, AI budget,
prompt-injection screening, auditing and history the same way it does for ``/assistant/chat``.

A voice command can never confirm a sensitive action. When the agent proposes one it stays an
``AgentPendingAction`` in ``pending`` and is resolved only through ``POST /assistant/confirm/{id}``,
which needs a signed-in user and an explicit request; saying "sí" is just another agent turn.
The audio is read into memory, screened, transcribed and dropped: it is never stored.
"""

from __future__ import annotations

import base64
import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session

from app import api_support, plans
from app.agent import cost, orchestrator
from app.api_support import audit
from app.core import settings
from app.db import get_db
from app.models import User
from app.multimodal.audio import get_audio_adapter, screen_audio_upload
from app.rag.safety import redact_leaked_secrets
from app.rate_limit import enforce
from app.routers.assistant import _format_result
from app.security import ApiPrincipal, current_user, membership

logger = logging.getLogger("docmind.voice_command")
router = APIRouter()

# Only short answers are read aloud: a long one (tables, many citations) is better read on screen.
SPEAK_MAX_CHARS = 600
QUESTION_MIN_CHARS = 2
QUESTION_MAX_CHARS = 4000
MAX_DOCUMENT_IDS = 25


def _speech_skip_reason(answer: str, *, speak: bool) -> str | None:
    if not speak:
        return "NOT_REQUESTED"
    if not answer.strip():
        return "EMPTY_ANSWER"
    if len(answer) > SPEAK_MAX_CHARS:
        return "ANSWER_TOO_LONG"
    return None


@router.post("/api/v1/assistant/voice/command")
def voice_command(
    organization_id: str,
    request: Request,
    file: UploadFile = File(...),
    language: str = Form(default="es-CL", max_length=16),
    duration_seconds: int | None = Form(default=None, ge=1),
    conversation_id: uuid.UUID | None = Form(default=None),
    project_id: uuid.UUID | None = Form(default=None),
    document_ids: list[uuid.UUID] | None = Form(default=None),
    top_k: int = Form(default=6, ge=1, le=12),
    speak: bool = Form(default=False),
    voice: str = Form(default="alloy", max_length=32),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Transcribe a spoken order and run it through the agent exactly like a written one."""
    cfg = settings()
    # Same windows as a written order to the agent plus the transcription one; the speech one only
    # when an answer is to be read aloud. Checked first so a refused call costs nothing.
    enforce(request, "assistant_chat", cfg.rate_limit_api)
    enforce(request, "assistant_stt", cfg.rate_limit_api)
    if speak:
        enforce(request, "assistant_tts", cfg.rate_limit_api)
    if not cfg.feature_voice_enabled:
        raise HTTPException(503, "VOICE_DISABLED")
    if not cfg.feature_agent_enabled:
        raise HTTPException(503, "AGENT_DISABLED")

    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    if document_ids is not None and len(document_ids) > MAX_DOCUMENT_IDS:
        raise HTTPException(422, "TOO_MANY_DOCUMENTS")
    plans.check_query_quota(db, org_id)
    cost.enforce_ai_budget(db, org_id)

    raw_bytes = file.file.read(cfg.audio_max_upload_bytes + 1)
    _, duration = screen_audio_upload(
        raw_bytes,
        content_type=file.content_type,
        declared_duration_seconds=duration_seconds,
    )

    adapter = get_audio_adapter()
    stt = adapter.transcribe(
        raw_bytes,
        filename=api_support.sanitize_filename(file.filename),
        language=language,
    )
    del raw_bytes  # the audio is never kept past the transcription
    transcript = redact_leaked_secrets(stt.transcript).strip()
    cost.record_ai_usage(
        db,
        org_id=org_id,
        user_id=user.id if isinstance(user, User) else None,
        provider=stt.provider,
        model=stt.model,
        operation="stt",
        audio_seconds=stt.duration_seconds or duration,
    )
    audit(db, "assistant.voice.transcribe", "organization", str(org_id), user, org_id)
    # The transcription was paid for even if the order is then refused: keep its accounting.
    db.commit()

    if len(transcript) < QUESTION_MIN_CHARS:
        raise HTTPException(422, "EMPTY_TRANSCRIPT")
    if len(transcript) > QUESTION_MAX_CHARS:
        raise HTTPException(422, "TRANSCRIPT_TOO_LONG")

    res = orchestrator.run_assistant_turn(
        db,
        org_id,
        user,
        question=transcript,
        conversation_id=conversation_id,
        project_id=project_id,
        document_ids=document_ids,
        top_k=top_k,
    )

    speech: dict[str, Any] | None = None
    skip_reason = _speech_skip_reason(res.answer, speak=speak)
    if skip_reason is None:
        try:
            cost.enforce_ai_budget(db, org_id)
        except HTTPException as exc:
            if exc.status_code != 402:
                raise
            skip_reason = "AI_BUDGET_EXCEEDED"
    if skip_reason is None:
        synth = adapter.synthesize(redact_leaked_secrets(res.answer), voice=voice)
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
        speech = {
            "media_type": synth.media_type,
            "duration_seconds": synth.duration_seconds,
            "provider": synth.provider,
            "audio_b64": base64.b64encode(synth.audio_bytes).decode("ascii"),
        }

    audit(
        db,
        "assistant.voice.command",
        "conversation" if res.conversation_id else "organization",
        str(res.conversation_id or org_id),
        user,
        org_id,
    )
    db.commit()

    pending = res.pending_action
    return {
        "transcript": transcript,
        "language": stt.language,
        "duration_seconds": stt.duration_seconds,
        "provider": stt.provider,
        "audio_retained": False,
        "agent": _format_result(res),
        # Spelled out for clients: the pending action waits for the explicit confirmation endpoint.
        "confirmation_required": bool(pending and pending.get("status") == "pending"),
        "speech": speech,
        "speech_skipped_reason": skip_reason,
    }
