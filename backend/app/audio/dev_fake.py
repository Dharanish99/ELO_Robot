"""
ELO AI Backend — DEV_MODE Fake VAD
Provides deterministic VAD results for offline testing.
NEVER used in production.
"""

from __future__ import annotations

from typing import List, Optional, Tuple

from app.audio.models import AudioSegment, VADResult


class FakeVAD:
    """DEV_MODE only. Returns deterministic VAD results."""

    def __init__(
        self,
        always_speech: bool = True,
        threshold: float = 0.5,
        min_speech_ms: int = 250,
        min_silence_ms: int = 100,
        max_utterance_ms: int = 30000,
    ) -> None:
        self.always_speech = always_speech
        self.threshold = threshold
        self.min_speech_ms = min_speech_ms
        self.min_silence_ms = min_silence_ms
        self.max_utterance_ms = max_utterance_ms
        self._loaded = True

    def load(self) -> None:
        self._loaded = True

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    def analyze(self, segment: AudioSegment) -> VADResult:
        if not segment.raw_bytes or segment.duration_ms < 1:
            return VADResult(
                has_speech=False,
                duration_ms=0.0,
                rejection_reason="Empty audio",
            )

        if not self.always_speech:
            return VADResult(
                has_speech=False,
                duration_ms=segment.duration_ms,
                rejection_reason="DEV_MODE: speech disabled",
            )

        dur = segment.duration_ms
        return VADResult(
            has_speech=True,
            speech_segments=[(0.0, dur)],
            trimmed_audio=segment.raw_bytes,
            duration_ms=dur,
            voiced_duration_ms=dur,
        )
