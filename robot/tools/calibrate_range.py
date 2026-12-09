#!/usr/bin/env python3
"""Fit person-size range cues from a measured reference-distance CSV."""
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


def fit_range(csv_path: str | Path, focal_x_px: float, focal_y_px: float,
              clip_margin_px: float = 20.0) -> dict:
    if focal_x_px <= 0.0 or focal_y_px <= 0.0:
        raise ValueError("focal lengths must be positive measured camera values")
    heights, widths = [], []
    with Path(csv_path).open("r", encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream)
        required = {"distance_m", "bbox_width_px", "bbox_height_px", "top_margin_px", "bottom_margin_px"}
        if not rows.fieldnames or not required.issubset(rows.fieldnames):
            raise ValueError(f"CSV requires columns: {', '.join(sorted(required))}")
        for row in rows:
            distance = float(row["distance_m"])
            box_width, box_height = float(row["bbox_width_px"]), float(row["bbox_height_px"])
            top, bottom = float(row["top_margin_px"]), float(row["bottom_margin_px"])
            if distance <= 0 or box_width <= 1 or box_height <= 1:
                continue
            widths.append(distance * box_width / float(focal_x_px))
            if top >= clip_margin_px and bottom >= clip_margin_px:
                heights.append(distance * box_height / float(focal_y_px))
    if len(widths) < 3 or len(heights) < 3:
        raise ValueError("need at least 3 valid width and 3 full-body height reference observations")
    return {"person_height_m": statistics.median(heights),
            "shoulder_width_m": statistics.median(widths),
            "height_samples": len(heights), "width_samples": len(widths),
            "clip_margin_px": float(clip_margin_px),
            "camera_focal_x_px": float(focal_x_px), "camera_focal_y_px": float(focal_y_px),
            "units": "person dimensions and distance: m; bounding boxes, margins and focal lengths: px"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("observations_csv", help="measured distance and full-frame bbox observations")
    parser.add_argument("--focal-x-px", type=float, required=True)
    parser.add_argument("--focal-y-px", type=float, required=True)
    parser.add_argument("--hardware-identity", required=True)
    parser.add_argument("--measured-at", required=True)
    parser.add_argument("--procedure", required=True)
    parser.add_argument("--operator", required=True)
    parser.add_argument("--confidence", type=float, required=True)
    parser.add_argument("--notes", required=True)
    parser.add_argument("--output", default="data/range_calibration.toml")
    args = parser.parse_args()
    try:
        metadata = validate_metadata(args.measured_at, args.hardware_identity, args.procedure,
                                     args.operator, args.confidence, args.notes)
        if metadata["confidence"] < 0.5:
            raise ValueError("range calibration confidence must be at least 0.5 for runtime use")
        values = fit_range(args.observations_csv, args.focal_x_px, args.focal_y_px)
        target = write_calibration(args.output, values, metadata)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(f"Measured range calibration written: {target}; samples height={values['height_samples']} width={values['width_samples']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
