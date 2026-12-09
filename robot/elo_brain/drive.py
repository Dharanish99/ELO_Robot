from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass(frozen=True)
class DriveCalibration:
    """Measured differential-drive scale used only at the motor command boundary."""

    wheel_base_m: float
    left_mps_per_pwm_percent: float
    right_mps_per_pwm_percent: float
    max_pwm_percent: float
    confidence: float
    left_reverse_mps_per_pwm_percent: float | None = None
    right_reverse_mps_per_pwm_percent: float | None = None
    breakaway_pwm_percent: float = 0.0

    def __post_init__(self) -> None:
        for name in ("wheel_base_m", "left_mps_per_pwm_percent", "right_mps_per_pwm_percent", "max_pwm_percent"):
            value = float(getattr(self, name))
            if not math.isfinite(value) or value <= 0.0:
                raise ValueError(f"{name} must be positive and finite")
        if self.max_pwm_percent > 100.0:
            raise ValueError("max_pwm_percent must not exceed 100")
        if not math.isfinite(self.confidence) or not 0.0 < self.confidence <= 1.0:
            raise ValueError("confidence must be in (0, 1]")
        for value in (self.left_reverse_mps_per_pwm_percent,self.right_reverse_mps_per_pwm_percent):
            if value is not None and (not math.isfinite(value) or value<=0):
                raise ValueError('reverse wheel calibration must be positive')
        if not 0<=self.breakaway_pwm_percent<=self.max_pwm_percent:
            raise ValueError('breakaway PWM must fit measured motor limits')

    def to_motor_percent(self, linear_mps: float, angular_rps: float) -> tuple[float, float]:
        linear = float(linear_mps)
        angular = float(angular_rps)
        if not math.isfinite(linear) or not math.isfinite(angular):
            raise ValueError("motion command must be finite")
        half_track = self.wheel_base_m / 2.0
        left_mps = linear - angular * half_track
        right_mps = linear + angular * half_track
        def convert(speed, forward_scale, reverse_scale):
            if speed < -1e-6 and reverse_scale is None:
                raise ValueError('reverse wheel speed is not calibrated')
            value=speed/(reverse_scale if speed<0 and reverse_scale else forward_scale)
            if abs(value)>1e-6 and abs(value)<self.breakaway_pwm_percent:
                value=math.copysign(self.breakaway_pwm_percent,value)
            return value
        left=convert(left_mps,self.left_mps_per_pwm_percent,self.left_reverse_mps_per_pwm_percent)
        right=convert(right_mps,self.right_mps_per_pwm_percent,self.right_reverse_mps_per_pwm_percent)
        peak = max(abs(left), abs(right))
        if peak > self.max_pwm_percent:
            scale = self.max_pwm_percent / peak
            left *= scale
            right *= scale
        return left, right
