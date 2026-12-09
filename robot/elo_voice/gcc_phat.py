from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np


@dataclass(frozen=True)
class DOAEstimate:
    delay_samples: float
    delay_seconds: float
    bearing_rad: float | None
    confidence: float
    channel_order_verified: bool


def gcc_phat(channel_left, channel_right, sample_rate_hz: int, microphone_spacing_m: float,
             channel_order_verified: bool = False, sound_speed_mps: float = 343.0) -> DOAEstimate:
    """Estimate inter-channel delay; withhold signed bearing until wiring order is verified."""
    left = np.asarray(channel_left, dtype=np.float64).reshape(-1)
    right = np.asarray(channel_right, dtype=np.float64).reshape(-1)
    if left.size != right.size or left.size < 8:
        raise ValueError("stereo channels must have equal length of at least 8 samples")
    if sample_rate_hz <= 0 or microphone_spacing_m <= 0 or sound_speed_mps <= 0:
        raise ValueError("sample rate, microphone spacing and sound speed must be positive")
    left = left - np.mean(left)
    right = right - np.mean(right)
    n = left.size + right.size
    nfft = 1 << max(1, (2 * n - 1).bit_length())
    cross = np.fft.rfft(left, nfft) * np.conj(np.fft.rfft(right, nfft))
    cross /= np.maximum(np.abs(cross), 1e-12)
    correlation = np.fft.irfft(cross, nfft)
    max_lag = min(int(math.ceil(microphone_spacing_m / sound_speed_mps * sample_rate_hz)), n - 1)
    correlation = np.concatenate((correlation[-max_lag:], correlation[:max_lag + 1]))
    lags = np.arange(-max_lag, max_lag + 1, dtype=np.float64)
    peak_index = int(np.argmax(np.abs(correlation)))
    peak = float(abs(correlation[peak_index]))
    delay_samples = float(lags[peak_index])
    background = float(np.mean(np.abs(correlation)))
    confidence = max(0.0, min(1.0, peak / max(peak + 4.0 * background, 1e-12)))
    delay_seconds = delay_samples / float(sample_rate_hz)
    bearing = None
    if channel_order_verified:
        sine = max(-1.0, min(1.0, delay_seconds * sound_speed_mps / microphone_spacing_m))
        bearing = math.asin(sine)
    return DOAEstimate(delay_samples, delay_seconds, bearing, confidence, channel_order_verified)


def delay_and_sum(channel_left, channel_right, delay_samples: float):
    """Two-channel integer-delay sum for offline experiments; no hardware routing implied."""
    left = np.asarray(channel_left, dtype=np.float64).reshape(-1)
    right = np.asarray(channel_right, dtype=np.float64).reshape(-1)
    if left.size != right.size:
        raise ValueError("stereo channels must have equal length")
    shift = int(round(float(delay_samples)))
    aligned = np.zeros_like(right)
    if shift > 0:
        aligned[shift:] = right[:-shift]
    elif shift < 0:
        aligned[:shift] = right[-shift:]
    else:
        aligned[:] = right
    return (left + aligned) * 0.5
