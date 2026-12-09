"""Aggregate backend trace JSONL without loading raw audio or transcript data."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.v2.telemetry import summarize


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("trace", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    records = [
        json.loads(line)
        for line in args.trace.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    # Keep simulation and live measurements separate.
    report = {
        label: summarize([r for r in records if r.get("simulated", False) == simulated])
        for label, simulated in (("simulated", True), ("live", False))
    }
    result = json.dumps(report, indent=2)
    if args.output:
        args.output.write_text(result, encoding="utf-8")
    print(result)


if __name__ == "__main__":
    main()
