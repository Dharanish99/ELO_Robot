"""
ELO AI Backend — DEV_MODE Fake TTS
Returns a minimal valid WAV file (1 second of silence) for testing.
NEVER used in production.
"""

from __future__ import annotations

import io
import struct
from typing import Optional

import numpy as np
import soundfile as sf

from app.audio.models import AudioResult

FAKE_SAMPLE_RATE = 24000


def _make_silence_wav(duration_seconds: float = 0.5) -> bytes:
    """Generate a WAV file containing silence."""
    num_samples = int(FAKE_SAMPLE_RATE * duration_seconds)
    samples = np.zeros(num_samples, dtype=np.float32)
    buf = io.BytesIO()
    sf.write(buf, samples, FAKE_SAMPLE_RATE, format="WAV", subtype="PCM_16")
    return buf.getvalue()


_SILENCE_WAV = _make_silence_wav()


class FakeTTS:
    """DEV_MODE only. Returns a short silence WAV."""

    @property
    def is_available(self) -> bool:
        return True

    async def synthesize(
        self,
        text: str,
        voice: Optional[str] = None,
    ) -> AudioResult:
        return AudioResult(
            audio_bytes=_SILENCE_WAV,
            sample_rate=FAKE_SAMPLE_RATE,
            format="wav",
            latency_ms=2.0,
        )
