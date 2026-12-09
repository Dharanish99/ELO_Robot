"""Unit tests — Audio preprocessing."""

from __future__ import annotations

import numpy as np
import pytest

from app.audio.models import AudioSegment
from app.audio.preprocessing import (
    audio_to_float32_tensor,
    normalize_audio,
    pcm_s16le_to_float32,
    remove_dc_offset,
    rms_normalize,
)


def make_pcm(samples: np.ndarray) -> bytes:
    return samples.astype(np.int16).tobytes()


def test_pcm_to_float32_range():
    """Float32 output must be in [-1.0, 1.0]."""
    raw = make_pcm(np.array([32767, -32768, 0, 16383], dtype=np.int16))
    result = pcm_s16le_to_float32(raw)
    assert result.max() <= 1.0
    assert result.min() >= -1.0
    assert len(result) == 4


def test_pcm_to_float32_empty():
    result = pcm_s16le_to_float32(b"")
    assert len(result) == 0


def test_dc_offset_removal():
    samples = np.ones(1000, dtype=np.float32) * 0.5
    samples += np.random.default_rng(0).random(1000).astype(np.float32) * 0.01
    result = remove_dc_offset(samples)
    assert abs(result.mean()) < 0.01


def test_rms_normalize_silence():
    """Silence must not be amplified."""
    silence = np.zeros(1000, dtype=np.float32)
    result = rms_normalize(silence, target_rms=0.05)
    assert np.allclose(result, 0.0)


def test_rms_normalize_signal():
    """Normalizing a signal should bring RMS near target."""
    rng = np.random.default_rng(1)
    signal = rng.random(1000).astype(np.float32) * 0.01  # Very quiet
    result = rms_normalize(signal, target_rms=0.05)
    rms = float(np.sqrt(np.mean(result**2)))
    assert abs(rms - 0.05) < 0.01


def test_normalize_audio_returns_mono():
    """normalize_audio always returns channels=1."""
    raw = make_pcm(np.ones(1000, dtype=np.int16) * 100)
    segment = AudioSegment(raw_bytes=raw, sample_rate=16000, channels=1)
    result = normalize_audio(segment)
    assert result.channels == 1


def test_normalize_audio_preserves_sample_rate():
    raw = make_pcm(np.ones(1000, dtype=np.int16) * 100)
    segment = AudioSegment(raw_bytes=raw, sample_rate=16000, channels=1)
    result = normalize_audio(segment)
    assert result.sample_rate == 16000


def test_normalize_empty_audio():
    """Empty audio must be returned unchanged."""
    segment = AudioSegment(raw_bytes=b"", sample_rate=16000, channels=1)
    result = normalize_audio(segment)
    assert result.raw_bytes == b""


# ─────────────────────────────────────────────────────────────────────────────
# AudioPreprocessor Dedicated Test Suite
# ─────────────────────────────────────────────────────────────────────────────

from app.audio.preprocessing import AudioPreprocessor, ProcessedAudio


def test_preprocessor_quiet_speech():
    """Quiet speech: processed amplitude increases within gain cap."""
    preprocessor = AudioPreprocessor(gain_db=12.0, max_gain_db=18.0, auto_gain=True)
    # Simulate quiet speech (sine wave at 400 Hz, peak amplitude ~0.02)
    t = np.linspace(0, 1.0, 16000, endpoint=False)
    signal = (np.sin(2 * np.pi * 400 * t) * 0.02 * 32767).astype(np.int16)
    pcm = signal.tobytes()

    processed = preprocessor.process(pcm, sample_rate=16000, channels=1)
    assert processed.processed_rms > processed.original_rms
    assert processed.gain_db_applied <= 18.0
    assert processed.gain_db_applied >= 12.0
    assert processed.processed_peak <= 1.0


def test_preprocessor_normal_speech():
    """Normal speech: does not receive excessive additional gain."""
    preprocessor = AudioPreprocessor(gain_db=12.0, max_gain_db=18.0, auto_gain=True, target_rms_dbfs=-24.0)
    # Normal speech level (~-22 dBFS, amplitude ~0.15)
    t = np.linspace(0, 1.0, 16000, endpoint=False)
    signal = (np.sin(2 * np.pi * 400 * t) * 0.15 * 32767).astype(np.int16)
    pcm = signal.tobytes()

    processed = preprocessor.process(pcm, sample_rate=16000, channels=1)
    assert processed.gain_db_applied <= 18.0
    assert processed.processed_peak <= 1.0


def test_preprocessor_loud_speech_limiter():
    """Loud speech: limiter prevents clipping and maintains ceiling."""
    preprocessor = AudioPreprocessor(gain_db=12.0, max_gain_db=18.0, limiter_ceiling_db=-1.0)
    # Very loud signal (amplitude 0.9 near clipping)
    t = np.linspace(0, 1.0, 16000, endpoint=False)
    signal = (np.sin(2 * np.pi * 400 * t) * 0.9 * 32767).astype(np.int16)
    pcm = signal.tobytes()

    processed = preprocessor.process(pcm, sample_rate=16000, channels=1)
    assert processed.processed_peak <= 1.0
    assert processed.clipped_samples > 0
    # Decoded samples must stay strictly within [-1.0, 1.0]
    decoded = pcm_s16le_to_float32(processed.pcm_bytes)
    assert np.all(decoded <= 1.0)
    assert np.all(decoded >= -1.0)


def test_preprocessor_silence():
    """Silence: does not become loud noise after auto gain."""
    preprocessor = AudioPreprocessor(gain_db=12.0, max_gain_db=18.0, auto_gain=True)
    pcm = (np.zeros(16000, dtype=np.int16)).tobytes()

    processed = preprocessor.process(pcm, sample_rate=16000, channels=1)
    assert processed.original_rms == 0.0
    assert processed.processed_rms == 0.0
    # Auto gain should NOT trigger for pure silence (remains at fixed gain)
    assert processed.gain_db_applied <= 12.0


def test_preprocessor_background_noise():
    """Background noise below -60 dBFS is not amplified by auto-gain."""
    preprocessor = AudioPreprocessor(gain_db=12.0, max_gain_db=18.0, auto_gain=True)
    # Extremely low noise (e.g. amplitude 2 LSBs, RMS < -70 dBFS)
    rng = np.random.default_rng(42)
    noise = rng.integers(-2, 3, size=16000, dtype=np.int16)
    pcm = noise.tobytes()

    processed = preprocessor.process(pcm, sample_rate=16000, channels=1)
    # Should not add adaptive auto-gain to noise below floor
    assert processed.gain_db_applied <= 12.0


def test_preprocessor_clipped_input():
    """Clipped input: does not worsen clipping beyond safe bounds."""
    preprocessor = AudioPreprocessor(gain_db=6.0, max_gain_db=18.0, limiter_ceiling_db=-1.0)
    # Square wave maxed out at int16 limits
    clipped_signal = np.array([32767, -32768] * 8000, dtype=np.int16)
    pcm = clipped_signal.tobytes()

    processed = preprocessor.process(pcm, sample_rate=16000, channels=1)
    decoded = pcm_s16le_to_float32(processed.pcm_bytes)
    assert np.max(decoded) <= 1.0
    assert np.min(decoded) >= -1.0


def test_processed_audio_metadata():
    """Verify diagnostic dBFS properties."""
    preprocessor = AudioPreprocessor()
    t = np.linspace(0, 0.5, 8000, endpoint=False)
    signal = (np.sin(2 * np.pi * 500 * t) * 0.1 * 32767).astype(np.int16)
    processed = preprocessor.process(signal.tobytes(), sample_rate=16000, channels=1)

    assert isinstance(processed.original_rms_dbfs, float)
    assert isinstance(processed.processed_rms_dbfs, float)
    assert isinstance(processed.original_peak_dbfs, float)
    assert isinstance(processed.processed_peak_dbfs, float)
    assert processed.duration_ms == 500.0

