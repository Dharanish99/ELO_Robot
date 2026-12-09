"""
ELO AI Backend — STT Protocol / Base
Defines the STTEngine Protocol that all STT adapters must implement.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from app.audio.models import AudioSegment, TranscriptionResult


@runtime_checkable
class STTEngine(Protocol):
    """Protocol for all STT adapters."""

    async def transcribe(self, audio: AudioSegment) -> TranscriptionResult:
        """Transcribe audio to text. Must never raise; errors go in result.error."""
        ...

    @property
    def is_available(self) -> bool:
        """Return True if the engine is loaded and ready."""
        ...
