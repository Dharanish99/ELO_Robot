"""
ELO AI Backend — Audio Data Models
Canonical types shared across the audio pipeline.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class AudioSegment:
    """Raw audio data in canonical PCM S16LE format."""

    raw_bytes: bytes
    sample_rate: int = 16000
    channels: int = 1
    encoding: str = "pcm_s16le"

    @property
    def duration_ms(self) -> float:
        """Approximate duration in milliseconds."""
        # PCM S16LE: 2 bytes per sample per channel
        bytes_per_sample = 2 * self.channels
        num_samples = len(self.raw_bytes) / bytes_per_sample
        return (num_samples / self.sample_rate) * 1000.0


@dataclass
class VADResult:
    """Result of Silero VAD analysis."""

    has_speech: bool
    speech_segments: list = field(default_factory=list)  # list of (start_ms, end_ms)
    trimmed_audio: Optional[bytes] = None  # trimmed PCM bytes
    duration_ms: float = 0.0
    voiced_duration_ms: float = 0.0
    confidence: Optional[float] = None  # null when not exposed
    rejection_reason: Optional[str] = None


@dataclass
class TranscriptionResult:
    """Result of STT transcription."""

    text: str
    engine: str  # "moonshine", "whisper", "fake", "error"
    fallback_used: bool = False
    latency_ms: float = 0.0
    confidence: Optional[float] = None  # null if not provided by engine
    error: Optional[str] = None

    @property
    def is_empty(self) -> bool:
        return not self.text or not self.text.strip()


@dataclass
class AudioResult:
    """TTS output audio."""

    audio_bytes: bytes
    sample_rate: int = 24000
    format: str = "wav"
    latency_ms: float = 0.0
    error: Optional[str] = None
