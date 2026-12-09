from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path

from elo_brain.calibration import load_camera_calibration, load_drive_calibration, load_range_calibration
from elo_brain.contracts import MotionRequest
from elo_brain.drive import DriveCalibration
from elo_brain.target_model import CameraCalibration, RangeCalibration
from elo_hal.motion_output import MotionOutputBoundary


class FakeMotor:
    def __init__(self):
        self.commands = []

    def acquire(self):
        self.commands.append(("acquire",))

    def set(self, left, right):
        self.commands.append(("set", left, right))

    def stop(self):
        self.commands.append(("stop",))


class DriveCalibrationTests(unittest.TestCase):
    def test_missing_calibrations_fail_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            range_result = load_range_calibration(base / "range.toml")
            drive_result = load_drive_calibration(base / "drive.toml")
        self.assertEqual(range_result.status, "missing")
        self.assertIsInstance(range_result.value, RangeCalibration)
        self.assertEqual(drive_result.status, "missing")
        self.assertIsNone(drive_result.value)

    def test_measured_drive_calibration_maps_twist_to_differential_wheels(self):
        calibration = DriveCalibration(0.4, 0.01, 0.01, 40.0, 0.95)
        left, right = calibration.to_motor_percent(0.2, 0.4)
        self.assertAlmostEqual(left, 12.0)
        self.assertAlmostEqual(right, 28.0)

    def test_output_boundary_rejects_non_plane_r_and_stops_when_disabled(self):
        motor = FakeMotor()
        calibration = DriveCalibration(0.4, 0.01, 0.01, 40.0, 0.95)
        boundary = MotionOutputBoundary(motor, calibration)
        now = time.time()
        blocked = MotionRequest(now, 0.1, 0.2, 0.4, "dashboard", "untrusted")
        with self.assertRaises(ValueError):
            boundary.apply(blocked, enabled=True, now=now)
        disabled = MotionRequest(now, 0.1, 0.2, 0.0, "plane_r", "disabled")
        self.assertEqual(boundary.apply(disabled, enabled=False, now=now), (0.0, 0.0))
        self.assertEqual(motor.commands, [("stop",), ("stop",)])

    def test_measured_toml_calibrations_load_and_estimates_do_not_claim_measurement(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            range_path = base / "range.toml"
            range_path.write_text(
                'schema_version = 1\nevidence = "measured"\nconfidence = 0.85\nperson_height_m = 1.68\n'
                'measured_at = "2026-09-23T12:00:00+05:30"\nhardware_identity = "fixture"\n'
                'procedure = "fixture"\noperator = "fixture"\nnotes = "test-only"\nunits = "m"\n',
                encoding="utf-8",
            )
            camera_path = base / "camera.toml"
            camera_path.write_text(
                'schema_version = 1\nevidence = "measured"\nconfidence = 0.9\n'
                'focal_x_px = 640.0\nfocal_y_px = 638.0\n'
                'horizontal_fov_deg = 53.0\nvertical_fov_deg = 41.0\n'
                'measured_at = "2026-09-23T12:00:00+05:30"\nhardware_identity = "fixture"\n'
                'procedure = "fixture"\noperator = "fixture"\nnotes = "test-only"\nunits = "px, degrees"\n',
                encoding="utf-8",
            )
            range_result = load_range_calibration(range_path)
            camera_result = load_camera_calibration(
                camera_path, CameraCalibration(635.0, 635.0, source="estimate")
            )
        self.assertEqual(range_result.status, "measured")
        self.assertEqual(camera_result.status, "measured")

    def test_unmeasured_or_incomplete_drive_file_is_ignored(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "drive.toml"
            path.write_text(
                'schema_version = 1\nevidence = "assumed"\nconfidence = 0.95\n'
                'wheel_base_m = 0.4\nleft_mps_per_pwm_percent = 0.01\n'
                'right_mps_per_pwm_percent = 0.01\nmax_pwm_percent = 40.0\n'
                'measured_at = "2026-09-23T12:00:00+05:30"\nhardware_identity = "fixture"\n'
                'procedure = "fixture"\noperator = "fixture"\nnotes = "test-only"\nunits = "m"\n',
                encoding="utf-8",
            )
            result = load_drive_calibration(path)
        self.assertEqual(result.status, "invalid")
        self.assertIsNone(result.value)

    def test_measured_label_without_provenance_does_not_enable_calibration(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "drive.toml"
            path.write_text(
                'schema_version = 1\nevidence = "measured"\nconfidence = 0.95\n'
                'wheel_base_m = 0.4\nleft_mps_per_pwm_percent = 0.01\n'
                'right_mps_per_pwm_percent = 0.01\nmax_pwm_percent = 40.0\n',
                encoding="utf-8",
            )
            result = load_drive_calibration(path)
        self.assertEqual(result.status, "invalid")
        self.assertIsNone(result.value)


if __name__ == "__main__":
    unittest.main()
