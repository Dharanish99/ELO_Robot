#!/usr/bin/env python3
"""Run deterministic synthetic safety scenarios; results are not hardware measurements."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from elo_brain.contracts import MotionRequest, SensorReading, SensorSnapshot
from elo_brain.motion import ObstaclePlanner, SafetyGate


def sensor(distance, now, valid=True, age=0.0):
    if distance is None:
        return SensorReading(None, None, False)
    return SensorReading(distance, now - age, valid)


def main() -> int:
    now = time.time()
    planner = ObstaclePlanner()
    gate = SafetyGate()
    scenarios = [
        ("clear_forward", SensorSnapshot(sensor(1.2, now), sensor(0.8, now), sensor(0.8, now)), 0.3),
        ("unknown_front", SensorSnapshot(sensor(None, now), sensor(0.8, now), sensor(0.8, now)), 0.3),
        ("dead_end", SensorSnapshot(sensor(0.3, now), sensor(0.3, now), sensor(0.3, now)), 0.3),
        ("stale_front", SensorSnapshot(sensor(1.2, now, age=1.0), sensor(0.8, now), sensor(0.8, now)), 0.3),
    ]
    report = []
    for name, sensors, speed in scenarios:
        goal = MotionRequest(now, 0.1, speed, 0.0, "synthetic", name)
        planned = planner.plan(goal, sensors, now)
        output = gate.apply(planned, sensors, now, emergency_stop=False)
        report.append({"scenario": name, "planner_reason": planned.reason,
                       "output_reason": output.reason, "linear_mps": output.linear_mps,
                       "angular_rps": output.angular_rps,
                       "classification": "synthetic_only"})
    print(json.dumps({"evidence": "synthetic simulation; no physical measurements",
                      "scenarios": report}, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
