#!/usr/bin/env python3
"""Summarize or re-evaluate bounded session JSONL without robot hardware."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from elo_brain.contracts import MotionRequest, SensorReading, SensorSnapshot
from elo_brain.motion import ObstaclePlanner, SafetyGate
from elo_brain.replay import read_jsonl


def _sensor_snapshot(raw: dict) -> SensorSnapshot:
    def reading(name):
        item = raw.get(name, {})
        return SensorReading(item.get("distance_m"), item.get("timestamp"), bool(item.get("valid")))
    return SensorSnapshot(reading("front"), reading("left"), reading("right"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input")
    parser.add_argument("--motion", action="store_true", help="re-run planner and safety checks on control events")
    parser.add_argument("--output")
    args = parser.parse_args()
    events = read_jsonl(args.input)
    counts = Counter(event.event_type for event in events)
    report = {"events": len(events), "types": dict(sorted(counts.items())), "motion": None}
    if args.motion:
        planner = ObstaclePlanner()
        gate = SafetyGate()
        results = []
        previous_timestamp = None
        for event in events:
            if event.event_type != "control":
                continue
            payload = event.payload
            request = MotionRequest(**payload["goal"])
            sensors = _sensor_snapshot(payload.get("sensors", {}))
            planned = planner.plan(request, sensors, now=event.timestamp)
            dt = 0.02 if previous_timestamp is None else max(0.005, min(0.1, event.timestamp - previous_timestamp))
            output = gate.apply(planned, sensors, now=event.timestamp, dt=dt,
                                emergency_stop=(payload.get("mode") != "MOVING"
                                                or not payload.get("motion_output_enabled", False)))
            results.append({"sequence": event.sequence, "planner_reason": planned.reason,
                            "output_reason": output.reason, "linear_mps": output.linear_mps,
                            "angular_rps": output.angular_rps})
            previous_timestamp = event.timestamp
        report["motion"] = {"control_events": len(results), "results": results}
    rendered = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as stream:
            stream.write(rendered + "\n")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
