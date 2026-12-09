"""
ELO AI Backend — Moonshine STT (Primary)
Uses HuggingFace Transformers pipeline with UsefulSensors/moonshine-* models.
Moonshine does not expose per-utterance confidence scores; confidence is always null.
"""

from __future__ import annotations

import io
import tempfile
import time
from typing import Optional

import numpy as np
import soundfile as sf

from app.audio.models import AudioSegment, TranscriptionResult
from app.audio.preprocessing import audio_to_float32_tensor
from app.core.logging_setup import get_logger
from app.core.metrics import metrics

logger = get_logger(__name__)


class MoonshineSTT:
    """
    Moonshine STT adapter using HuggingFace Transformers pipeline.

    Model: UsefulSensors/moonshine-base or moonshine-tiny (configurable).
    Confidence: null (Moonshine does not expose per-utterance confidence).
    """

    def __init__(self, model_id: str, device: str = "cpu") -> None:
        self.model_id = model_id
        self.device = device
        self._pipe = None
        self._loaded = False
        self._load_error: Optional[str] = None

    def load(self) -> None:
        """Load the Moonshine model via transformers pipeline."""
        if self._loaded:
            return

        logger.info(
            "Loading Moonshine STT",
            model=self.model_id,
            device=self.device,
        )

        try:
            from transformers import pipeline  # noqa: PLC0415

            # Determine torch dtype
            torch_dtype = None
            device_arg = self.device
            if self.device == "cuda":
                try:
                    import torch  # noqa: PLC0415
                    if torch.cuda.is_available():
                        torch_dtype = torch.float16
                    else:
                        device_arg = "cpu"
                        logger.warning("CUDA not available, falling back to CPU for Moonshine")
                except ImportError:
                    device_arg = "cpu"

            # Pass dtype to avoid deprecation warning in transformers
            pipeline_kwargs = {}
            if torch_dtype is not None:
                pipeline_kwargs["dtype"] = torch_dtype

            self._pipe = pipeline(
                "automatic-speech-recognition",
                model=self.model_id,
                device=device_arg,
                **pipeline_kwargs,
            )
            self._loaded = True
            logger.info("Moonshine STT loaded successfully", model=self.model_id)

        except Exception as exc:
            self._load_error = str(exc)
            logger.error(
                "Moonshine STT load failed",
                model=self.model_id,
                error=str(exc),
            )
            raise RuntimeError(f"Moonshine initialization failed: {exc}") from exc

    @property
    def is_available(self) -> bool:
        return self._loaded and self._pipe is not None

    async def transcribe(self, audio: AudioSegment) -> TranscriptionResult:
        """
        Transcribe audio using Moonshine.
        Confidence is always null — Moonshine does not provide it.
        """
        if not self.is_available:
            return TranscriptionResult(
                text="",
                engine="moonshine",
                error=self._load_error or "Moonshine not loaded",
            )

        t0 = time.monotonic()
        logger.info("[STT] Moonshine started")

        try:
            # Convert PCM bytes to float32 numpy for the pipeline
            samples = audio_to_float32_tensor(audio)

            if len(samples) == 0:
                logger.warning("[STT] Moonshine failed: Empty audio")
                return TranscriptionResult(
                    text="",
                    engine="moonshine",
                    error="Empty audio after conversion",
                )

            # HuggingFace ASR pipeline accepts:
            # - file path
            # - numpy array with sample_rate in dict
            audio_input = {
                "array": samples,
                "sampling_rate": audio.sample_rate,
            }

            result = self._pipe(audio_input)
            text = result.get("text", "").strip() if result else ""

            latency_ms = (time.monotonic() - t0) * 1000
            metrics().record_latency("stt_moonshine_latency_ms", latency_ms)
            metrics().increment("stt_moonshine_calls")

            logger.info(
                f"[STT] Moonshine completed",
                latency_ms=round(latency_ms, 1),
                text_length=len(text),
            )
            logger.info(f'[STT] transcript="{text}"')

            return TranscriptionResult(
                text=text,
                engine="moonshine",
                fallback_used=False,
                latency_ms=latency_ms,
                confidence=None,  # Moonshine does not provide confidence
                error=None,
            )

        except Exception as exc:
            latency_ms = (time.monotonic() - t0) * 1000
            logger.warning(f"[STT] Moonshine failed: {exc}", error=str(exc))
            metrics().increment("stt_moonshine_errors")
            return TranscriptionResult(
                text="",
                engine="moonshine",
                latency_ms=latency_ms,
                error=str(exc),
            )
