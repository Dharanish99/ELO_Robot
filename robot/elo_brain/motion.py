from __future__ import annotations

import math
import time

from .contracts import MotionRequest, SensorReading, SensorSnapshot, TargetState


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


class MetricFollowController:
    """Physical-unit following controller. Unknown range never produces translation."""

    def __init__(self, target_range_m: float = 1.20, deadband_m: float = 0.20,
                 minimum_range_m: float = 0.60, max_forward_mps: float = 0.45,
                 near_speed_mps: float = 0.15, max_angular_rps: float = 1.6,
                 range_kp: float = 0.55, range_ki: float = 0.04, range_kd: float = 0.03,
                 bearing_kp: float = 1.8, bearing_kd: float = 0.18,
                 target_velocity_feedforward: float = 0.55,
                 max_range_sigma_m: float = 0.35) -> None:
        self.target_range_m = target_range_m
        self.deadband_m = deadband_m
        self.minimum_range_m = minimum_range_m
        self.max_forward_mps = max_forward_mps
        self.near_speed_mps = near_speed_mps
        self.max_angular_rps = max_angular_rps
        self.range_kp = range_kp
        self.range_ki = range_ki
        self.range_kd = range_kd
        self.bearing_kp = bearing_kp
        self.bearing_kd = bearing_kd
        self.target_velocity_feedforward = target_velocity_feedforward
        self.max_range_sigma_m = max_range_sigma_m
        self.integral = 0.0
        self.previous_range_error: float | None = None
        self.previous_time: float | None = None

    def reset(self) -> None:
        self.integral = 0.0
        self.previous_range_error = None
        self.previous_time = None

    def compute(self, target: TargetState | None, now: float | None = None) -> MotionRequest:
        timestamp = time.time() if now is None else float(now)
        if target is None or target.confidence < 0.3 or not -0.05 <= timestamp - target.timestamp <= 0.35:
            self.reset()
            return MotionRequest.stop(timestamp, "target_missing_or_stale", "metric_follow")

        dt = 0.02 if self.previous_time is None else _clamp(timestamp - self.previous_time, 0.005, 0.10)
        self.previous_time = timestamp
        angular = _clamp(
            self.bearing_kp * target.bearing_rad - self.bearing_kd * target.bearing_velocity_rps,
            -self.max_angular_rps,
            self.max_angular_rps,
        )
        range_sigma = math.sqrt(max(0.0, target.covariance[0]))
        usable_range = (
            target.range_m is not None
            and target.range_confidence >= 0.5
            and range_sigma <= self.max_range_sigma_m
        )
        if not usable_range:
            self.integral = 0.0
            self.previous_range_error = None
            return MotionRequest(timestamp, 0.10, 0.0, angular, "metric_follow", "range_unavailable")

        distance = float(target.range_m)
        if distance < self.minimum_range_m:
            self.integral = 0.0
            self.previous_range_error = None
            return MotionRequest(timestamp, 0.10, 0.0, angular, "metric_follow", "proxemic_minimum")

        error = distance - self.target_range_m
        if abs(error) <= self.deadband_m:
            self.integral = 0.0
            self.previous_range_error = error
            return MotionRequest(timestamp, 0.10, 0.0, angular, "metric_follow", "range_deadband")

        self.integral = _clamp(self.integral + error * dt, -1.0, 1.0)
        derivative = 0.0 if self.previous_range_error is None else (error - self.previous_range_error) / dt
        self.previous_range_error = error
        linear = (
            self.range_kp * error
            + self.range_ki * self.integral
            + self.range_kd * derivative
            + self.target_velocity_feedforward * target.range_velocity_mps
        )
        linear = _clamp(linear, 0.0, self.max_forward_mps)
        if distance < 1.0:
            linear = min(linear, self.near_speed_mps)
        reason = "follow_far" if linear > 0.0 else "target_not_receding"
        return MotionRequest(timestamp, 0.10, linear, angular, "metric_follow", reason)


class ObstaclePlanner:
    """Small candidate-arc planner over the documented front/left/right sensors.

    It intentionally does not infer undocumented sensor angles or robot width.
    A path that needs an unknown measurement is rejected conservatively.
    """

    def __init__(self, stop_distance_m: float = 0.42, caution_distance_m: float = 0.62,
                 side_clear_distance_m: float = 0.38, sensor_max_age_s: float = 0.30,
                 persistence_s: float = 0.80, turn_in_place_rps: float = 0.45) -> None:
        self.stop_distance_m = stop_distance_m
        self.caution_distance_m = caution_distance_m
        self.side_clear_distance_m = side_clear_distance_m
        self.sensor_max_age_s = sensor_max_age_s
        self.persistence_s = persistence_s
        self.turn_in_place_rps = turn_in_place_rps
        self._occupied_until: dict[str, float] = {}
        self._last_angular = 0.0

    def _fresh(self, reading: SensorReading, now: float) -> bool:
        return reading.is_fresh(now, self.sensor_max_age_s)

    def _memory_blocked(self, sector: str, now: float) -> bool:
        until = self._occupied_until.get(sector)
        if until is None:
            return False
        if until <= now + 1e-9:
            self._occupied_until.pop(sector, None)
            return False
        return True

    def _update_memory(self, sensors: SensorSnapshot, now: float) -> None:
        for sector in ("front", "left", "right"):
            reading = sensors.get(sector)
            if not self._fresh(reading, now):
                continue
            threshold = self.stop_distance_m if sector == "front" else self.side_clear_distance_m
            if float(reading.distance_m) <= threshold:
                self._occupied_until[sector] = now + self.persistence_s
            # A clear echo after turning must not erase a recently seen obstacle.

    @staticmethod
    def _copy(goal: MotionRequest, timestamp: float, linear: float, angular: float, reason: str) -> MotionRequest:
        return MotionRequest(timestamp, min(goal.ttl_s, 0.10), linear, angular, "local_planner", reason)

    def _score_arcs(self, goal, sensors, now):
        """Score one-second candidate arcs using conservative sensor sectors.

        Without measured footprint/odometry this is a local sector planner, not a
        guarantee that the robot fits through a doorway. Plane R remains final.
        """
        choices=[]
        turns={0.0,goal.angular_rps,max(-1.6,goal.angular_rps-0.35),min(1.6,goal.angular_rps+0.35)}
        for angular in turns:
            side=sensors.left if angular>0 else sensors.right
            if abs(angular)>0.02 and (not self._fresh(side,now) or side.distance_m<=self.side_clear_distance_m):
                continue
            clearance=float(sensors.front.distance_m)
            if abs(angular)>0.02: clearance=min(clearance,float(side.distance_m))
            for factor in (0.4,0.7,1.0):
                velocity=goal.linear_mps*factor
                # Sweep length is bounded by measured clearance after the stop margin.
                if velocity > max(0.0,clearance-self.stop_distance_m): continue
                progress=velocity*math.cos(angular-goal.angular_rps)
                score=(3*progress - 0.25*abs(angular-goal.angular_rps)
                       - 0.10*abs(angular-self._last_angular) + 0.04*min(2.0,clearance)
                       - 0.15*velocity/max(0.05,clearance-self.stop_distance_m))
                choices.append((score,velocity,angular))
        if not choices: return 0.0,0.0
        _,linear,angular=max(choices)
        return linear,angular

    def plan(self, goal: MotionRequest, sensors: SensorSnapshot, now: float | None = None) -> MotionRequest:
        timestamp = time.time() if now is None else float(now)
        if goal.reason.startswith('target_missing'):
            return self._copy(goal,timestamp,0.0,0.0,goal.reason)
        self._update_memory(sensors, timestamp)
        front, left, right = (sensors.front, sensors.left, sensors.right)
        front_fresh = self._fresh(front, timestamp)
        left_fresh = self._fresh(left, timestamp)
        right_fresh = self._fresh(right, timestamp)
        front_blocked = self._memory_blocked("front", timestamp) or (
            front_fresh and float(front.distance_m) <= self.stop_distance_m
        )

        if goal.linear_mps > 0.0 and not front_fresh:
            return self._copy(goal, timestamp, 0.0, 0.0, "front_sensor_unknown")
        if goal.linear_mps > 0.0 and front_blocked:
            left_open = left_fresh and float(left.distance_m) > self.side_clear_distance_m and not self._memory_blocked("left", timestamp)
            right_open = right_fresh and float(right.distance_m) > self.side_clear_distance_m and not self._memory_blocked("right", timestamp)
            if not left_open and not right_open:
                return self._copy(goal, timestamp, 0.0, 0.0, "stuck_no_safe_arc")
            if left_open and right_open:
                # Turn toward the goal only when the corresponding sector is verified clear.
                direction = 1.0 if goal.angular_rps >= 0.0 else -1.0
                if direction > 0.0 and not left_open:
                    direction = -1.0
                elif direction < 0.0 and not right_open:
                    direction = 1.0
            else:
                direction = 1.0 if left_open else -1.0
            self._last_angular = direction * self.turn_in_place_rps
            return self._copy(goal, timestamp, 0.0, self._last_angular, "obstacle_arc_turn")

        if goal.linear_mps <= 0.0:
            # Rotation also needs a fresh sensor on the side of the turn.
            if goal.angular_rps > 0.0 and (not left_fresh or float(left.distance_m) <= self.side_clear_distance_m):
                return self._copy(goal, timestamp, 0.0, 0.0, "left_arc_unknown_or_blocked")
            if goal.angular_rps < 0.0 and (not right_fresh or float(right.distance_m) <= self.side_clear_distance_m):
                return self._copy(goal, timestamp, 0.0, 0.0, "right_arc_unknown_or_blocked")
            self._last_angular = goal.angular_rps
            return self._copy(goal, timestamp, 0.0, goal.angular_rps, "rotation_only")

        distance = float(front.distance_m)
        if distance <= self.stop_distance_m:
            return self._copy(goal, timestamp, 0.0, 0.0, "front_obstacle_stop")
        if distance < self.caution_distance_m:
            fraction = (distance - self.stop_distance_m) / (self.caution_distance_m - self.stop_distance_m)
            return self._copy(goal, timestamp, goal.linear_mps * _clamp(fraction, 0.0, 1.0),
                              goal.angular_rps, "front_obstacle_caution")
        linear,angular=self._score_arcs(goal,sensors,timestamp)
        self._last_angular = angular
        return self._copy(goal, timestamp, linear, angular, "goal_arc")


class SafetyGate:
    """Plane R command boundary. Hard stops bypass slew; normal starts are rate-limited."""

    def __init__(self, max_linear_mps: float = 0.45, max_reverse_mps: float = 0.0,
                 max_angular_rps: float = 1.6, max_linear_accel_mps2: float = 0.50,
                 max_angular_accel_rps2: float = 3.0, sensor_max_age_s: float = 0.30,
                 stop_distance_m: float = 0.42, caution_distance_m: float = 0.62) -> None:
        self.max_linear_mps = max_linear_mps
        self.max_reverse_mps = max_reverse_mps
        self.max_angular_rps = max_angular_rps
        self.max_linear_accel_mps2 = max_linear_accel_mps2
        self.max_angular_accel_rps2 = max_angular_accel_rps2
        self.sensor_max_age_s = sensor_max_age_s
        self.stop_distance_m = stop_distance_m
        self.caution_distance_m = caution_distance_m
        self.last_linear_mps = 0.0
        self.last_angular_rps = 0.0

    def reset(self) -> None:
        self.last_linear_mps = 0.0
        self.last_angular_rps = 0.0

    def apply(self, request: MotionRequest, sensors: SensorSnapshot, now: float | None = None,
              dt: float = 0.02, emergency_stop: bool = False) -> MotionRequest:
        timestamp = time.time() if now is None else float(now)
        age = timestamp - request.timestamp
        reason = "accepted"
        hard_stop = False
        if emergency_stop:
            reason = "emergency_stop"
            hard_stop = True
        elif request.reason.startswith('target_missing'):
            reason = request.reason
            hard_stop = True
        elif age < -0.05 or age > request.ttl_s:
            reason = "stale_motion_request"
            hard_stop = True

        linear = 0.0 if hard_stop else _clamp(request.linear_mps, -self.max_reverse_mps, self.max_linear_mps)
        angular = 0.0 if hard_stop else _clamp(request.angular_rps, -self.max_angular_rps, self.max_angular_rps)
        front = sensors.front
        if linear > 0.0:
            if not front.is_fresh(timestamp, self.sensor_max_age_s):
                linear = 0.0
                reason = "front_sensor_unknown"
                hard_stop = True
            elif float(front.distance_m) <= self.stop_distance_m:
                linear = 0.0
                reason = "front_obstacle_stop"
                hard_stop = True
            elif float(front.distance_m) < self.caution_distance_m:
                fraction = (float(front.distance_m) - self.stop_distance_m) / (self.caution_distance_m - self.stop_distance_m)
                linear *= _clamp(fraction, 0.0, 1.0)
                reason = "front_obstacle_caution"

        # Positive angular velocity means a left turn; negative means a right turn.
        if angular > 0.0 and (not sensors.left.is_fresh(timestamp, self.sensor_max_age_s)
                              or float(sensors.left.distance_m) <= self.stop_distance_m):
            angular = 0.0
            reason = "left_sensor_unknown_or_blocked"
            hard_stop = True
        elif angular < 0.0 and (not sensors.right.is_fresh(timestamp, self.sensor_max_age_s)
                                or float(sensors.right.distance_m) <= self.stop_distance_m):
            angular = 0.0
            reason = "right_sensor_unknown_or_blocked"
            hard_stop = True

        step = max(0.0, min(0.1, float(dt)))
        if hard_stop:
            self.reset()
            linear = angular = 0.0
        else:
            linear_delta = self.max_linear_accel_mps2 * step
            angular_delta = self.max_angular_accel_rps2 * step
            linear = _clamp(linear, self.last_linear_mps - linear_delta, self.last_linear_mps + linear_delta)
            angular = _clamp(angular, self.last_angular_rps - angular_delta, self.last_angular_rps + angular_delta)
            self.last_linear_mps = linear
            self.last_angular_rps = angular
        return MotionRequest(timestamp, 0.05, linear, angular, "plane_r", reason)
