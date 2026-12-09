from __future__ import annotations

import time

from elo_brain.contracts import MotionRequest
from elo_brain.drive import DriveCalibration


class MotionOutputBoundary:
    """Only calibrated, live Plane R outputs may cross into the motor HAL."""

    def __init__(self, motor, calibration: DriveCalibration | None) -> None:
        self.motor = motor
        self.calibration = calibration
        self._directions = (0,0)
        self._dwell_until = 0.0

    def apply(self, request: MotionRequest, enabled: bool = False,
              now: float | None = None) -> tuple[float, float]:
        timestamp = time.time() if now is None else float(now)
        if request.source != "plane_r":
            self.motor.stop()
            raise ValueError("motor output requires a Plane R request")
        if timestamp - request.timestamp > request.ttl_s or timestamp < request.timestamp - 0.05:
            self.motor.stop()
            return 0.0, 0.0
        if not enabled or self.calibration is None:
            self.motor.stop()
            return 0.0, 0.0
        if request.linear_mps < 0.0:
            self.motor.stop()
            return 0.0, 0.0
        left, right = self.calibration.to_motor_percent(request.linear_mps, request.angular_rps)
        mono=time.monotonic()
        directions=tuple(1 if value>0 else -1 if value<0 else 0 for value in (left,right))
        if any(old*new<0 for old,new in zip(self._directions,directions)):
            self._dwell_until=mono+0.15
            self._directions=directions
        if mono<self._dwell_until:
            self.motor.stop()
            return 0.0,0.0
        # Retain the last nonzero direction across a brief zero crossing.
        self._directions=tuple(new or old for old,new in zip(self._directions,directions))
        if left == 0.0 and right == 0.0:
            self.motor.stop()
        else:
            self.motor.acquire()
            writer=getattr(self.motor,'set_calibrated',self.motor.set)
            writer(left, right)
        return left, right

    def stop(self) -> None:
        self.motor.stop()
