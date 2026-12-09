"""
ELO AI Backend — DEV_MODE Fake STT
Returns deterministic transcription for testing.
NEVER used in production.
"""

from __future__ import annotations

import time

from app.audio.models import AudioSegment, TranscriptionResult

_FAKE_TRANSCRIPTS = [
    "What is the biggest animal in the world?",
    "Can you tell me a joke?",
    "I like dinosaurs a lot.",
    "What do robots dream about?",
    "How do fish breathe underwater?",
]
_idx = 0


class FakeSTT:
    """DEV_MODE only. Returns rotating deterministic transcripts."""

    def __init__(self, transcript: str = "") -> None:
        self._transcript = transcript
        self._call_count = 0

    @property
    def is_available(self) -> bool:
        return True

    async def transcribe(self, audio: AudioSegment) -> TranscriptionResult:
        global _idx
        self._call_count += 1
        text = self._transcript or _FAKE_TRANSCRIPTS[_idx % len(_FAKE_TRANSCRIPTS)]
        _idx += 1
        return TranscriptionResult(
            text=text,
            engine="fake",
            fallback_used=False,
            latency_ms=5.0,
            confidence=None,
        )
