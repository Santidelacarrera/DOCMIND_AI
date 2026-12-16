"""Tests for multimodal voice (STT/TTS), chat attachments, audio safety, cost metering and isolation."""

from __future__ import annotations

import base64
import io
import json
import struct
import wave

import pytest
from pydantic import SecretStr
from starlette.websockets import WebSocketDisconnect

from app.core import settings


def _make_wav_bytes(seconds: int = 1, hint_text: str = "") -> bytes:
    buf = io.BytesIO()
    rate = 8000
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(struct.pack("<h", 0) * (rate * max(1, seconds)))
    raw = buf.getvalue()
    if hint_text:
        raw += b"TEXT:" + hint_text.encode("utf-8")
    return raw


def test_voice_transcribe_validates_signature_zero_retention_and_budgets(client, register, monkeypatch):
    acc = register("voice-user")
    wav_ok = _make_wav_bytes(1, hint_text="Cual es el IVA total de este mes?")

    res = client.post(
        f"/api/v1/assistant/voice/transcribe?organization_id={acc.org}",
        files={"file": ("consulta.wav", wav_ok, "audio/wav")},
        data={"language": "es-CL"},
        headers=acc.headers,
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["transcript"] == "Cual es el IVA total de este mes?"
    assert body["audio_retained"] is False
    assert body["editable"] is True
    assert body["provider"] == "mock"

    # Reject disguised non-audio binary even with audio/wav Content-Type
    bad = client.post(
        f"/api/v1/assistant/voice/transcribe?organization_id={acc.org}",
        files={"file": ("fake.wav", b"NOT_AN_AUDIO_FILE_MZ", "audio/wav")},
        headers=acc.headers,
    )
    assert bad.status_code == 415
    assert bad.json()["detail"] == "INVALID_AUDIO_SIGNATURE"

    # Reject audio exceeding max duration limit
    monkeypatch.setattr(settings(), "audio_max_duration_seconds", 2)
    too_long = client.post(
        f"/api/v1/assistant/voice/transcribe?organization_id={acc.org}",
        files={"file": ("long.wav", _make_wav_bytes(4), "audio/wav")},
        headers=acc.headers,
    )
    assert too_long.status_code == 422
    assert too_long.json()["detail"] == "AUDIO_DURATION_EXCEEDED"


def test_voice_synthesize_grounded_turn_and_cross_tenant_isolation(client, register, monkeypatch):
    monkeypatch.setattr(
        settings(),
        "conversation_encryption_key",
        SecretStr("test-conversation-secret-0123456789"),
    )
    a = register("tts-a")
    b = register("tts-b")

    conv = client.post(
        f"/api/v1/conversations?organization_id={a.org}",
        json={},
        headers=a.headers,
    )
    assert conv.status_code == 201
    conv_id = conv.json()["id"]

    tts_res = client.post(
        f"/api/v1/assistant/voice/synthesize?organization_id={a.org}",
        json={"text": "Resumen confirmado por el documento.", "voice": "alloy"},
        headers=a.headers,
    )
    assert tts_res.status_code == 200
    assert tts_res.headers["content-type"] == "audio/wav"
    assert tts_res.content[:4] == b"RIFF"

    # Tenant B cannot synthesize against Tenant A's conversation
    cross = client.post(
        f"/api/v1/assistant/voice/synthesize?organization_id={b.org}",
        json={"conversation_id": conv_id, "turn_seq": 2},
        headers=b.headers,
    )
    assert cross.status_code in (403, 404)

    # Realtime voice feature flag defaults to false and reports honest config
    rt = client.get(f"/api/v1/assistant/realtime/config?organization_id={a.org}", headers=a.headers)
    assert rt.status_code == 200
    assert rt.json()["enabled"] is False
    assert rt.json()["audio_retention_enabled"] is False

    # Cost usage accounts for audio operations when pricing is configured
    monkeypatch.setattr(
        settings(),
        "ai_pricing_json",
        json.dumps({"mock": {"audio_per_min_usd": 60.0}}),
    )
    monkeypatch.setattr(settings(), "ai_monthly_budget_usd", 0.5)
    paid = client.post(
        f"/api/v1/assistant/voice/synthesize?organization_id={a.org}",
        json={"text": "Segundo turno de voz"},
        headers=a.headers,
    )
    assert paid.status_code == 200
    over = client.post(
        f"/api/v1/assistant/voice/synthesize?organization_id={a.org}",
        json={"text": "Excede presupuesto"},
        headers=a.headers,
    )
    assert over.status_code == 402


def test_chat_attachment_uses_security_pipeline_and_openai_fail_closed(client, register, monkeypatch):
    from PIL import Image

    acc = register("attach-org")
    proj = acc.project("Adjuntos Chat")

    img_buf = io.BytesIO()
    Image.new("RGB", (8, 8), color=(240, 240, 240)).save(img_buf, format="PNG")
    res = client.post(
        f"/api/v1/assistant/attachments?organization_id={acc.org}&project_id={proj}",
        files={"file": ("boleta.png", img_buf.getvalue(), "image/png")},
        headers=acc.headers,
    )
    assert res.status_code == 202, res.text
    assert res.json()["document_id"]

    # Reject disguised executable attached in chat
    bad = client.post(
        f"/api/v1/assistant/attachments?organization_id={acc.org}&project_id={proj}",
        files={"file": ("malware.png", b"MZ\x90\x00evil", "image/png")},
        headers=acc.headers,
    )
    assert bad.status_code in (415, 422)

    # OpenAI audio provider fails closed when no API key is configured
    monkeypatch.setattr(settings(), "audio_provider", "openai")
    monkeypatch.setattr(settings(), "openai_api_key", None)
    no_key = client.post(
        f"/api/v1/assistant/voice/synthesize?organization_id={acc.org}",
        json={"text": "Prueba sin llave"},
        headers=acc.headers,
    )
    assert no_key.status_code == 503
    assert no_key.json()["detail"] == "AUDIO_PROVIDER_UNAVAILABLE"


def test_realtime_voice_websocket_flag_interrupt_concurrency_and_grounding(
    client, register, monkeypatch
):
    from qdrant_client import QdrantClient

    from app import vector_index
    from app.ingestion.embeddings import HashingEmbedder
    from app.ingestion.pipeline import IngestionPipeline
    from app.ingestion.vectorstore import QdrantStore
    from app.multimodal import audio

    acc = register("ws-org")
    outsider = register("ws-outsider")

    # 1. Closed when feature flag is off
    monkeypatch.setattr(settings(), "feature_realtime_voice_enabled", False)
    with pytest.raises(WebSocketDisconnect) as exc_off, client.websocket_connect(
        f"/api/v1/assistant/voice/realtime?organization_id={acc.org}",
        headers=acc.headers,
    ):
        pass
    assert exc_off.value.code == 4403

    # 2. Cross-tenant caller rejected when enabled
    monkeypatch.setattr(settings(), "feature_realtime_voice_enabled", True)
    with pytest.raises(WebSocketDisconnect) as exc_cross, client.websocket_connect(
        f"/api/v1/assistant/voice/realtime?organization_id={acc.org}",
        headers=outsider.headers,
    ):
        pass
    assert exc_cross.value.code == 4403

    # 3. Full bidirectional turn with audio_chunk -> commit -> grounded transcript + answer + audio + metrics
    q_client = QdrantClient(":memory:")
    store = QdrantStore(q_client, "ws_test")
    pipeline = IngestionPipeline(store, HashingEmbedder(256))
    monkeypatch.setattr(settings(), "qdrant_url", "http://in-memory")
    monkeypatch.setattr(vector_index, "get_store", lambda: store)
    monkeypatch.setattr(vector_index, "get_pipeline", lambda: pipeline)
    monkeypatch.setattr(settings(), "voice_realtime_max_concurrent_sessions", 1)

    wav = _make_wav_bytes(1)
    monkeypatch.setattr(
        audio.MockAudioAdapter,
        "transcribe",
        lambda self, audio_bytes, *, filename, language: audio.TranscriptResult(
            transcript="Pregunta sin documento alguno?",
            language=language,
            duration_seconds=1,
            provider="mock",
            model="mock-stt-v1",
        ),
    )

    with client.websocket_connect(
        f"/api/v1/assistant/voice/realtime?organization_id={acc.org}",
        headers=acc.headers,
    ) as ws:
        ready = ws.receive_json()
        assert ready["type"] == "ready"
        assert ready["audio_retention_enabled"] is False

        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"

        # Exceeding max concurrent sessions (1) is rejected with 4429
        with pytest.raises(WebSocketDisconnect) as exc_cap, client.websocket_connect(
            f"/api/v1/assistant/voice/realtime?organization_id={acc.org}",
            headers=acc.headers,
        ):
            pass
        assert exc_cap.value.code == 4429

        # Interrupt clears buffer
        ws.send_json({"type": "audio_chunk", "data_b64": base64.b64encode(wav).decode("ascii")})
        ws.send_json({"type": "interrupt"})
        assert ws.receive_json()["type"] == "interrupted"

        # Commit valid chunk emits transcript, grounded abstention answer, TTS audio and latency metrics
        ws.send_json({"type": "audio_chunk", "data_b64": base64.b64encode(wav).decode("ascii")})
        ws.send_json({"type": "commit", "content_type": "audio/wav", "synthesize": True})
        ev1 = ws.receive_json()
        ev2 = ws.receive_json()
        ev3 = ws.receive_json()
        ev4 = ws.receive_json()
        assert ev1["type"] == "transcript" and ev1["audio_retained"] is False
        assert ev2["type"] == "answer" and ev2["abstained"] is True
        assert ev3["type"] == "audio" and ev3["media_type"] == "audio/wav"
        assert ev4["type"] == "metrics" and ev4["first_response_ms"] >= 0


def test_audio_fixture_sanity():
    assert len(_make_wav_bytes(1)) > 44
