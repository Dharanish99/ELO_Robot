"""
ELO AI Backend — faster-whisper STT (Fallback)
Uses the faster-whisper library for reliable fallback transcription.
"""

from __future__ import annotations

import io
import tempfile
import time
from pathlib import Path
from typing import Optional

import numpy as np
import soundfile as sf

from app.audio.models import AudioSegment, TranscriptionResult
from app.audio.preprocessing import audio_to_float32_tensor
from app.core.logging_setup import get_logger
from app.core.metrics import metrics

logger = get_logger(__name__)


class WhisperSTT:
    """
    faster-whisper STT adapter.
    Used as fallback when Moonshine fails or produces empty output.

    Confidence: derived from avg(1 - no_speech_prob) across segments.
    """

    def __init__(self, model_size: str = "small.en", device: str = "cpu", compute_type: str | None = None) -> None:
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self._model = None
        self._loaded = False
        self._load_error: Optional[str] = None

    def load(self) -> None:
        """Load faster-whisper model."""
        if self._loaded:
            return

        logger.info(
            "Loading faster-whisper STT (fallback)",
            model=self.model_size,
            device=self.device,
        )

        try:
            from faster_whisper import WhisperModel  # noqa: PLC0415

            compute_type = self.compute_type or ("float16" if self.device == "cuda" else "int8")

            # Validate device availability
            actual_device = self.device
            if self.device == "cuda":
                try:
                    import torch  # noqa: PLC0415
                    if not torch.cuda.is_available():
                        actual_device = "cpu"
                        compute_type = "int8"
                        logger.warning("CUDA not available, loading Whisper on CPU")
                except ImportError:
                    actual_device = "cpu"
                    compute_type = "int8"

            self._model = WhisperModel(
                self.model_size,
                device=actual_device,
                compute_type=compute_type,
            )
            self._loaded = True
            logger.info(
                "faster-whisper loaded",
                model=self.model_size,
                device=actual_device,
            )

        except Exception as exc:
            self._load_error = str(exc)
            logger.error(
                "faster-whisper load failed",
                model=self.model_size,
                error=str(exc),
            )
            raise RuntimeError(f"faster-whisper initialization failed: {exc}") from exc

    @property
    def is_available(self) -> bool:
        return self._loaded and self._model is not None

    async def transcribe(self, audio: AudioSegment) -> TranscriptionResult:
        """
        Transcribe audio using faster-whisper.
        Confidence derived from no_speech_prob of segments.
        """
        if not self.is_available:
            return TranscriptionResult(
                text="",
                engine="whisper",
                error=self._load_error or "Whisper not loaded",
            )

        t0 = time.monotonic()
        logger.info("[STT] Whisper fallback started")

        try:
            samples = audio_to_float32_tensor(audio)

            if len(samples) == 0:
                logger.warning("[STT] Whisper fallback failed: Empty audio")
                return TranscriptionResult(
                    text="",
                    engine="whisper",
                    error="Empty audio",
                )

            # faster-whisper accepts numpy float32 array directly
            segments_gen, info = self._model.transcribe(
                samples,
                beam_size=5,
                language="en",
                vad_filter=False,  # VAD already done upstream
            )

            # Materialize the generator to get all segments
            segments = list(segments_gen)

            texts = []
            no_speech_probs = []

            for seg in segments:
                if seg.text and seg.text.strip():
                    texts.append(seg.text.strip())
                no_speech_probs.append(seg.no_speech_prob)

            full_text = " ".join(texts).strip()

            # Confidence: inverse of average no_speech_prob
            confidence: Optional[float] = None
            if no_speech_probs:
                avg_no_speech = sum(no_speech_probs) / len(no_speech_probs)
                confidence = round(1.0 - avg_no_speech, 4)

            latency_ms = (time.monotonic() - t0) * 1000
            metrics().record_latency("stt_whisper_latency_ms", latency_ms)
            metrics().increment("stt_whisper_calls")

            logger.info(
                f"[STT] Whisper completed",
                latency_ms=round(latency_ms, 1),
                text_length=len(full_text),
                segments=len(segments),
                confidence=confidence,
            )
            logger.info(f'[STT] transcript="{full_text}"')

            return TranscriptionResult(
                text=full_text,
                engine="whisper",
                fallback_used=True,
                latency_ms=latency_ms,
                confidence=confidence,
                error=None,
            )

        except Exception as exc:
            latency_ms = (time.monotonic() - t0) * 1000
            logger.error(f"[STT] Whisper failed: {exc}", error=str(exc))
            metrics().increment("stt_whisper_errors")
            return TranscriptionResult(
                text="",
                engine="whisper",
                fallback_used=True,
                latency_ms=latency_ms,
                error=str(exc),
            )
