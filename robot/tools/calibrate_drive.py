#!/usr/bin/env python3
"""Fit differential-drive speed scales from measured low-speed floor runs."""
from __future__ import annotations

import argparse
import csv
from pathlib import Path
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools.calibration_common import validate_metadata, write_calibration


def fit_drive(csv_path: str | Path, wheel_base_m: float, max_pwm_percent: float = 25.0) -> dict:
    if not 0.05 <= wheel_base_m <= 1.0:
        raise ValueError("measured wheelbase must be in [0.05, 1.0] m")
    if not 0.0 < max_pwm_percent <= 100.0:
        raise ValueError("max PWM must be in (0, 100]")
    per_wheel = {"left": [], "right": [], "left_reverse": [], "right_reverse": []}
    with Path(csv_path).open("r", encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream)
        required = {"wheel", "pwm_percent", "distance_m", "elapsed_s"}
        if not rows.fieldnames or not required.issubset(rows.fieldnames):
            raise ValueError(f"CSV requires columns: {', '.join(sorted(required))}")
        for row in rows:
            wheel = row["wheel"].strip().lower()
            pwm = float(row["pwm_percent"])
            distance, elapsed = float(row["distance_m"]), float(row["elapsed_s"])
            if wheel not in ("left","right") or not 0.0 < abs(pwm) <= max_pwm_percent or distance <= 0 or elapsed <= 0:
                continue
            key=wheel+"_reverse" if pwm<0 else wheel
            per_wheel[key].append(distance / elapsed / abs(pwm))
    if min(len(per_wheel["left"]), len(per_wheel["right"])) < 3:
        raise ValueError("need at least 3 measured floor runs for each wheel side")
    result = {"wheel_base_m": float(wheel_base_m),
            "left_mps_per_pwm_percent": statistics.median(per_wheel["left"]),
            "right_mps_per_pwm_percent": statistics.median(per_wheel["right"]),
            "max_pwm_percent": float(max_pwm_percent),
            "left_samples": len(per_wheel["left"]), "right_samples": len(per_wheel["right"]),
            "units": "wheel base: m; speed scale: m/s per PWM percent; PWM: percent; elapsed: s"}
    for wheel in ("left","right"):
        runs=per_wheel[wheel+"_reverse"]
        if len(runs)>=3: result[wheel+"_reverse_mps_per_pwm_percent"]=statistics.median(runs)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs_csv", help="controlled measured wheel-distance/time runs")
    parser.add_argument("--wheel-base-m", type=float, required=True)
    parser.add_argument("--max-pwm-percent", type=float, default=25.0)
    parser.add_argument("--breakaway-pwm-percent", type=float, default=0.0, help="measured minimum actual PWM duty, zero disables compensation")
    parser.add_argument("--hardware-identity", required=True)
    parser.add_argument("--measured-at", required=True)
    parser.add_argument("--procedure", required=True)
    parser.add_argument("--operator", required=True)
    parser.add_argument("--confidence", type=float, required=True)
    parser.add_argument("--notes", required=True)
    parser.add_argument("--output", default="data/drive_calibration.toml")
    args = parser.parse_args()
    try:
        metadata = validate_metadata(args.measured_at, args.hardware_identity, args.procedure,
                                     args.operator, args.confidence, args.notes)
        if metadata["confidence"] < 0.8:
            raise ValueError("drive calibration confidence must be at least 0.8 for runtime use")
        values = fit_drive(args.runs_csv, args.wheel_base_m, args.max_pwm_percent)
        if not 0<=args.breakaway_pwm_percent<=args.max_pwm_percent: raise ValueError("breakaway exceeds PWM limit")
        values["breakaway_pwm_percent"]=args.breakaway_pwm_percent
        target = write_calibration(args.output, values, metadata)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(f"Measured drive calibration written: {target}; samples left={values['left_samples']} right={values['right_samples']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
