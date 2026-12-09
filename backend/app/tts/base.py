"""
ELO AI Backend — TTS Protocol / Base
"""

from __future__ import annotations

from typing import Optional, Protocol, runtime_checkable

from app.audio.models import AudioResult


@runtime_checkable
class TTSEngine(Protocol):
    """Protocol for all TTS adapters."""

    async def synthesize(
        self,
        text: str,
        voice: Optional[str] = None,
    ) -> AudioResult:
        """Synthesize text to audio. Must never raise; errors go in result.error."""
        ...

    @property
    def is_available(self) -> bool:
        ...
