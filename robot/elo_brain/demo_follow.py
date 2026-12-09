"""A demo-only follow profile that never opens physical motor authority.

This module is deliberately separate from the live Pi controller.  It makes
the requested 1 m following target and 20 cm obstacle threshold testable with
synthetic observations while preserving the calibrated live-motion boundary.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Mapping

from .contracts import MotionRequest, SensorReading, SensorSnapshot, TargetState
from .motion import MetricFollowController, ObstaclePlanner, SafetyGate


@dataclass(frozen=True)
class DemoFollowProfile:
    """Parameters for the synthetic demonstration only."""

    target_range_m: float = 1.0
    target_deadband_m: float = 0.15
    obstacle_stop_distance_m: float = 0.20
    obstacle_caution_distance_m: float = 0.35
    side_clear_distance_m: float = 0.25
    max_forward_mps: float = 0.20


def _reading(distance_m: float | None, timestamp: float) -> SensorReading:
    return SensorReading(distance_m, timestamp if distance_m is not None else None,
                         distance_m is not None)


def _target(distance_m: float, timestamp: float) -> TargetState:
    return TargetState(
        timestamp=timestamp,
        track_id="demo-target",
        range_m=float(distance_m),
        bearing_rad=0.0,
        range_velocity_mps=0.0,
        bearing_velocity_rps=0.0,
        covariance=(0.01, 0.0, 0.0, 0.0, 0.0, 0.01, 0.0, 0.0,
                    0.0, 0.0, 0.01, 0.0, 0.0, 0.0, 0.0, 0.01),
        bbox=(0.4, 0.1, 0.2, 0.7),
        confidence=0.95,
        identity_confidence=0.95,
        range_confidence=0.95,
    )


def simulate_selected_target(
    target_distance_m: float,
    front_distance_m: float | None,
    left_distance_m: float | None,
    right_distance_m: float | None,
    *,
    timestamp: float = 1_790_000_000.0,
    profile: DemoFollowProfile = DemoFollowProfile(),
) -> Mapping[str, object]:
    """Evaluate one synthetic selected-target frame without a motor HAL.

    The returned commands are visualization/test outputs.  They are not sent
    to a Pi GPIO, Dashboard command channel, or any physical actuator.
    """
    controller = MetricFollowController(
        target_range_m=profile.target_range_m,
        deadband_m=profile.target_deadband_m,
        max_forward_mps=profile.max_forward_mps,
        near_speed_mps=min(0.10, profile.max_forward_mps),
    )
    planner = ObstaclePlanner(
        stop_distance_m=profile.obstacle_stop_distance_m,
        caution_distance_m=profile.obstacle_caution_distance_m,
        side_clear_distance_m=profile.side_clear_distance_m,
    )
    safety = SafetyGate(
        max_linear_mps=profile.max_forward_mps,
        stop_distance_m=profile.obstacle_stop_distance_m,
        caution_distance_m=profile.obstacle_caution_distance_m,
    )
    sensors = SensorSnapshot(
        front=_reading(front_distance_m, timestamp),
        left=_reading(left_distance_m, timestamp),
        right=_reading(right_distance_m, timestamp),
        timestamp=timestamp,
    )
    goal = controller.compute(_target(target_distance_m, timestamp), now=timestamp)
    planned = planner.plan(goal, sensors, now=timestamp)
    output = safety.apply(planned, sensors, now=timestamp, dt=0.10)
    return {
        "mode": "demo_simulation_only",
        "physical_authority": "disabled",
        "selected_target_id": "demo-target",
        "profile": asdict(profile),
        "input": {
            "target_distance_m": target_distance_m,
            "front_distance_m": front_distance_m,
            "left_distance_m": left_distance_m,
            "right_distance_m": right_distance_m,
        },
        "goal": asdict(goal),
        "planned": asdict(planned),
        "simulated_output": asdict(output),
    }
