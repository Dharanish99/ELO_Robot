#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from elo_hal.verify import verify_hardware


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate ELO's hardware configuration and optional Pi devices")
    parser.add_argument("--probe", action="store_true", help="inspect actual GPIO/UART/ALSA/I2S devices; run on the Pi")
    parser.add_argument("--json", action="store_true", help="print machine-readable verification output")
    args = parser.parse_args()
    report = verify_hardware(probe=args.probe)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(f"Hardware configuration: {report.hardware_config}")
        for check in report.checks:
            print(f"[{check.status.upper():7}] {check.name}: {check.detail}")
    return 1 if report.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
