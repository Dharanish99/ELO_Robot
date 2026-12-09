"""
ELO AI Backend — Audio Preprocessing & Input Amplification
Dedicated signal conditioning module for the Raspberry Pi INMP441 microphone.

Canonical Flow:
Raw PCM16 → float32 [-1.0, 1.0] → DC block → bounded gain multiplier →
adaptive normalization → safe limiter / soft knee saturation → float32 → PCM16.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

import numpy as np

from app.audio.models import AudioSegment
from app.core.logging_setup import get_logger

logger = get_logger(__name__)

# Target default RMS level for fallback normalization
_TARGET_RMS = 0.05
_MIN_RMS = 1e-6
_SILENCE_FLOOR_DBFS = -60.0


@dataclass
class ProcessedAudio:
    """Structured diagnostic metadata for preprocessed audio."""

    pcm_bytes: bytes
    sample_rate: int
    channels: int
    original_rms: float
    processed_rms: float
    original_peak: float
    processed_peak: float
    gain_db_applied: float
    clipped_samples: int
    duration_ms: float

    @property
    def original_rms_dbfs(self) -> float:
        if self.original_rms <= 1e-9:
            return -100.0
        return round(20.0 * math.log10(self.original_rms), 2)

    @property
    def processed_rms_dbfs(self) -> float:
        if self.processed_rms <= 1e-9:
            return -100.0
        return round(20.0 * math.log10(self.processed_rms), 2)

    @property
    def original_peak_dbfs(self) -> float:
        if self.original_peak <= 1e-9:
            return -100.0
        return round(20.0 * math.log10(self.original_peak), 2)

    @property
    def processed_peak_dbfs(self) -> float:
        if self.processed_peak <= 1e-9:
            return -100.0
        return round(20.0 * math.log10(self.processed_peak), 2)


class AudioPreprocessor:
    """
    Floating-point audio preprocessor with input amplification,
    adaptive normalization, DC blocking, and clipping protection.
    """

    def __init__(
        self,
        gain_db: float = 12.0,
        max_gain_db: float = 18.0,
        limiter_ceiling_db: float = -1.0,
        auto_gain: bool = True,
        target_rms_dbfs: float = -24.0,
        auto_gain_max_db: float = 18.0,
        dc_block: bool = True,
        highpass_enabled: bool = False,
    ) -> None:
        self.gain_db = max(0.0, gain_db)
        self.max_gain_db = max(0.0, max_gain_db)
        self.limiter_ceiling_db = min(0.0, limiter_ceiling_db)
        self.auto_gain = auto_gain
        self.target_rms_dbfs = target_rms_dbfs
        self.auto_gain_max_db = max(0.0, auto_gain_max_db)
        self.dc_block = dc_block
        self.highpass_enabled = highpass_enabled

    def process(
        self,
        pcm_bytes: bytes,
        sample_rate: int = 16000,
        channels: int = 1,
    ) -> ProcessedAudio:
        """
        Processes raw PCM S16LE bytes through the conditioning and amplification pipeline.
        Always outputs 1-channel (mono) 16-bit PCM.
        """
        if not pcm_bytes:
            return ProcessedAudio(
                pcm_bytes=b"",
                sample_rate=sample_rate,
                channels=1,
                original_rms=0.0,
                processed_rms=0.0,
                original_peak=0.0,
                processed_peak=0.0,
                gain_db_applied=0.0,
                clipped_samples=0,
                duration_ms=0.0,
            )

        # 1. Convert PCM S16LE to float32 [-1.0, 1.0] (mono)
        samples = pcm_s16le_to_float32(pcm_bytes, channels=channels)
        num_samples = len(samples)
        if num_samples == 0:
            return ProcessedAudio(
                pcm_bytes=b"",
                sample_rate=sample_rate,
                channels=1,
                original_rms=0.0,
                processed_rms=0.0,
                original_peak=0.0,
                processed_peak=0.0,
                gain_db_applied=0.0,
                clipped_samples=0,
                duration_ms=0.0,
            )

        duration_ms = (num_samples / float(sample_rate)) * 1000.0

        # 2. DC offset removal
        if self.dc_block:
            samples = remove_dc_offset(samples)

        # 3. Optional mild high-pass filter (cutoff ~80 Hz for 16kHz audio)
        if self.highpass_enabled and num_samples > 2:
            samples = self._apply_highpass(samples, sample_rate)

        # 4. Measure original metrics
        orig_peak = float(np.max(np.abs(samples))) if num_samples > 0 else 0.0
        orig_rms = float(np.sqrt(np.mean(samples**2))) if num_samples > 0 else 0.0
        orig_rms_dbfs = 20.0 * math.log10(orig_rms) if orig_rms > 1e-9 else -100.0

        # 5. Compute combined gain
        # Start with fixed gain clamped to max_gain_db
        fixed_gain = min(self.gain_db, self.max_gain_db)
        total_gain_db = fixed_gain

        # Adaptive auto-gain:
        # If signal is present (not silence) and below target RMS, add gain up to auto_gain_max_db
        if self.auto_gain and orig_rms_dbfs > _SILENCE_FLOOR_DBFS:
            target_linear = 10.0 ** (self.target_rms_dbfs / 20.0)
            if orig_rms < target_linear:
                needed_gain_db = 20.0 * math.log10(target_linear / max(orig_rms, 1e-9))
                adaptive_gain_db = min(needed_gain_db, self.auto_gain_max_db)
                total_gain_db = fixed_gain + adaptive_gain_db

        # Final safety cap: never exceed max_gain_db
        total_gain_db = max(0.0, min(total_gain_db, self.max_gain_db))
        linear_gain = 10.0 ** (total_gain_db / 20.0)

        # 6. Apply amplification
        amplified = samples * linear_gain

        # 7. Safe Limiter & Soft Saturation
        ceiling_linear = 10.0 ** (self.limiter_ceiling_db / 20.0)  # e.g. -1.0 dBFS = 0.89125
        # Count samples exceeding ceiling before limiting
        clipped_samples = int(np.sum(np.abs(amplified) > ceiling_linear))

        # Soft saturation above knee to prevent harsh clipping
        knee_threshold = ceiling_linear * 0.85
        headroom = ceiling_linear - knee_threshold

        limited = amplified.copy()
        exceed_mask = np.abs(limited) > knee_threshold
        if np.any(exceed_mask):
            excess = (np.abs(limited[exceed_mask]) - knee_threshold) / max(headroom, 1e-6)
            limited[exceed_mask] = np.sign(limited[exceed_mask]) * (
                knee_threshold + headroom * np.tanh(excess)
            )

        # Strict boundary clamp guaranteeing [-1.0, 1.0]
        limited = np.clip(limited, -1.0, 1.0)

        # 8. Measure processed metrics
        proc_peak = float(np.max(np.abs(limited))) if num_samples > 0 else 0.0
        proc_rms = float(np.sqrt(np.mean(limited**2))) if num_samples > 0 else 0.0

        # 9. Convert back to PCM S16LE bytes
        out_pcm = float32_to_pcm_s16le(limited)

        return ProcessedAudio(
            pcm_bytes=out_pcm,
            sample_rate=sample_rate,
            channels=1,
            original_rms=round(orig_rms, 6),
            processed_rms=round(proc_rms, 6),
            original_peak=round(orig_peak, 6),
            processed_peak=round(proc_peak, 6),
            gain_db_applied=round(total_gain_db, 2),
            clipped_samples=clipped_samples,
            duration_ms=round(duration_ms, 2),
        )

    def _apply_highpass(self, samples: np.ndarray, sample_rate: int) -> np.ndarray:
        """First-order IIR highpass filter (cutoff ~80 Hz)."""
        rc = 1.0 / (2.0 * math.pi * 80.0)
        dt = 1.0 / sample_rate
        alpha = rc / (rc + dt)
        filtered = np.empty_like(samples)
        filtered[0] = samples[0]
        for i in range(1, len(samples)):
            filtered[i] = alpha * (filtered[i - 1] + samples[i] - samples[i - 1])
        return filtered


# ─────────────────────────────────────────────────────────────────────────────
# Utility Functions (Preserved for compatibility across the codebase)
# ─────────────────────────────────────────────────────────────────────────────

def pcm_s16le_to_float32(raw_bytes: bytes, channels: int = 1) -> np.ndarray:
    """
    Convert raw PCM S16LE bytes to a float32 numpy array in [-1.0, 1.0].
    Returns mono (channels averaged if stereo input).
    """
    if len(raw_bytes) == 0:
        return np.array([], dtype=np.float32)

    num_samples = len(raw_bytes) // 2  # 2 bytes per S16 sample
    samples = np.frombuffer(raw_bytes[: num_samples * 2], dtype=np.int16).astype(np.float32)
    samples /= 32768.0  # normalize to [-1.0, 1.0]

    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)

    return samples


def float32_to_pcm_s16le(samples: np.ndarray) -> bytes:
    """Convert float32 numpy array back to PCM S16LE bytes."""
    clipped = np.clip(samples, -1.0, 1.0)
    s16 = (clipped * 32767.0).astype(np.int16)
    return s16.tobytes()


def remove_dc_offset(samples: np.ndarray) -> np.ndarray:
    """Remove DC bias (mean offset)."""
    if len(samples) == 0:
        return samples
    return samples - np.mean(samples)


def rms_normalize(samples: np.ndarray, target_rms: float = _TARGET_RMS) -> np.ndarray:
    """Normalize audio RMS level to a target value."""
    if len(samples) == 0:
        return samples
    current_rms = float(np.sqrt(np.mean(samples**2)))
    if current_rms < _MIN_RMS:
        return samples  # silence — do not amplify
    gain = target_rms / current_rms
    normalized = samples * gain
    return np.clip(normalized, -1.0, 1.0)


def normalize_audio(segment: AudioSegment) -> AudioSegment:
    """
    Full normalization pipeline using default AudioPreprocessor settings.
    Returns a new AudioSegment with conditioned and normalized bytes.
    """
    if not segment.raw_bytes:
        return segment

    preprocessor = AudioPreprocessor()
    processed = preprocessor.process(
        segment.raw_bytes,
        sample_rate=segment.sample_rate,
        channels=segment.channels,
    )

    return AudioSegment(
        raw_bytes=processed.pcm_bytes,
        sample_rate=segment.sample_rate,
        channels=1,  # always mono after processing
        encoding="pcm_s16le",
    )


def audio_to_float32_tensor(segment: AudioSegment) -> np.ndarray:
    """
    Convert AudioSegment to a float32 numpy array suitable for VAD/STT model input.
    Assumes mono, 16kHz PCM S16LE input.
    """
    return pcm_s16le_to_float32(segment.raw_bytes, segment.channels)


def slice_audio_bytes(raw_bytes: bytes, start_ms: float, end_ms: float, sample_rate: int) -> bytes:
    """Slice raw PCM S16LE bytes between start_ms and end_ms."""
    bytes_per_ms = (sample_rate * 2) / 1000.0  # 2 bytes per sample
    start_byte = int(start_ms * bytes_per_ms)
    end_byte = int(end_ms * bytes_per_ms)
    # Align to 2-byte boundaries
    start_byte = (start_byte // 2) * 2
    end_byte = (end_byte // 2) * 2
    return raw_bytes[start_byte:end_byte]
