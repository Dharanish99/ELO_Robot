from contextlib import aclosing
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from groq import APIConnectionError, AuthenticationError, RateLimitError

from app.audio.models import TranscriptionResult
from app.config import Settings
from app.v2.protocol import ProtocolError
from app.v2.providers import GroqProviders, provider_error
from app.v2.telemetry import Trace
from tests.v2.conftest import MemorySink


@pytest.fixture
async def providers():
    result = GroqProviders(
        Settings(DEV_MODE=True, GROQ_API_KEY="test-key"),
        SimpleNamespace(transcribe_local_v2=AsyncMock()),
    )
    yield result
    await result.close()


async def test_groq_window_wav_and_no_speech(providers):
    call = AsyncMock(
        return_value=SimpleNamespace(
            text="hallucination", segments=[{"text": "hallucination", "no_speech_prob": 0.99}]
        )
    )
    providers.client.audio.transcriptions.create = call
    result = await providers.transcribe(bytes(16000))
    assert result.text == ""
    args = call.call_args.kwargs
    assert args["file"][1][:4] == b"RIFF"
    assert args["model"] == "whisper-large-v3-turbo"
    providers.local_stt.transcribe_local_v2.assert_not_called()


async def test_groq_fallback_and_explicit_failure(providers):
    providers.client.audio.transcriptions.create = AsyncMock(side_effect=RuntimeError("offline"))
    providers.local_stt.transcribe_local_v2.return_value = TranscriptionResult(
        "local speech", "whisper", fallback_used=True
    )
    assert (await providers.transcribe(bytes(640))).fallback_used
    providers.local_stt.transcribe_local_v2.return_value = TranscriptionResult(
        "", "error", error="unavailable"
    )
    with pytest.raises(ProtocolError) as caught:
        await providers.transcribe(bytes(640))
    assert caught.value.code == "STT_FAILED"


async def test_stream_closed_on_early_budget_exit(providers):
    class Stream:
        closed = False

        def __aiter__(self):
            return self

        async def __anext__(self):
            return SimpleNamespace(
                choices=[SimpleNamespace(delta=SimpleNamespace(content="hello"))], x_groq=None
            )

        async def close(self):
            self.closed = True

    stream = Stream()
    providers.client.chat.completions.create = AsyncMock(return_value=stream)
    trace = Trace(MemorySink(), "session", "turn", False)
    async with aclosing(providers.stream([], "model", trace)) as chunks:
        assert await anext(chunks) == "hello"
    assert stream.closed
    assert providers.client.chat.completions.create.call_args.kwargs["stream"] is True


def test_error_classification():
    request = httpx.Request("POST", "https://api.groq.com/test")
    for cls, status, expected in (
        (AuthenticationError, 401, "AUTH"),
        (RateLimitError, 429, "RATE_LIMIT"),
    ):
        error = cls("private detail", response=httpx.Response(status, request=request), body=None)
        assert provider_error("LLM", error).code == "LLM_" + expected
    assert provider_error("STT", TimeoutError()).code == "STT_TIMEOUT"
    assert provider_error("STT", APIConnectionError(request=request)).code == "STT_NETWORK"
