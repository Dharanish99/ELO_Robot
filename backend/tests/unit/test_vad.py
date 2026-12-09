"""Unit tests — VAD decision logic (no real model required)."""

from __future__ import annotations

import numpy as np
import pytest

from app.audio.models import AudioSegment, VADResult


def make_pcm_audio(duration_ms: int = 500, amplitude: float = 0.0) -> AudioSegment:
    """Generate a PCM audio segment."""
    num_samples = int(16000 * duration_ms / 1000)
    if amplitude > 0:
        rng = np.random.default_rng(42)
        samples = (rng.random(num_samples) * 32767 * amplitude).astype(np.int16)
    else:
        samples = np.zeros(num_samples, dtype=np.int16)
    return AudioSegment(raw_bytes=samples.tobytes(), sample_rate=16000, channels=1)


def make_fake_vad_result(has_speech: bool, trimmed: bytes = None) -> VADResult:
    return VADResult(
        has_speech=has_speech,
        speech_segments=[(100, 400)] if has_speech else [],
        trimmed_audio=trimmed,
        duration_ms=500.0,
        rejection_reason=None if has_speech else "No speech detected by VAD",
    )


class TestAudioSegmentDuration:
    """Test AudioSegment duration calculation."""

    def test_duration_500ms(self):
        seg = make_pcm_audio(500)
        assert abs(seg.duration_ms - 500.0) < 5.0

    def test_duration_1000ms(self):
        seg = make_pcm_audio(1000)
        assert abs(seg.duration_ms - 1000.0) < 10.0

    def test_duration_empty(self):
        seg = AudioSegment(raw_bytes=b"", sample_rate=16000, channels=1)
        assert seg.duration_ms == 0.0


class TestVADResultModel:
    """Test VADResult model behavior."""

    def test_no_speech_result(self):
        result = make_fake_vad_result(has_speech=False)
        assert result.has_speech is False
        assert result.trimmed_audio is None
        assert "No speech" in result.rejection_reason

    def test_speech_result(self):
        raw = make_pcm_audio(400, amplitude=0.3).raw_bytes
        result = make_fake_vad_result(has_speech=True, trimmed=raw)
        assert result.has_speech is True
        assert result.trimmed_audio is not None
        assert len(result.speech_segments) == 1

    def test_speech_segment_format(self):
        result = make_fake_vad_result(has_speech=True)
        seg = result.speech_segments[0]
        assert len(seg) == 2
        start, end = seg
        assert start < end


class TestVADUnloaded:
    """Test VAD behavior when not loaded."""

    def test_unloaded_vad_returns_no_speech(self):
        from app.audio.vad import SileroVAD
        vad = SileroVAD()
        # Don't call vad.load()
        audio = make_pcm_audio(500, amplitude=0.5)
        result = vad.analyze(audio)
        assert result.has_speech is False
        assert "not loaded" in result.rejection_reason.lower()

    def test_unloaded_vad_is_not_loaded(self):
        from app.audio.vad import SileroVAD
        vad = SileroVAD()
        assert vad.is_loaded is False


class TestVADConfiguration:
    """Test VAD configuration parameters."""

    def test_vad_default_threshold(self):
        from app.audio.vad import SileroVAD
        vad = SileroVAD()
        assert vad.threshold == 0.5

    def test_vad_custom_threshold(self):
        from app.audio.vad import SileroVAD
        vad = SileroVAD(threshold=0.7)
        assert vad.threshold == 0.7

    def test_vad_empty_audio(self):
        from app.audio.vad import SileroVAD
        vad = SileroVAD()
        audio = AudioSegment(raw_bytes=b"", sample_rate=16000, channels=1)
        # Should not crash, returns no_speech
        result = vad.analyze(audio)
        assert result.has_speech is False
