#!/usr/bin/env python3
"""Replay observation JSONL through the V2 brain modules without robot hardware."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from elo_brain.replay import read_jsonl
from elo_brain.replay_runtime import BrainReplayRuntime


def run(events):
    runtime = BrainReplayRuntime()
    outputs = []
    previous_timestamp = None
    for event in sorted(events, key=lambda item: (item.timestamp, item.sequence)):
        if event.event_type not in {"observation", "brain_input"}:
            continue
        payload = dict(event.payload)
        if previous_timestamp is not None:
            payload.setdefault("dt", max(0.005, min(0.25, event.timestamp - previous_timestamp)))
        output = runtime.process({"timestamp": event.timestamp, "payload": payload})
        outputs.append(output)
        previous_timestamp = event.timestamp
    violations = sum(
        1 for output in outputs
        if output["planned"]["linear_mps"] > 0.0
        and output["planned"]["reason"] == "front_sensor_unknown"
    )
    return {
        "schema_version": 1,
        "evidence": "REPLAY; outputs are offline brain re-evaluation, not hardware results",
        "input_observations": len(outputs),
        "outputs": outputs,
        "metrics": {
            "unknown_front_translation_violations": violations,
            "physical_authority": "disabled",
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", help="JSONL of observation or brain_input events")
    parser.add_argument("--output")
    args = parser.parse_args()
    report = run(read_jsonl(args.input))
    rendered = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False)
    if args.output:
        Path(args.output).write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
