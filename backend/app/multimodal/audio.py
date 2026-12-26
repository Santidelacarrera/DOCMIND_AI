"""Audio validation, speech-to-text, text-to-speech adapters, and zero-retention guards."""

from __future__ import annotations

import io
import math
import struct
import wave
from dataclasses import dataclass
from typing import Protocol

import httpx
from fastapi import HTTPException

from app.antivirus import antivirus
from app.core import settings

ALLOWED_AUDIO_MIME_PREFIXES = frozenset(
    {
        "audio/wav",
        "audio/x-wav",
        "audio/wave",
        "audio/mpeg",
        "audio/mp3",
        "audio/ogg",
        "audio/webm",
        "video/webm",
        "audio/mp4",
        "audio/x-m4a",
        "application/octet-stream",
    }
)


@dataclass(frozen=True)
class TranscriptResult:
    transcript: str
    language: str
    duration_seconds: int
    provider: str
    model: str


@dataclass(frozen=True)
class SynthesisResult:
    audio_bytes: bytes
    media_type: str
    duration_seconds: int
    provider: str
    model: str


class AudioAdapter(Protocol):
    name: str
    stt_model: str
    tts_model: str

    def transcribe(self, audio_bytes: bytes, *, filename: str, language: str) -> TranscriptResult: ...

    def synthesize(self, text: str, *, voice: str) -> SynthesisResult: ...


def detect_audio_format(data: bytes) -> str | None:
    """Validate audio container via magic bytes rather than trusting extension or Content-Type."""
    if len(data) < 8:
        return None
    if data[:4] == b"RIFF" and len(data) >= 12 and data[8:12] == b"WAVE":
        return "wav"
    if data[:3] == b"ID3" or (data[0] == 0xFF and (data[1] & 0xE0) == 0xE0):
        return "mp3"
    if data[:4] == b"OggS":
        return "ogg"
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return "webm"
    if len(data) >= 12 and data[4:8] == b"ftyp":
        return "m4a"
    return None


def _wav_duration_seconds(data: bytes) -> int | None:
    try:
        with wave.open(io.BytesIO(data), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            if rate > 0:
                return max(1, math.ceil(frames / rate))
    except Exception:
        return None
    return None


def validate_audio_upload(
    data: bytes,
    *,
    content_type: str | None,
    declared_duration_seconds: int | None = None,
) -> tuple[str, int]:
    """Enforce magic bytes, size cap, and duration cap; return (container_format, duration_s)."""
    cfg = settings()
    if not data:
        raise HTTPException(422, "EMPTY_AUDIO")
    if len(data) > cfg.audio_max_upload_bytes:
        raise HTTPException(413, "AUDIO_TOO_LARGE")

    norm_ct = (content_type or "").split(";")[0].strip().lower()
    if norm_ct and norm_ct not in ALLOWED_AUDIO_MIME_PREFIXES:
        raise HTTPException(415, "UNSUPPORTED_AUDIO_TYPE")

    container = detect_audio_format(data)
    if container is None:
        raise HTTPException(415, "INVALID_AUDIO_SIGNATURE")

    duration = _wav_duration_seconds(data) if container == "wav" else None
    if duration is None:
        duration = max(1, declared_duration_seconds or max(1, len(data) // 16_000))
    if declared_duration_seconds is not None and declared_duration_seconds > cfg.audio_max_duration_seconds:
        raise HTTPException(422, "AUDIO_DURATION_EXCEEDED")
    if duration > cfg.audio_max_duration_seconds:
        raise HTTPException(422, "AUDIO_DURATION_EXCEEDED")
    return container, int(duration)


def screen_audio_upload(
    data: bytes,
    *,
    content_type: str | None,
    declared_duration_seconds: int | None = None,
) -> tuple[str, int]:
    """Every audio upload goes through here: signature, size, type and duration limits, then antivirus.

    Shared by the transcription endpoint and voice commands so both accept exactly the same audio.
    The bytes stay in memory; nothing is written to disk or storage."""
    container, duration = validate_audio_upload(
        data, content_type=content_type, declared_duration_seconds=declared_duration_seconds
    )
    try:
        antivirus().scan(data)
    except RuntimeError as exc:
        raise HTTPException(503 if str(exc) == "ANTIVIRUS_UNAVAILABLE" else 422, str(exc)) from None
    return container, duration


def _build_wav_pcm(duration_seconds: int = 1, sample_rate: int = 8000) -> bytes:
    """Generate a valid minimal mono 16-bit PCM WAV waveform without external dependencies."""
    num_frames = max(sample_rate // 2, min(duration_seconds, 10) * sample_rate // 4)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(num_frames):
            amp = int(2200 * math.sin(2.0 * math.pi * 440.0 * i / sample_rate))
            frames.extend(struct.pack("<h", amp))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


class MockAudioAdapter:
    """Deterministic offline STT/TTS adapter for local testing and sandbox environments."""

    name = "mock"
    stt_model = "mock"
    tts_model = "mock"

    def transcribe(self, audio_bytes: bytes, *, filename: str, language: str) -> TranscriptResult:
        container = detect_audio_format(audio_bytes) or "wav"
        dur = _wav_duration_seconds(audio_bytes) or max(1, len(audio_bytes) // 16_000)
        # Allow deterministic transcript embedding after custom WAV chunk hint or default prompt
        hint = ""
        marker = b"TEXT:"
        if marker in audio_bytes:
            tail = audio_bytes.split(marker, 1)[1][:300]
            hint = tail.decode("utf-8", errors="ignore").strip("\x00 \r\n")
        transcript = hint or (
            f"Consulta de voz procesada ({container}, {dur}s) sobre los documentos disponibles."
        )
        return TranscriptResult(
            transcript=transcript,
            language=language or "es-CL",
            duration_seconds=int(dur),
            provider=self.name,
            model=self.stt_model,
        )

    def synthesize(self, text: str, *, voice: str) -> SynthesisResult:
        words = max(1, len(text.split()))
        dur = max(1, min(settings().audio_max_duration_seconds, math.ceil(words / 2.5)))
        return SynthesisResult(
            audio_bytes=_build_wav_pcm(dur),
            media_type="audio/wav",
            duration_seconds=dur,
            provider=self.name,
            model=self.tts_model,
        )


class OpenAIAudioAdapter:
    """OpenAI Whisper/TTS HTTP adapter; fails closed when OPENAI_API_KEY is unset."""

    name = "openai"
    stt_model = "whisper-1"
    tts_model = "tts-1"

    def transcribe(self, audio_bytes: bytes, *, filename: str, language: str) -> TranscriptResult:
        cfg = settings()
        if not cfg.openai_api_key:
            raise HTTPException(503, "AUDIO_PROVIDER_UNAVAILABLE")
        lang_code = (language or "es").split("-")[0]
        base = (cfg.embedding_base_url or "https://api.openai.com/v1").rstrip("/")
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(
                f"{base}/audio/transcriptions",
                headers={"Authorization": f"Bearer {cfg.openai_api_key}"},
                files={"file": (filename or "audio.wav", audio_bytes, "audio/wav")},
                data={"model": self.stt_model, "language": lang_code},
            )
        if resp.status_code >= 400:
            raise HTTPException(502, "AUDIO_TRANSCRIPTION_FAILED")
        text = str(resp.json().get("text") or "").strip()
        dur = _wav_duration_seconds(audio_bytes) or max(1, len(audio_bytes) // 16_000)
        return TranscriptResult(
            transcript=text,
            language=language or "es-CL",
            duration_seconds=int(dur),
            provider=self.name,
            model=self.stt_model,
        )

    def synthesize(self, text: str, *, voice: str) -> SynthesisResult:
        cfg = settings()
        if not cfg.openai_api_key:
            raise HTTPException(503, "AUDIO_PROVIDER_UNAVAILABLE")
        base = (cfg.embedding_base_url or "https://api.openai.com/v1").rstrip("/")
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(
                f"{base}/audio/speech",
                headers={"Authorization": f"Bearer {cfg.openai_api_key}"},
                json={"model": self.tts_model, "input": text[:4096], "voice": voice or "alloy", "response_format": "wav"},
            )
        if resp.status_code >= 400:
            raise HTTPException(502, "AUDIO_SYNTHESIS_FAILED")
        dur = max(1, math.ceil(max(1, len(text.split())) / 2.5))
        return SynthesisResult(
            audio_bytes=resp.content,
            media_type="audio/wav",
            duration_seconds=dur,
            provider=self.name,
            model=self.tts_model,
        )


def get_audio_adapter() -> AudioAdapter:
    provider = (settings().audio_provider or "mock").strip().lower()
    if provider == "openai":
        return OpenAIAudioAdapter()
    return MockAudioAdapter()
