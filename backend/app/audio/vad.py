"""
ELO AI Backend — Silero VAD
Voice Activity Detection using Silero VAD via PyTorch Hub.
"""

from __future__ import annotations

import time
from typing import List, Optional, Tuple

import numpy as np
import torch

from app.audio.models import AudioSegment, VADResult
from app.audio.preprocessing import audio_to_float32_tensor, slice_audio_bytes
from app.core.logging_setup import get_logger
from app.core.metrics import metrics

logger = get_logger(__name__)

# ─────────────────────────────────────────────────────────────────────────────

class SileroVAD:
    """
    Silero VAD wrapper.
    Loads model from PyTorch Hub (snakers4/silero-vad).
    """

    def __init__(
        self,
        threshold: float = 0.5,
        min_speech_ms: int = 250,
        min_silence_ms: int = 100,
        max_utterance_ms: int = 30000,
    ) -> None:
        self.threshold = threshold
        self.min_speech_ms = min_speech_ms
        self.min_silence_ms = min_silence_ms
        self.max_utterance_ms = max_utterance_ms
        self._model: Optional[torch.nn.Module] = None
        self._get_speech_timestamps = None
        self._loaded = False

    def load(self) -> None:
        """Load Silero VAD model from PyTorch Hub."""
        if self._loaded:
            return

        logger.info("Loading Silero VAD model from PyTorch Hub...")
        torch.set_num_threads(1)

        try:
            model, utils = torch.hub.load(
                repo_or_dir="snakers4/silero-vad",
                model="silero_vad",
                force_reload=False,
                trust_repo=True,
            )
            (get_speech_timestamps, *_) = utils
            self._model = model
            self._get_speech_timestamps = get_speech_timestamps
            self._loaded = True
            logger.info("Silero VAD loaded successfully")
        except Exception as exc:
            logger.error("Failed to load Silero VAD", error=str(exc))
            raise RuntimeError(f"Silero VAD initialization failed: {exc}") from exc

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    def analyze(self, segment: AudioSegment) -> VADResult:
        """
        Run VAD on the audio segment.
        Returns VADResult with speech flags and trimmed audio.
        """
        if not self._loaded or self._model is None:
            return VADResult(
                has_speech=False,
                rejection_reason="VAD model not loaded",
            )

        t0 = time.monotonic()

        # Validate duration
        duration_ms = segment.duration_ms
        if duration_ms < 1:
            return VADResult(
                has_speech=False,
                duration_ms=duration_ms,
                rejection_reason="Audio too short",
            )

        if duration_ms > self.max_utterance_ms:
            logger.warning(
                "Audio exceeds max utterance duration, truncating",
                duration_ms=duration_ms,
                max_ms=self.max_utterance_ms,
            )
            # Truncate to max
            max_bytes = int((self.max_utterance_ms / 1000.0) * segment.sample_rate * 2)
            max_bytes = (max_bytes // 2) * 2
            segment = AudioSegment(
                raw_bytes=segment.raw_bytes[:max_bytes],
                sample_rate=segment.sample_rate,
                channels=segment.channels,
                encoding=segment.encoding,
            )
            duration_ms = segment.duration_ms

        # Convert to float32 tensor
        try:
            samples = audio_to_float32_tensor(segment)
            wav_tensor = torch.from_numpy(samples).float()
        except Exception as exc:
            logger.error("Audio conversion failed in VAD", error=str(exc))
            return VADResult(
                has_speech=False,
                rejection_reason=f"Audio conversion error: {exc}",
            )

        # Run Silero VAD
        try:
            speech_timestamps = self._get_speech_timestamps(
                wav_tensor,
                self._model,
                sampling_rate=segment.sample_rate,
                threshold=self.threshold,
                min_speech_duration_ms=self.min_speech_ms,
                min_silence_duration_ms=self.min_silence_ms,
                return_seconds=False,  # get sample indices
            )
        except Exception as exc:
            logger.error("Silero VAD inference failed", error=str(exc))
            return VADResult(
                has_speech=False,
                rejection_reason=f"VAD inference error: {exc}",
            )

        latency_ms = (time.monotonic() - t0) * 1000
        metrics().record_latency("vad_latency_ms", latency_ms)

        if not speech_timestamps:
            logger.info(
                "[VAD] speech_detected=False voiced_duration_ms=0",
                speech_detected=False,
                voiced_duration_ms=0.0,
                reason="No speech detected by VAD",
            )
            return VADResult(
                has_speech=False,
                duration_ms=duration_ms,
                voiced_duration_ms=0.0,
                confidence=None,
                rejection_reason="No speech detected by VAD",
            )

        # Convert sample indices to ms
        sr = segment.sample_rate
        segments_ms: List[Tuple[float, float]] = [
            (ts["start"] / sr * 1000, ts["end"] / sr * 1000)
            for ts in speech_timestamps
        ]

        # Check total speech duration
        total_speech_ms = sum(end - start for start, end in segments_ms)
        if total_speech_ms < self.min_speech_ms:
            logger.info(
                f"[VAD] speech_detected=False voiced_duration_ms={round(total_speech_ms, 1)}",
                speech_detected=False,
                voiced_duration_ms=round(total_speech_ms, 1),
                reason="Below minimum speech duration",
            )
            return VADResult(
                has_speech=False,
                duration_ms=duration_ms,
                voiced_duration_ms=round(total_speech_ms, 1),
                speech_segments=segments_ms,
                confidence=None,
                rejection_reason=f"Total speech {total_speech_ms:.0f}ms below minimum {self.min_speech_ms}ms",
            )

        # Build trimmed audio: from first speech start to last speech end
        first_start_ms = segments_ms[0][0]
        last_end_ms = segments_ms[-1][1]
        trimmed = slice_audio_bytes(
            segment.raw_bytes,
            first_start_ms,
            last_end_ms,
            segment.sample_rate,
        )

        logger.info(
            f"[VAD] speech_detected=True voiced_duration_ms={round(total_speech_ms, 1)}",
            speech_detected=True,
            voiced_duration_ms=round(total_speech_ms, 1),
            num_segments=len(segments_ms),
            vad_latency_ms=round(latency_ms, 1),
        )

        return VADResult(
            has_speech=True,
            speech_segments=segments_ms,
            trimmed_audio=trimmed,
            duration_ms=duration_ms,
            voiced_duration_ms=round(total_speech_ms, 1),
            confidence=None,
        )
