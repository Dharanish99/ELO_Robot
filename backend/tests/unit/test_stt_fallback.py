"""Unit tests — STT fallback logic."""

from __future__ import annotations

import pytest

from app.audio.models import AudioSegment, TranscriptionResult, VADResult
from app.stt.fallback import FallbackSTT


class _OkSTT:
    is_available = True
    async def transcribe(self, audio):
        return TranscriptionResult(text="hello world", engine="primary")


class _EmptySTT:
    is_available = True
    async def transcribe(self, audio):
        return TranscriptionResult(text="", engine="primary")


class _ErrorSTT:
    is_available = True
    async def transcribe(self, audio):
        return TranscriptionResult(text="", engine="primary", error="model crash")


class _FallbackOK:
    is_available = True
    async def transcribe(self, audio):
        return TranscriptionResult(text="fallback result", engine="whisper")


class _BothFail:
    is_available = False
    async def transcribe(self, audio):
        return TranscriptionResult(text="", engine="error", error="offline")


def _make_audio() -> AudioSegment:
    import numpy as np
    raw = (np.zeros(8000, dtype=np.int16)).tobytes()
    return AudioSegment(raw_bytes=raw)


def _vad_has_speech() -> VADResult:
    return VADResult(has_speech=True)


@pytest.mark.asyncio
async def test_primary_success_no_fallback():
    stt = FallbackSTT(primary=_OkSTT(), fallback=_FallbackOK())
    result = await stt.transcribe(_make_audio(), _vad_has_speech())
    assert result.text == "hello world"
    assert result.fallback_used is False


@pytest.mark.asyncio
async def test_fallback_on_primary_empty():
    stt = FallbackSTT(primary=_EmptySTT(), fallback=_FallbackOK())
    result = await stt.transcribe(_make_audio(), _vad_has_speech())
    assert result.text == "fallback result"
    assert result.fallback_used is True


@pytest.mark.asyncio
async def test_fallback_on_primary_error():
    stt = FallbackSTT(primary=_ErrorSTT(), fallback=_FallbackOK())
    result = await stt.transcribe(_make_audio(), _vad_has_speech())
    assert result.text == "fallback result"
    assert result.fallback_used is True


@pytest.mark.asyncio
async def test_both_fail_returns_error():
    stt = FallbackSTT(primary=_BothFail(), fallback=_BothFail())
    result = await stt.transcribe(_make_audio(), _vad_has_speech())
    assert result.is_empty
    assert result.error is not None


@pytest.mark.asyncio
async def test_primary_unavailable_uses_fallback():
    class _Unavailable:
        is_available = False
        async def transcribe(self, audio):
            return TranscriptionResult(text="", engine="error")

    stt = FallbackSTT(primary=_Unavailable(), fallback=_FallbackOK())
    result = await stt.transcribe(_make_audio(), _vad_has_speech())
    assert result.fallback_used is True
