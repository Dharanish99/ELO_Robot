#!/usr/bin/env python3
"""Calibrate camera intrinsics from measured checkerboard captures; no calibration is fabricated."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools.calibration_common import validate_metadata, write_calibration


def calibrate(images, inner_corners: tuple[int, int], square_size_m: float,
              max_rms_px: float = 1.5):
    columns, rows = (int(value) for value in inner_corners)
    if columns < 3 or rows < 3 or square_size_m <= 0:
        raise ValueError("checkerboard needs at least 3x3 inner corners and positive square size")
    object_grid = np.zeros((rows * columns, 3), dtype=np.float32)
    object_grid[:, :2] = np.mgrid[0:columns, 0:rows].T.reshape(-1, 2) * float(square_size_m)
    object_points, image_points = [], []
    image_size = None
    accepted = 0
    for path in images:
        image = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if image is None:
            continue
        height, width = image.shape[:2]
        if image_size is not None and image_size != (width, height):
            raise ValueError("all calibration images must have the same resolution")
        image_size = (width, height)
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        found, corners = cv2.findChessboardCornersSB(gray, (columns, rows))
        if not found:
            continue
        object_points.append(object_grid.copy())
        image_points.append(corners.astype(np.float32))
        accepted += 1
    if accepted < 5 or image_size is None:
        raise ValueError(f"need at least 5 usable varied-angle checkerboard images; got {accepted}")
    rms, matrix, distortion, _, _ = cv2.calibrateCamera(
        object_points, image_points, image_size, None, None)
    if not np.isfinite(rms) or rms > float(max_rms_px):
        raise ValueError(f"reprojection RMS {rms:.3f}px exceeds limit {max_rms_px:.3f}px")
    fx, fy = float(matrix[0, 0]), float(matrix[1, 1])
    width, height = image_size
    hfov = float(np.degrees(2.0 * np.arctan(width / (2.0 * fx))))
    vfov = float(np.degrees(2.0 * np.arctan(height / (2.0 * fy))))
    return {"focal_x_px": fx, "focal_y_px": fy,
            "horizontal_fov_deg": hfov, "vertical_fov_deg": vfov,
            "reprojection_rms_px": float(rms), "image_width_px": width,
            "image_height_px": height, "images_used": accepted,
            "distortion_coefficients": [float(value) for value in distortion.reshape(-1)],
            "units": "focal lengths and image dimensions: px; FOV: degrees; RMS: px; distortion: dimensionless"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("images", nargs="+", help="checkerboard images captured on the target camera")
    parser.add_argument("--inner-corners", nargs=2, type=int, metavar=("COLUMNS", "ROWS"), required=True)
    parser.add_argument("--square-size-m", type=float, required=True)
    parser.add_argument("--hardware-identity", required=True)
    parser.add_argument("--measured-at", required=True)
    parser.add_argument("--procedure", required=True)
    parser.add_argument("--operator", required=True)
    parser.add_argument("--confidence", type=float, required=True)
    parser.add_argument("--notes", required=True)
    parser.add_argument("--max-rms-px", type=float, default=1.5)
    parser.add_argument("--output", default="data/camera_calibration.toml")
    args = parser.parse_args()
    try:
        metadata = validate_metadata(args.measured_at, args.hardware_identity, args.procedure,
                                     args.operator, args.confidence, args.notes)
        if metadata["confidence"] < 0.8:
            raise ValueError("camera calibration confidence must be at least 0.8 for runtime use")
        values = calibrate(args.images, tuple(args.inner_corners), args.square_size_m, args.max_rms_px)
        target = write_calibration(args.output, values, metadata)
    except (ValueError, OSError, cv2.error) as exc:
        parser.error(str(exc))
    print(f"Measured camera calibration written: {target}; RMS={values['reprojection_rms_px']:.3f}px; images={values['images_used']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
