#!/usr/bin/env python3
"""Exercise the Pi Dashboard WebSocket contract with a local dummy core."""
from __future__ import annotations

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from elo_runtime.dashboard_sim import exercise_dashboard_protocol


def main() -> int:
    report = exercise_dashboard_protocol()
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0 if report["classification"] == "SIMULATED PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
