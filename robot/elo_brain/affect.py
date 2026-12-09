from __future__ import annotations

from dataclasses import asdict
import math
import time

from .contracts import AffectState


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


class AffectEngine:
    """Local deterministic drive/affect state with bounded event updates."""

    EVENT_DELTAS = {
        "person_visible": {"social": 0.015, "stimulation": 0.008},
        "conversation": {"social": 0.08, "confidence": 0.025},
        "follow_success": {"confidence": 0.06, "social": 0.02},
        "goal_reached": {"confidence": 0.07, "stimulation": 0.025},
        "novelty": {"stimulation": 0.08, "surprise": 0.12},
        "sudden_sound": {"stimulation": 0.10, "surprise": 0.35},
        "obstacle": {"stimulation": 0.035, "frustration": 0.035, "surprise": 0.12},
        "failure": {"frustration": 0.12, "confidence": -0.04},
        "ignored": {"social": -0.02},
    }

    def __init__(self, initial: dict[str, float] | None = None, cadence_hz: float = 20.0) -> None:
        self.cadence_hz = max(1.0, float(cadence_hz))
        self.drives = {"social": 0.35, "stimulation": 0.25, "confidence": 0.55, "energy": 0.8}
        if initial:
            for key in self.drives:
                if key in initial and math.isfinite(float(initial[key])):
                    self.drives[key] = _clamp(float(initial[key]))
        self.valence = 0.0
        self.arousal = 0.2
        self.surprise = 0.0
        self.frustration = 0.0
        self.activity = 0.0
        self.last_step: float | None = None
        self.last_event_at: float | None = None
        self._state = self._compose(time.time())

    def event(self, name: str, intensity: float = 1.0, now: float | None = None) -> None:
        timestamp = time.monotonic() if now is None else float(now)
        magnitude = _clamp(float(intensity))
        deltas = self.EVENT_DELTAS.get(str(name))
        if deltas is None:
            return
        for key, amount in deltas.items():
            if key in self.drives:
                self.drives[key] = _clamp(self.drives[key] + amount * magnitude)
            elif key in {"surprise", "frustration"}:
                setattr(self, key, _clamp(getattr(self, key) + amount * magnitude))
        if name in {"conversation", "follow_success", "goal_reached", "person_visible"}:
            self.activity = _clamp(self.activity + 0.08 * magnitude)
        self.last_event_at = timestamp

    def step(self, dt: float | None = None, now: float | None = None,
             moving: bool = False, resting: bool = False) -> AffectState:
        timestamp = time.monotonic() if now is None else float(now)
        if dt is None:
            dt = (1.0 / self.cadence_hz) if self.last_step is None else timestamp - self.last_step
        step_s = max(0.0, min(float(dt), 0.25))
        self.last_step = timestamp
        self.drives["social"] = _clamp(self.drives["social"] - 0.00020 * step_s)
        self.drives["stimulation"] = _clamp(self.drives["stimulation"] - 0.00035 * step_s)
        self.drives["confidence"] = _clamp(self.drives["confidence"] - 0.00005 * step_s)
        if resting:
            self.drives["energy"] = _clamp(self.drives["energy"] + 0.0015 * step_s)
            self.activity = _clamp(self.activity - 0.4 * step_s)
        elif moving:
            self.drives["energy"] = _clamp(self.drives["energy"] - 0.0008 * step_s)
            self.activity = _clamp(self.activity + 0.35 * step_s)
        else:
            self.activity = _clamp(self.activity - 0.12 * step_s)
            self.drives["energy"] = _clamp(self.drives["energy"] - 0.0001 * step_s)
        self.surprise = _clamp(self.surprise * math.exp(-step_s / 0.6))
        self.frustration = _clamp(self.frustration * math.exp(-step_s / 60.0))
        self.valence = _clamp(
            0.55 * self.drives["social"] + 0.65 * self.drives["confidence"]
            - 0.75 * self.frustration - 0.55,
            -1.0,
            1.0,
        )
        self.arousal = _clamp(0.55 * self.drives["stimulation"] + 0.35 * self.activity + 0.45 * self.surprise)
        self._state = self._compose(time.time())
        return self._state

    def _compose(self, timestamp: float) -> AffectState:
        return AffectState(
            timestamp=timestamp,
            social=self.drives["social"],
            stimulation=self.drives["stimulation"],
            confidence=self.drives["confidence"],
            energy=self.drives["energy"],
            valence=self.valence,
            arousal=self.arousal,
            surprise=self.surprise,
            frustration=self.frustration,
        )

    def snapshot(self) -> AffectState:
        return self._state

    def export_state(self) -> dict[str, float]:
        return {name: float(value) for name, value in self.drives.items()}
