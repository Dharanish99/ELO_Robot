from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
import time
from typing import Iterable

from .contracts import ContractError, TargetState


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _wrap_angle(value: float) -> float:
    return (value + math.pi) % (2.0 * math.pi) - math.pi


@dataclass(frozen=True)
class CameraCalibration:
    focal_x_px: float
    focal_y_px: float
    horizontal_fov_deg: float | None = None
    vertical_fov_deg: float | None = None
    source: str = "calibrated"

    def __post_init__(self) -> None:
        if not math.isfinite(self.focal_x_px) or self.focal_x_px <= 0.0:
            raise ContractError("focal_x_px must be positive and finite")
        if not math.isfinite(self.focal_y_px) or self.focal_y_px <= 0.0:
            raise ContractError("focal_y_px must be positive and finite")
        for name, fov in (("horizontal_fov_deg", self.horizontal_fov_deg),
                          ("vertical_fov_deg", self.vertical_fov_deg)):
            if fov is not None and (not math.isfinite(fov) or not 1.0 <= fov < 179.0):
                raise ContractError(f"{name} must be between 1 and 179 degrees")

    @classmethod
    def from_fov(cls, width: int, height: int, horizontal_deg: float, vertical_deg: float,
                 source: str = "documented_estimate") -> "CameraCalibration":
        if width <= 0 or height <= 0:
            raise ContractError("camera dimensions must be positive")
        fx = (width / 2.0) / math.tan(math.radians(horizontal_deg) / 2.0)
        fy = (height / 2.0) / math.tan(math.radians(vertical_deg) / 2.0)
        return cls(fx, fy, horizontal_deg, vertical_deg, source)


@dataclass(frozen=True)
class RangeCalibration:
    """Physical-person dimensions; omitted values intentionally disable that cue."""

    person_height_m: float | None = None
    shoulder_width_m: float | None = None
    confidence: float = 0.0

    def __post_init__(self) -> None:
        for name in ("person_height_m", "shoulder_width_m"):
            value = getattr(self, name)
            if value is not None and (not math.isfinite(value) or value <= 0.0):
                raise ContractError(f"{name} must be positive and finite")
        if not math.isfinite(self.confidence) or not 0.0 <= self.confidence <= 1.0:
            raise ContractError("range calibration confidence must be between 0 and 1")
        if self.person_height_m is None and self.shoulder_width_m is None and self.confidence != 0.0:
            raise ContractError("calibration confidence must be zero when no dimensions are configured")
        if (self.person_height_m is not None or self.shoulder_width_m is not None) and self.confidence <= 0.0:
            raise ContractError("physical dimensions need a positive measured calibration confidence")


@dataclass(frozen=True)
class RangeEstimate:
    range_m: float
    source: str
    confidence: float


class _TargetEKF:
    """Small constant-velocity EKF for [range, bearing, range velocity, bearing rate]."""

    def __init__(self) -> None:
        self.x = [0.0, 0.0, 0.0, 0.0]
        self.p = [[0.0] * 4 for _ in range(4)]
        for index, value in enumerate((1e6, math.pi * math.pi, 4.0, 4.0)):
            self.p[index][index] = value
        self.last_monotonic: float | None = None
        self.last_range_monotonic: float | None = None
        self.range_source: str | None = None
        self.range_confidence = 0.0
        self.initialized = False

    def _predict_covariance(self, dt: float) -> None:
        f = [[1.0, 0.0, dt, 0.0],
             [0.0, 1.0, 0.0, dt],
             [0.0, 0.0, 1.0, 0.0],
             [0.0, 0.0, 0.0, 1.0]]
        fp = [[sum(f[i][k] * self.p[k][j] for k in range(4)) for j in range(4)] for i in range(4)]
        predicted = [[sum(fp[i][k] * f[j][k] for k in range(4)) for j in range(4)] for i in range(4)]
        q = (0.03 * dt + 1e-5, 0.02 * dt + 1e-5, 0.15 * dt + 1e-5, 0.12 * dt + 1e-5)
        for index in range(4):
            predicted[index][index] += q[index]
        self.p = predicted

    def _update_scalar(self, index: int, measurement: float, variance: float, angular: bool = False) -> None:
        denom = self.p[index][index] + variance
        if not math.isfinite(denom) or denom <= 0.0:
            return
        innovation = _wrap_angle(measurement - self.x[index]) if angular else measurement - self.x[index]
        gain = [self.p[row][index] / denom for row in range(4)]
        old_row = self.p[index][:]
        self.x = [self.x[row] + gain[row] * innovation for row in range(4)]
        if angular:
            self.x[index] = _wrap_angle(self.x[index])
        self.p = [[self.p[row][col] - gain[row] * old_row[col] for col in range(4)] for row in range(4)]
        for row in range(4):
            for col in range(row + 1, 4):
                symmetric = (self.p[row][col] + self.p[col][row]) / 2.0
                self.p[row][col] = self.p[col][row] = symmetric
            self.p[row][row] = max(1e-9, self.p[row][row])

    def update(self, range_m: float | None, range_confidence: float, range_source: str | None,
               bearing_rad: float, monotonic_time: float, yaw_rate_rad_s: float = 0.0) -> None:
        now = float(monotonic_time)
        if not math.isfinite(now):
            raise ContractError("monotonic_time must be finite")
        if not self.initialized:
            self.x[1] = _wrap_angle(bearing_rad)
            self.p[1][1] = 0.02
            if range_m is not None:
                self.x[0] = range_m
                self.p[0][0] = max(0.01, (range_m * (1.0 - range_confidence) * 0.25) ** 2)
                self.last_range_monotonic = now
                self.range_source = range_source
                self.range_confidence = range_confidence
            self.last_monotonic = now
            self.initialized = True
            return

        dt = _clamp(now - (self.last_monotonic if self.last_monotonic is not None else now), 0.0, 0.5)
        self.x[0] += self.x[2] * dt
        self.x[1] = _wrap_angle(self.x[1] + self.x[3] * dt - float(yaw_rate_rad_s) * dt)
        self._predict_covariance(dt)
        self._update_scalar(1, bearing_rad, 0.02, angular=True)
        if range_m is not None:
            variance = max(0.01, (range_m * (1.0 - range_confidence) * 0.25) ** 2)
            self._update_scalar(0, range_m, variance)
            self.last_range_monotonic = now
            self.range_source = range_source
            self.range_confidence = range_confidence
        else:
            self.range_confidence *= math.exp(-dt / 0.75)
        self.x[2] = _clamp(self.x[2], -2.0, 2.0)
        self.x[3] = _clamp(self.x[3], -3.0, 3.0)
        self.last_monotonic = now

    def output(self, timestamp: float, track_id: str, bbox: tuple[float, float, float, float],
               confidence: float, identity_confidence: float) -> TargetState:
        range_is_fresh = (
            self.last_range_monotonic is not None
            and self.last_monotonic is not None
            and self.last_monotonic - self.last_range_monotonic <= 1.0
            and self.range_confidence >= 0.05
        )
        range_value = max(0.0, self.x[0]) if range_is_fresh else None
        range_confidence = _clamp(self.range_confidence, 0.0, 1.0) if range_is_fresh else 0.0
        covariance = tuple(self.p[row][col] for row in range(4) for col in range(4))
        return TargetState(
            timestamp=float(timestamp),
            track_id=str(track_id),
            range_m=range_value,
            bearing_rad=_wrap_angle(self.x[1]),
            range_velocity_mps=self.x[2] if range_is_fresh else 0.0,
            bearing_velocity_rps=self.x[3],
            covariance=covariance,
            bbox=bbox,
            confidence=confidence,
            identity_confidence=identity_confidence,
            range_confidence=range_confidence,
            range_source=self.range_source if range_is_fresh else None,
        )


class MetricTargetModel:
    def __init__(self, camera: CameraCalibration, range_calibration: RangeCalibration,
                 clip_margin_px: float = 20.0) -> None:
        self.camera = camera
        self.range_calibration = range_calibration
        self.clip_margin_px = max(0.0, float(clip_margin_px))
        self.filters: dict[str, _TargetEKF] = {}
        self.personal_calibrations: dict[str, RangeCalibration] = {}
        self._anchors: dict[str, tuple[int, float]] = {}

    def anchor(self, track_id, bbox, frame_size, distance_m, confidence, stationary, unambiguous):
        """Refine personal dimensions only from repeated stationary, aligned observations.

        The caller must establish that one centered visible person is consistent
        with the fresh front echo. This never enables uncommissioned motion.
        """
        key = str(track_id)
        try:
            distance_m = float(distance_m)
            confidence = float(confidence)
        except (TypeError, ValueError):
            self._anchors.pop(key, None)
            return False
        if (not stationary or not unambiguous or not math.isfinite(distance_m)
                or not math.isfinite(confidence) or confidence < 0.8):
            self._anchors.pop(key, None)
            return False
        x, y, w, h = (float(value) for value in bbox)
        if not 0.6 <= distance_m <= 3.0 or abs(x + w / 2 - 0.5) > 0.05 or w <= 0 or h <= 0:
            self._anchors.pop(key, None)
            return False
        count, previous = self._anchors.get(key, (0, distance_m))
        if abs(distance_m - previous) > 0.08:
            count = 0
        self._anchors[key] = (count + 1, distance_m)
        if count < 4:
            return False
        width, height = (int(frame_size[0]), int(frame_size[1]))
        shoulder = distance_m * w * width / self.camera.focal_x_px
        body = distance_m * h * height / self.camera.focal_y_px if y > 0.03 and y + h < 0.97 else None
        if not 0.15 <= shoulder <= 0.9 or (body is not None and not 0.5 <= body <= 2.3):
            self._anchors.pop(key, None)
            return False
        old = self.personal_calibrations.get(key)
        if old:
            shoulder = 0.9 * old.shoulder_width_m + 0.1 * shoulder
            body = (0.9 * old.person_height_m + 0.1 * body
                    if old.person_height_m and body else old.person_height_m or body)
        # This observation-derived calibration helps attention and diagnostics,
        # but remains below the controller's translation-confidence threshold.
        self.personal_calibrations[key] = RangeCalibration(body, shoulder, min(0.49, confidence))
        return True

    def estimate_range(self, bbox: tuple[float, float, float, float],
                       frame_size: tuple[int, int], calibration=None) -> RangeEstimate | None:
        calibration = calibration or self.range_calibration
        width, height = (int(frame_size[0]), int(frame_size[1]))
        if width <= 0 or height <= 0:
            raise ContractError("frame_size must be positive (width, height)")
        x, y, bw, bh = (float(value) for value in bbox)
        if bw <= 0.0 or bh <= 0.0:
            return None
        pixel_width = bw * width
        pixel_height = bh * height
        height_range = None
        height_quality = 0.0
        if calibration.person_height_m is not None:
            top_margin = y * height
            bottom_margin = (1.0 - y - bh) * height
            visibility = min(top_margin, bottom_margin)
            height_quality = _clamp(visibility / max(1.0, self.clip_margin_px), 0.0, 1.0)
            if height_quality > 0.0 and pixel_height > 1.0:
                height_range = self.camera.focal_y_px * calibration.person_height_m / pixel_height

        width_range = None
        if calibration.shoulder_width_m is not None and pixel_width > 1.0:
            width_range = self.camera.focal_x_px * calibration.shoulder_width_m / pixel_width

        if height_range is None and width_range is None:
            return None
        if height_range is not None and width_range is not None:
            if height_quality >= 0.8:
                estimate = height_range
                source = "height"
                quality = calibration.confidence
            else:
                width_weight = 0.65
                height_weight = height_quality * 0.35
                estimate = (width_range * width_weight + height_range * height_weight) / (width_weight + height_weight)
                source = "height_width_blend"
                quality = calibration.confidence * max(0.25, (width_weight + height_weight) / 1.0)
        elif height_range is not None:
            estimate = height_range
            source = "height"
            quality = calibration.confidence * height_quality
        else:
            estimate = width_range
            source = "width"
            quality = calibration.confidence * 0.65
        if not math.isfinite(estimate) or estimate <= 0.0:
            return None
        return RangeEstimate(estimate, source, _clamp(quality, 0.0, 1.0))

    def update(self, track_id: str, bbox: tuple[float, float, float, float],
               frame_size: tuple[int, int], confidence: float, timestamp: float,
               monotonic_time: float | None = None, yaw_rate_rad_s: float = 0.0,
               identity_confidence: float | None = None) -> TargetState:
        width, height = (int(frame_size[0]), int(frame_size[1]))
        x, y, bw, bh = (float(value) for value in bbox)
        normalized = (x, y, bw, bh)
        if x + bw > 1.000001 or y + bh > 1.000001:
            raise ContractError("target bbox must be normalized")
        center_x = x + bw / 2.0
        pixel_offset = (center_x - 0.5) * width
        # Robot coordinates: positive yaw/bearing is left (image x grows right).
        bearing = -math.atan(pixel_offset / self.camera.focal_x_px)
        # A measured global calibration always takes precedence.  A personal
        # ultrasonic anchor is display/attention evidence only, never enough to
        # authorize translation while the measured calibration is absent.
        has_global_range = (
            self.range_calibration.person_height_m is not None
            or self.range_calibration.shoulder_width_m is not None
        )
        personal = self.personal_calibrations.get(str(track_id))
        estimate = self.estimate_range(
            normalized, (width, height), self.range_calibration if has_global_range else personal
        )
        if estimate is not None and not has_global_range and personal is not None:
            estimate = RangeEstimate(estimate.range_m, f"personal_{estimate.source}",
                                     min(0.49, estimate.confidence))
        filt = self.filters.setdefault(str(track_id), _TargetEKF())
        mono = time.monotonic() if monotonic_time is None else float(monotonic_time)
        filt.update(
            estimate.range_m if estimate else None,
            estimate.confidence if estimate else 0.0,
            estimate.source if estimate else None,
            bearing,
            mono,
            yaw_rate_rad_s,
        )
        identity = confidence if identity_confidence is None else identity_confidence
        return filt.output(timestamp, str(track_id), normalized, confidence, identity)

    def discard(self, track_ids: Iterable[str]) -> None:
        keep = {str(item) for item in track_ids}
        self.filters = {key: value for key, value in self.filters.items() if key in keep}
        self.personal_calibrations = {key:value for key,value in self.personal_calibrations.items() if key in keep}
        self._anchors = {key:value for key,value in self._anchors.items() if key in keep}


@dataclass(frozen=True)
class SelectionResult:
    accepted: bool
    track_id: str | None
    reason: str
    pending: bool = False


class TargetSelectionHistory:
    """Resolve a dashboard point against the historical frame it was drawn on."""

    def __init__(self, history_s: float = 3.0, max_frame_skew_s: float = 0.35,
                 pending_s: float = 2.0, max_frames: int = 120) -> None:
        self.history_s = max(0.1, float(history_s))
        self.max_frame_skew_s = max(0.01, float(max_frame_skew_s))
        self.pending_s = max(0.0, float(pending_s))
        self.frames: deque[tuple[float, tuple[TargetState, ...]]] = deque(maxlen=max(1, int(max_frames)))
        self.current_ids: set[str] = set()
        self.selected_id: str | None = None
        self.pending_until: float | None = None

    def record(self, frame_timestamp: float, targets: Iterable[TargetState]) -> None:
        timestamp = float(frame_timestamp)
        states = tuple(targets)
        selected_was_visible = self.selected_id is not None and self.selected_id in self.current_ids
        self.frames.append((timestamp, states))
        self.current_ids = {state.track_id for state in states}
        if self.selected_id is not None and self.selected_id in self.current_ids:
            self.pending_until = None
        elif selected_was_visible and self.pending_s > 0.0:
            # Preserve the selected identity through a short detector/tracker dropout.
            self.pending_until = timestamp + self.pending_s

    @staticmethod
    def _point_distance(x: float, y: float, bbox: tuple[float, float, float, float]) -> float:
        bx, by, width, height = bbox
        nearest_x = _clamp(x, bx, bx + width)
        nearest_y = _clamp(y, by, by + height)
        return math.hypot(x - nearest_x, y - nearest_y)

    def select(self, x: float, y: float, frame_ts: float, tolerance: float,
               now: float | None = None) -> SelectionResult:
        current = time.time() if now is None else float(now)
        try:
            x, y, frame_ts, tolerance = map(float, (x, y, frame_ts, tolerance))
        except (TypeError, ValueError):
            return SelectionResult(False, None, "invalid_numeric_field")
        if not all(math.isfinite(value) for value in (x, y, frame_ts, tolerance)):
            return SelectionResult(False, None, "non_finite_field")
        if not 0.0 <= x <= 1.0 or not 0.0 <= y <= 1.0:
            return SelectionResult(False, None, "point_out_of_bounds")
        if not 0.0 < tolerance <= 0.5:
            return SelectionResult(False, None, "invalid_tolerance")
        age = current - frame_ts
        if age < -0.5 or age > self.history_s:
            return SelectionResult(False, None, "stale_frame")
        candidates = [(abs(ts - frame_ts), states) for ts, states in self.frames]
        if not candidates:
            return SelectionResult(False, None, "no_frame_history")
        skew, states = min(candidates, key=lambda item: item[0])
        if skew > self.max_frame_skew_s:
            return SelectionResult(False, None, "frame_timestamp_not_found")
        matches = []
        for state in states:
            distance = self._point_distance(x, y, state.bbox)
            if distance <= tolerance:
                matches.append((distance, -state.identity_confidence, state.track_id))
        if not matches:
            return SelectionResult(False, None, "no_target_at_point")
        _, _, track_id = min(matches)
        self.selected_id = track_id
        pending = track_id not in self.current_ids
        self.pending_until = current + self.pending_s if pending else None
        return SelectionResult(True, track_id, "selection_pending_reacquisition" if pending else "selected", pending)

    def clear_selection(self) -> None:
        """Forget a dashboard target immediately; do not leave a reacquisition grace window."""
        self.selected_id = None
        self.pending_until = None

    def reconcile(self, now: float | None = None) -> str | None:
        current = time.time() if now is None else float(now)
        if self.selected_id is None:
            return None
        if self.selected_id in self.current_ids:
            self.pending_until = None
            return self.selected_id
        if self.pending_until is not None and current <= self.pending_until:
            return self.selected_id
        self.selected_id = None
        self.pending_until = None
        return None
