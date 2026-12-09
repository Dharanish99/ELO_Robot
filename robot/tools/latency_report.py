#!/usr/bin/env python3
"""Report measured duration/latency fields from JSONL events."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from elo_brain.replay import read_jsonl


def percentile(values, q):
    ordered = sorted(values)
    if not ordered:
        return None
    return round(ordered[min(len(ordered) - 1, int(math.ceil(q * len(ordered)) - 1))], 3)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    args = parser.parse_args()
    samples: dict[str, list[float]] = {}
    for event in read_jsonl(args.input):
        value = event.payload.get("latency_ms", event.payload.get("duration_ms"))
        if value is None:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number) and number >= 0.0:
            samples.setdefault(event.event_type, []).append(number)
    if not samples:
        print("No measured latency_ms or duration_ms samples were present.")
        return 0
    report = {
        name: {"samples": len(values), "p50_ms": percentile(values, 0.50),
               "p95_ms": percentile(values, 0.95), "p99_ms": percentile(values, 0.99),
               "max_ms": round(max(values), 3)}
        for name, values in sorted(samples.items())
    }
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
