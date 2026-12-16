"""Configurable AI & multimodal cost tracking and per-organization monthly budget guard."""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import settings
from app.models import AiUsageEvent
from app.plans import billing_period

# Default unit pricing in USD per 1M tokens (or per audio minute for STT/TTS).
# Override via AI_PRICING_JSON without modifying core code.
DEFAULT_MODEL_PRICING: dict[str, dict[str, float]] = {
    "mock": {"input_per_1m_usd": 0.0, "output_per_1m_usd": 0.0, "audio_per_min_usd": 0.0},
    "gpt-4o-mini": {"input_per_1m_usd": 0.15, "output_per_1m_usd": 0.60},
    "gpt-4o": {"input_per_1m_usd": 2.50, "output_per_1m_usd": 10.00},
    "claude-3-5-sonnet": {"input_per_1m_usd": 3.00, "output_per_1m_usd": 15.00},
    "gemini-2.0-flash": {"input_per_1m_usd": 0.10, "output_per_1m_usd": 0.40},
    "whisper-1": {"audio_per_min_usd": 0.006},
    "tts-1": {"audio_per_min_usd": 0.015},
}


def pricing_catalog() -> dict[str, dict[str, float]]:
    """Return effective pricing table merged with AI_PRICING_JSON when configured."""
    merged = {k: dict(v) for k, v in DEFAULT_MODEL_PRICING.items()}
    raw = settings().ai_pricing_json
    if raw:
        try:
            custom = json.loads(raw)
            if isinstance(custom, dict):
                for model_name, rates in custom.items():
                    if isinstance(rates, dict):
                        merged[str(model_name)] = {
                            str(rk): float(rv)
                            for rk, rv in rates.items()
                            if isinstance(rv, (int, float))
                        }
        except (ValueError, TypeError):
            pass
    return merged


def estimate_text_microusd(model: str, prompt_tokens: int, completion_tokens: int) -> int:
    """Compute integer micro-USD (1 USD = 1,000,000 microUSD) for token consumption."""
    rates = pricing_catalog().get(model, DEFAULT_MODEL_PRICING["mock"])
    in_usd = (max(0, prompt_tokens) / 1_000_000.0) * float(rates.get("input_per_1m_usd", 0.0))
    out_usd = (max(0, completion_tokens) / 1_000_000.0) * float(rates.get("output_per_1m_usd", 0.0))
    return round((in_usd + out_usd) * 1_000_000)


def estimate_audio_microusd(model: str, audio_seconds: int) -> int:
    """Compute integer micro-USD for speech-to-text or text-to-speech seconds."""
    rates = pricing_catalog().get(model, DEFAULT_MODEL_PRICING["mock"])
    mins = max(0, audio_seconds) / 60.0
    usd = mins * float(rates.get("audio_per_min_usd", 0.0))
    return round(usd * 1_000_000)


def monthly_spend_microusd(db: Session, org_id: uuid.UUID) -> int:
    """Total AI + multimodal cost accrued by the organization during the active month."""
    _, period_start, _ = billing_period()
    total = db.scalar(
        select(func.coalesce(func.sum(AiUsageEvent.estimated_cost_microusd), 0)).where(
            AiUsageEvent.organization_id == org_id,
            AiUsageEvent.created_at >= period_start,
        )
    )
    return int(total or 0)


def enforce_ai_budget(db: Session, org_id: uuid.UUID) -> None:
    """Block AI execution when an explicit monthly USD budget cap is configured and reached."""
    cap_usd = float(settings().ai_monthly_budget_usd or 0.0)
    if cap_usd <= 0.0:
        return
    spent_micro = monthly_spend_microusd(db, org_id)
    if spent_micro >= round(cap_usd * 1_000_000):
        raise HTTPException(402, "AI_BUDGET_EXCEEDED")


def record_ai_usage(
    db: Session,
    *,
    org_id: uuid.UUID,
    user_id: uuid.UUID | None,
    provider: str,
    model: str,
    operation: str,
    conversation_id: uuid.UUID | None = None,
    document_id: uuid.UUID | None = None,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    audio_seconds: int = 0,
) -> AiUsageEvent:
    """Persist an itemized AI usage & cost event without storing raw text or audio payloads."""
    microusd = (
        estimate_audio_microusd(model, audio_seconds)
        if operation in {"stt", "tts"}
        else estimate_text_microusd(model, prompt_tokens, completion_tokens)
    )
    ev = AiUsageEvent(
        organization_id=org_id,
        user_id=user_id,
        conversation_id=conversation_id,
        document_id=document_id,
        provider=provider[:40],
        model=model[:120],
        operation=operation[:32],
        prompt_tokens=max(0, prompt_tokens),
        completion_tokens=max(0, completion_tokens),
        audio_seconds=max(0, audio_seconds),
        estimated_cost_microusd=microusd,
    )
    db.add(ev)
    return ev


def usage_breakdown(db: Session, org_id: uuid.UUID) -> dict[str, Any]:
    """Return MTD AI cost summary grouped by operation and model for the organization."""
    period, period_start, period_end = billing_period()
    rows = db.scalars(
        select(AiUsageEvent).where(
            AiUsageEvent.organization_id == org_id,
            AiUsageEvent.created_at >= period_start,
        )
    ).all()
    total_micro = sum(r.estimated_cost_microusd for r in rows)
    total_prompt = sum(r.prompt_tokens for r in rows)
    total_completion = sum(r.completion_tokens for r in rows)
    total_audio_sec = sum(r.audio_seconds for r in rows)

    by_op: dict[str, dict[str, Any]] = {}
    by_model: dict[str, dict[str, Any]] = {}
    for r in rows:
        op = by_op.setdefault(
            r.operation,
            {"events": 0, "tokens": 0, "audio_seconds": 0, "estimated_cost_usd": 0.0},
        )
        op["events"] += 1
        op["tokens"] += r.prompt_tokens + r.completion_tokens
        op["audio_seconds"] += r.audio_seconds
        op["estimated_cost_usd"] = round(
            float(op["estimated_cost_usd"]) + (r.estimated_cost_microusd / 1_000_000.0), 6
        )

        m = by_model.setdefault(
            r.model,
            {"provider": r.provider, "events": 0, "tokens": 0, "estimated_cost_usd": 0.0},
        )
        m["events"] += 1
        m["tokens"] += r.prompt_tokens + r.completion_tokens
        m["estimated_cost_usd"] = round(
            float(m["estimated_cost_usd"]) + (r.estimated_cost_microusd / 1_000_000.0), 6
        )

    budget = float(settings().ai_monthly_budget_usd or 0.0)
    spent_usd = round(total_micro / 1_000_000.0, 6)
    return {
        "period": period,
        "period_start": period_start,
        "period_end": period_end,
        "budget_usd": budget if budget > 0 else None,
        "spent_usd": spent_usd,
        "total_events": len(rows),
        "total_prompt_tokens": total_prompt,
        "total_completion_tokens": total_completion,
        "total_audio_seconds": total_audio_sec,
        "by_operation": by_op,
        "by_model": by_model,
    }
