from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np


@dataclass(frozen=True)
class EgoGateDecision:
    suppress: bool
    correlation: float
    reason: str


class EgoSpeechGate:
    """Synthetic/reference-based self-speaker gate; this is not acoustic echo cancellation."""

    def __init__(self, speaker_direction_rad: float = 0.0, beamwidth_rad: float = 0.40,
                 correlation_threshold: float = 0.72, max_lag_samples: int = 128) -> None:
        self.speaker_direction_rad = float(speaker_direction_rad)
        self.beamwidth_rad = abs(float(beamwidth_rad))
        self.correlation_threshold = float(correlation_threshold)
        self.max_lag_samples = max(0, int(max_lag_samples))
        if not math.isfinite(self.speaker_direction_rad) or not 0.0 <= self.correlation_threshold <= 1.0:
            raise ValueError("speaker direction and correlation threshold must be finite and bounded")

    def evaluate(self, microphone, playback_reference, source_bearing_rad: float | None,
                 source_confidence: float = 1.0) -> EgoGateDecision:
        mic = np.asarray(microphone, dtype=np.float64).reshape(-1)
        ref = np.asarray(playback_reference, dtype=np.float64).reshape(-1)
        if mic.size != ref.size or mic.size < 16:
            raise ValueError("microphone and reference must have equal length of at least 16 samples")
        if not np.all(np.isfinite(mic)) or not np.all(np.isfinite(ref)):
            raise ValueError("audio samples must be finite")
        if source_bearing_rad is None or float(source_confidence) < 0.5:
            return EgoGateDecision(False, 0.0, "bearing_unavailable")
        bearing = float(source_bearing_rad)
        if not math.isfinite(bearing):
            raise ValueError("source bearing must be finite")
        mic = mic - mic.mean()
        ref = ref - ref.mean()
        if np.linalg.norm(mic) < 1e-9 or np.linalg.norm(ref) < 1e-9:
            return EgoGateDecision(False, 0.0, "silence")
        correlation = np.correlate(mic, ref, mode="full")
        center = len(ref) - 1
        low = max(0, center - self.max_lag_samples)
        high = min(len(correlation), center + self.max_lag_samples + 1)
        peak = float(np.max(np.abs(correlation[low:high])))
        normalized = peak / max(float(np.linalg.norm(mic) * np.linalg.norm(ref)), 1e-12)
        angle_error = (bearing - self.speaker_direction_rad + math.pi) % (2.0 * math.pi) - math.pi
        if normalized >= self.correlation_threshold and abs(angle_error) <= self.beamwidth_rad:
            return EgoGateDecision(True, min(1.0, normalized), "playback_correlated_in_speaker_direction")
        return EgoGateDecision(False, min(1.0, normalized), "independent_or_off_axis_source")
