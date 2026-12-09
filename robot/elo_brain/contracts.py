from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any


class ContractError(ValueError):
    """Raised when an internal or external ELO contract is malformed."""


def _finite(name: str, value: float) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ContractError(f"{name} must be finite")
    return result


def _unit_interval(name: str, value: float) -> float:
    result = _finite(name, value)
    if not 0.0 <= result <= 1.0:
        raise ContractError(f"{name} must be between 0 and 1")
    return result


@dataclass(frozen=True)
class TargetState:
    """Metric, timestamped target state in the robot frame.

    `timestamp` is Unix epoch seconds so an API client can return it when it
    selects a person in a camera frame. The estimator keeps monotonic time
    separately for filtering.
    """

    timestamp: float
    track_id: str
    range_m: float | None
    bearing_rad: float
    range_velocity_mps: float
    bearing_velocity_rps: float
    covariance: tuple[float, ...]
    bbox: tuple[float, float, float, float]
    confidence: float
    identity_confidence: float
    range_confidence: float = 0.0
    range_source: str | None = None

    def __post_init__(self) -> None:
        _finite("timestamp", self.timestamp)
        if not str(self.track_id):
            raise ContractError("track_id must not be empty")
        if self.range_m is not None and _finite("range_m", self.range_m) < 0.0:
            raise ContractError("range_m must not be negative")
        _finite("bearing_rad", self.bearing_rad)
        _finite("range_velocity_mps", self.range_velocity_mps)
        _finite("bearing_velocity_rps", self.bearing_velocity_rps)
        if len(self.covariance) != 16:
            raise ContractError("covariance must contain a row-major 4x4 matrix")
        for value in self.covariance:
            _finite("covariance entry", value)
        for index in (0, 5, 10, 15):
            if self.covariance[index] < 0.0:
                raise ContractError("covariance diagonal entries must not be negative")
        if len(self.bbox) != 4:
            raise ContractError("bbox must be normalized (x, y, width, height)")
        x, y, width, height = (_finite("bbox entry", item) for item in self.bbox)
        if width <= 0.0 or height <= 0.0 or x < 0.0 or y < 0.0:
            raise ContractError("bbox must have positive dimensions and non-negative origin")
        if x + width > 1.000001 or y + height > 1.000001:
            raise ContractError("bbox must fit inside normalized frame bounds")
        _unit_interval("confidence", self.confidence)
        _unit_interval("identity_confidence", self.identity_confidence)
        _unit_interval("range_confidence", self.range_confidence)
        if self.range_m is None and self.range_confidence != 0.0:
            raise ContractError("range_confidence must be zero when range_m is unknown")
        if self.range_source is not None and not str(self.range_source).strip():
            raise ContractError("range_source must be non-empty when specified")

    @property
    def range_valid(self) -> bool:
        return self.range_m is not None and self.range_confidence > 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": float(self.timestamp),
            "track_id": str(self.track_id),
            "range_m": self.range_m,
            "bearing_rad": float(self.bearing_rad),
            "range_velocity_mps": float(self.range_velocity_mps),
            "bearing_velocity_rps": float(self.bearing_velocity_rps),
            "covariance": list(self.covariance),
            "bbox": {"x": self.bbox[0], "y": self.bbox[1],
                     "width": self.bbox[2], "height": self.bbox[3]},
            "confidence": self.confidence,
            "identity_confidence": self.identity_confidence,
            "range_confidence": self.range_confidence,
            "range_source": self.range_source,
        }


@dataclass(frozen=True)
class MotionRequest:
    timestamp: float
    ttl_s: float
    linear_mps: float
    angular_rps: float
    source: str
    reason: str

    def __post_init__(self) -> None:
        _finite("timestamp", self.timestamp)
        ttl = _finite("ttl_s", self.ttl_s)
        if not 0.0 < ttl <= 10.0:
            raise ContractError("ttl_s must be greater than zero and at most ten seconds")
        _finite("linear_mps", self.linear_mps)
        _finite("angular_rps", self.angular_rps)
        if not str(self.source).strip() or not str(self.reason).strip():
            raise ContractError("motion source and reason must be non-empty")

    @classmethod
    def stop(cls, timestamp: float, reason: str, source: str = "safety") -> "MotionRequest":
        return cls(timestamp, 0.1, 0.0, 0.0, source, reason)


@dataclass(frozen=True)
class SensorReading:
    distance_m: float | None
    timestamp: float | None
    valid: bool

    def __post_init__(self) -> None:
        if self.timestamp is not None:
            _finite("sensor timestamp", self.timestamp)
        if self.distance_m is not None:
            distance = _finite("sensor distance", self.distance_m)
            if distance < 0.0:
                raise ContractError("sensor distance must not be negative")
        if self.valid and (self.distance_m is None or self.timestamp is None):
            raise ContractError("a valid sensor reading needs distance and timestamp")

    def is_fresh(self, now: float, max_age_s: float = 0.30) -> bool:
        if not self.valid or self.timestamp is None or self.distance_m is None:
            return False
        age = _finite("sensor age", now) - self.timestamp
        return -0.05 <= age <= max_age_s


@dataclass(frozen=True)
class SensorSnapshot:
    front: SensorReading = field(default_factory=lambda: SensorReading(None, None, False))
    left: SensorReading = field(default_factory=lambda: SensorReading(None, None, False))
    right: SensorReading = field(default_factory=lambda: SensorReading(None, None, False))
    timestamp: float | None = None

    def __post_init__(self) -> None:
        if self.timestamp is not None:
            _finite("sensor snapshot timestamp", self.timestamp)

    def get(self, name: str) -> SensorReading:
        if name not in {"front", "left", "right"}:
            raise KeyError(name)
        return getattr(self, name)


@dataclass(frozen=True)
class AffectState:
    timestamp: float
    social: float
    stimulation: float
    confidence: float
    energy: float
    valence: float
    arousal: float
    surprise: float
    frustration: float

    def __post_init__(self) -> None:
        _finite("timestamp", self.timestamp)
        for name in ("social", "stimulation", "confidence", "energy", "arousal", "surprise", "frustration"):
            _unit_interval(name, getattr(self, name))
        valence = _finite("valence", self.valence)
        if not -1.0 <= valence <= 1.0:
            raise ContractError("valence must be between -1 and 1")


@dataclass(frozen=True)
class BehaviourState:
    timestamp: float
    primary: str
    active: tuple[str, ...]
    motion_enabled: bool
    expression_state: str


@dataclass(frozen=True)
class ExpressionRequest:
    source: str
    layer: str
    segment: str
    requested_at: float
    expires_at: float | None = None
    intensity: float = 1.0
    gaze_bearing_rad: float | None = None

    def __post_init__(self) -> None:
        if not self.source.strip() or not self.layer.strip() or not self.segment.strip():
            raise ContractError("expression source, layer and segment must be non-empty")
        _finite("requested_at", self.requested_at)
        if self.expires_at is not None and _finite("expires_at", self.expires_at) <= self.requested_at:
            raise ContractError("expression expiry must be after request time")
        _unit_interval("intensity", self.intensity)
        if self.gaze_bearing_rad is not None:
            _finite("gaze_bearing_rad", self.gaze_bearing_rad)
