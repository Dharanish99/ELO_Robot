"""
ELO AI Backend — FallbackSTT
Wraps primary (Moonshine) + fallback (Whisper) with automatic escalation.
"""

from __future__ import annotations

from app.audio.models import AudioSegment, TranscriptionResult
from app.audio.vad import VADResult
from app.core.logging_setup import get_logger
from app.core.metrics import metrics
from app.stt.base import STTEngine

logger = get_logger(__name__)


class FallbackSTT:
    """
    Orchestrates primary STT (Moonshine) with automatic fallback to Whisper.

    Fallback triggers:
    - Primary raises exception
    - Primary returns error
    - Primary returns empty text when VAD detected speech
    """

    def __init__(self, primary: STTEngine, fallback: STTEngine) -> None:
        self.primary = primary
        self.fallback = fallback

    async def transcribe(
        self,
        audio: AudioSegment,
        vad_result: VADResult | None = None,
    ) -> TranscriptionResult:
        """
        Attempt primary STT first; fall back to secondary if needed.
        """
        # ── Try primary ───────────────────────────────────────────────────────
        if not self.primary.is_available:
            logger.warning("Primary STT unavailable, using fallback directly")
            return await self._use_fallback(audio, reason="primary_unavailable")

        result = await self.primary.transcribe(audio)

        # ── Check if fallback is needed ───────────────────────────────────────
        needs_fallback = False
        fallback_reason = ""

        if result.error:
            needs_fallback = True
            fallback_reason = f"primary_error: {result.error}"
        elif result.is_empty:
            # Empty transcript when we know there was speech
            if vad_result is None or vad_result.has_speech:
                needs_fallback = True
                fallback_reason = "primary_empty_with_speech"

        if not needs_fallback:
            return result

        # ── Use fallback ──────────────────────────────────────────────────────
        logger.info(
            "Activating STT fallback",
            reason=fallback_reason,
            primary_engine=result.engine,
        )
        metrics().increment("stt_fallback_activations")

        return await self._use_fallback(audio, reason=fallback_reason)

    async def _use_fallback(
        self,
        audio: AudioSegment,
        reason: str,
    ) -> TranscriptionResult:
        if not self.fallback.is_available:
            logger.error("Both primary and fallback STT are unavailable")
            return TranscriptionResult(
                text="",
                engine="error",
                fallback_used=True,
                error=f"Both STT engines unavailable. Fallback reason: {reason}",
            )

        result = await self.fallback.transcribe(audio)
        result.fallback_used = True
        return result

    @property
    def is_available(self) -> bool:
        return self.primary.is_available or self.fallback.is_available
