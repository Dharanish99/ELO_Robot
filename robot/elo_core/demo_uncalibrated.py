"""Explicitly opt-in, bounded direct-Pi demo following.

This module is intentionally not used by the normal V2 motion path.  It is
created only when ``elo_core.main --demo-uncalibrated`` is supplied and keeps
all commands local to the Pi motor HAL.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
import threading
import time

from elo_brain.contracts import SensorSnapshot, TargetState


@dataclass(frozen=True)
class DemoLimits:
    max_motor_percent: float = 25.0
    max_ramp_percent_per_s: float = 15.0
    desired_bbox_height_ratio: float = 0.42
    bbox_height_deadband_ratio: float = 0.05
    bbox_height_stop_ratio: float = 0.60
    frame_max_age_s: float = 0.30
    command_watchdog_s: float = 0.20
    obstacle_margin_m: float = 0.35
    max_continuous_drive_s: float = 60.0
    turn_deadband_ratio: float = 0.08
    max_turn_percent: float = 10.0


@dataclass(frozen=True)
class DemoDriveResult:
    left_percent: float
    right_percent: float
    reason: str
    active: bool
    target_height_ratio: float | None
    frame_age_s: float | None
    minimum_sensor_m: float | None
    drive_elapsed_s: float | None


class UncalibratedDemoFollower:
    """A direct-Pi demo controller with a short, local safety envelope.

    It never claims metric distance from the camera: body bounding-box height
    is used only as an in-frame follow cue.  Every call writes a JSONL record
    before returning so the recording can be reviewed afterwards.
    """

    def __init__(self, motors, log_directory: str | Path, limits: DemoLimits = DemoLimits()):
        self.motors = motors
        self.limits = limits
        self._lock = threading.RLock()
        self._armed_target_id: str | None = None
        self._latched_reason: str | None = "awaiting_target_selection"
        self._last_left = 0.0
        self._last_right = 0.0
        self._last_update_mono: float | None = None
        self._last_command_mono: float | None = None
        self._motor_active = False
        self._driving_since_mono: float | None = None
        directory = Path(log_directory)
        directory.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
        self.log_path = directory / f"uncalibrated_demo_{stamp}.jsonl"
        self._log = self.log_path.open("a", encoding="utf-8", buffering=1)
        self._watchdog_stop = threading.Event()
        self._watchdog_thread = threading.Thread(
            target=self._watchdog_loop, name="elo-demo-watchdog", daemon=True
        )
        self._watchdog_thread.start()

    def arm(self, target_id: str) -> None:
        """Start a new bounded session after an explicit UI target selection."""
        with self._lock:
            self._armed_target_id = str(target_id)
            self._latched_reason = None
            self._last_left = self._last_right = 0.0
            self._last_update_mono = None
            self._last_command_mono = time.monotonic()
            self._motor_active = False
            self._driving_since_mono = None
            self._record("armed", 0.0, 0.0, None, None, None, None)

    def stop(self, reason: str, *, latch: bool = True) -> DemoDriveResult:
        with self._lock:
            if latch:
                self._latched_reason = str(reason)
            return self._hard_stop(str(reason), None, None, None)

    def close(self) -> None:
        self._watchdog_stop.set()
        try:
            self.stop("demo_shutdown")
        finally:
            if self._watchdog_thread.is_alive():
                self._watchdog_thread.join(timeout=0.5)
            with self._lock:
                try:
                    self._log.close()
                except Exception:
                    pass

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "active": self._latched_reason is None and self._armed_target_id is not None,
                "armedTargetId": self._armed_target_id,
                "latchedReason": self._latched_reason,
                "maxMotorPercent": self.limits.max_motor_percent,
                "bboxHeightStopRatio": self.limits.bbox_height_stop_ratio,
                "obstacleMarginCm": self.limits.obstacle_margin_m * 100.0,
                "maxContinuousDriveSeconds": self.limits.max_continuous_drive_s,
                "logPath": str(self.log_path),
            }

    def step(self, target: TargetState | None, sensors: SensorSnapshot,
             now_wall: float | None = None, now_mono: float | None = None) -> DemoDriveResult:
        """Evaluate live target/sensor state and emit one bounded motor command."""
        wall = time.time() if now_wall is None else float(now_wall)
        mono = time.monotonic() if now_mono is None else float(now_mono)
        with self._lock:
            self._last_command_mono = mono
            if self._latched_reason is not None:
                return self._hard_stop(self._latched_reason, None, None, None)
            if target is None:
                return self._hard_stop("target_missing_or_tracker_lost", None, None, None)
            if str(target.track_id) != self._armed_target_id:
                return self._hard_stop("selected_target_changed", None, None, None)

            frame_age_s = wall - float(target.timestamp)
            if frame_age_s < -0.05 or frame_age_s > self.limits.frame_max_age_s:
                return self._hard_stop("frame_stale", None, frame_age_s, None)

            target_height_ratio = float(target.bbox[3])
            if not math.isfinite(target_height_ratio) or target_height_ratio <= 0.0:
                return self._hard_stop("target_geometry_invalid", None, frame_age_s, None)
            if target_height_ratio >= self.limits.bbox_height_stop_ratio:
                return self._hard_stop("target_too_close", target_height_ratio, frame_age_s, None)

            minimum_sensor_m = self._minimum_sensor_distance(sensors, wall)
            if minimum_sensor_m is None:
                return self._hard_stop("sensor_missing_or_stale", target_height_ratio, frame_age_s, None)
            if minimum_sensor_m <= self.limits.obstacle_margin_m:
                return self._hard_stop("obstacle_within_margin", target_height_ratio, frame_age_s, minimum_sensor_m)

            desired_left, desired_right = self._desired_command(target)
            if desired_left == 0.0 and desired_right == 0.0:
                return self._hard_stop("target_distance_hold", target_height_ratio, frame_age_s, minimum_sensor_m)

            if self._driving_since_mono is None:
                self._driving_since_mono = mono
            drive_elapsed_s = max(0.0, mono - self._driving_since_mono)
            if drive_elapsed_s >= self.limits.max_continuous_drive_s:
                self._latched_reason = "continuous_drive_time_limit"
                return self._hard_stop(self._latched_reason, target_height_ratio, frame_age_s, minimum_sensor_m)

            left, right = self._ramp(desired_left, desired_right, mono)
            try:
                self.motors.acquire()
                writer = getattr(self.motors, "set_calibrated", None)
                if writer is None:
                    writer = self.motors.set
                writer(left, right)
            except Exception as exc:
                self._latched_reason = "motor_write_failed"
                return self._hard_stop(f"motor_write_failed:{exc}", target_height_ratio, frame_age_s, minimum_sensor_m)
            self._motor_active = bool(abs(left) > 1e-6 or abs(right) > 1e-6)
            self._record("following_bbox_ratio", left, right, target_height_ratio,
                         frame_age_s, minimum_sensor_m, drive_elapsed_s)
            return DemoDriveResult(left, right, "following_bbox_ratio", True,
                                   target_height_ratio, frame_age_s, minimum_sensor_m,
                                   drive_elapsed_s)

    def _minimum_sensor_distance(self, sensors: SensorSnapshot, now_wall: float) -> float | None:
        readings = (sensors.front, sensors.left, sensors.right)
        if not all(reading.is_fresh(now_wall, max_age_s=0.30) for reading in readings):
            return None
        values = [float(reading.distance_m) for reading in readings if reading.distance_m is not None]
        return min(values) if len(values) == 3 else None

    def _desired_command(self, target: TargetState) -> tuple[float, float]:
        height_ratio = float(target.bbox[3])
        center_x = float(target.bbox[0]) + float(target.bbox[2]) / 2.0
        forward_error = self.limits.desired_bbox_height_ratio - height_ratio
        forward = 0.0
        if forward_error > self.limits.bbox_height_deadband_ratio:
            forward = min(self.limits.max_motor_percent, forward_error * 90.0)
        if forward <= 0.0:
            return 0.0, 0.0
        turn_error = max(-1.0, min(1.0, (center_x - 0.5) / 0.5))
        turn = 0.0
        if abs(turn_error) > self.limits.turn_deadband_ratio:
            turn = max(-self.limits.max_turn_percent,
                       min(self.limits.max_turn_percent, turn_error * self.limits.max_turn_percent))
        left = max(0.0, forward - turn)
        right = max(0.0, forward + turn)
        peak = max(left, right, 1.0)
        if peak > self.limits.max_motor_percent:
            scale = self.limits.max_motor_percent / peak
            left, right = left * scale, right * scale
        return left, right

    def _ramp(self, desired_left: float, desired_right: float, now_mono: float) -> tuple[float, float]:
        previous = self._last_update_mono
        dt = 0.02 if previous is None else max(0.001, min(0.10, now_mono - previous))
        step = self.limits.max_ramp_percent_per_s * dt
        self._last_update_mono = now_mono
        self._last_left = self._approach(self._last_left, desired_left, step)
        self._last_right = self._approach(self._last_right, desired_right, step)
        return self._last_left, self._last_right

    @staticmethod
    def _approach(current: float, desired: float, step: float) -> float:
        return max(current - step, min(current + step, desired))

    def _hard_stop(self, reason: str, target_height_ratio: float | None,
                   frame_age_s: float | None, minimum_sensor_m: float | None) -> DemoDriveResult:
        try:
            self.motors.stop()
        except Exception:
            pass
        self._last_left = self._last_right = 0.0
        self._last_update_mono = None
        self._motor_active = False
        self._driving_since_mono = None
        self._record(reason, 0.0, 0.0, target_height_ratio, frame_age_s, minimum_sensor_m, None)
        return DemoDriveResult(0.0, 0.0, reason, False, target_height_ratio,
                               frame_age_s, minimum_sensor_m, None)

    def watchdog_tick(self, now_mono: float | None = None) -> bool:
        """Stop a retained PWM command when fresh control updates cease."""
        now = time.monotonic() if now_mono is None else float(now_mono)
        with self._lock:
            if (not self._motor_active or self._last_command_mono is None
                    or now - self._last_command_mono <= self.limits.command_watchdog_s):
                return False
            self._latched_reason = "control_watchdog_timeout"
            self._hard_stop(self._latched_reason, None, None, None)
            return True

    def _watchdog_loop(self) -> None:
        while not self._watchdog_stop.wait(0.025):
            self.watchdog_tick()

    def _record(self, reason: str, left: float, right: float,
                target_height_ratio: float | None, frame_age_s: float | None,
                minimum_sensor_m: float | None, drive_elapsed_s: float | None) -> None:
        entry = {
            "timestamp": time.time(),
            "mode": "UNCALIBRATED_DEMO_MODE",
            "armed_target_id": self._armed_target_id,
            "reason": reason,
            "left_percent": round(float(left), 3),
            "right_percent": round(float(right), 3),
            "target_height_ratio": target_height_ratio,
            "frame_age_s": frame_age_s,
            "minimum_sensor_m": minimum_sensor_m,
            "drive_elapsed_s": drive_elapsed_s,
        }
        self._log.write(json.dumps(entry, allow_nan=False) + "\n")
        self._log.flush()
