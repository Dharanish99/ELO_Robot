#!/usr/bin/env python3
"""Run the isolated 1 m target / 20 cm obstacle ELO demo simulation.

This tool does not import a motor controller and cannot command the robot.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from elo_brain.demo_follow import simulate_selected_target


SCENARIOS = {
    "clear_follow": (1.60, 1.50, 1.00, 1.00),
    "hold_at_1m": (1.00, 1.50, 1.00, 1.00),
    "front_obstacle_turn": (1.60, 0.19, 1.00, 1.00),
    "front_obstacle_blocked": (1.60, 0.19, 0.20, 0.20),
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=(*SCENARIOS, "all"), default="all")
    parser.add_argument("--output", help="Optional JSON report path")
    args = parser.parse_args()
    selected = SCENARIOS.items() if args.scenario == "all" else [(args.scenario, SCENARIOS[args.scenario])]
    report = {
        "evidence": "synthetic demo simulation; no physical motor commands",
        "physical_authority": "disabled",
        "scenarios": [
            {"scenario": name, **simulate_selected_target(*values)}
            for name, values in selected
        ],
    }
    rendered = json.dumps(report, indent=2, allow_nan=False)
    if args.output:
        Path(args.output).write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
