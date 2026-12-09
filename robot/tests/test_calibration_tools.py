from __future__ import annotations

import tempfile
import tomllib
import unittest
from pathlib import Path

from tools.calibrate_drive import fit_drive
from tools.calibrate_range import fit_range
from tools.calibration_common import validate_metadata, write_calibration


class CalibrationToolTests(unittest.TestCase):
    def test_metadata_requires_timezone_and_complete_measurement_context(self):
        with self.assertRaisesRegex(ValueError, "timezone"):
            validate_metadata("2026-09-23T12:00:00", "pi-01", "procedure", "operator", 0.9, "notes")
        metadata = validate_metadata("2026-09-23T12:00:00+05:30", "pi-01", "checkerboard",
                                     "operator", 0.9, "synthetic fixture only")
        self.assertEqual(metadata["hardware_identity"], "pi-01")

    def test_calibration_writer_emits_valid_toml_arrays_and_fitters_use_supplied_rows(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            range_csv = root / "range.csv"
            range_csv.write_text(
                "distance_m,bbox_width_px,bbox_height_px,top_margin_px,bottom_margin_px\n"
                "1,100,170,30,30\n2,50,85,30,30\n3,33.3,56.7,30,30\n",
                encoding="utf-8",
            )
            drive_csv = root / "drive.csv"
            drive_csv.write_text(
                "wheel,pwm_percent,distance_m,elapsed_s\n"
                "left,10,0.2,2\nleft,20,0.4,2\nleft,15,0.3,2\n"
                "right,10,0.18,2\nright,20,0.36,2\nright,15,0.27,2\n",
                encoding="utf-8",
            )
            range_values = fit_range(range_csv, 500.0, 500.0)
            drive_values = fit_drive(drive_csv, 0.32)
            metadata = validate_metadata("2026-09-23T12:00:00Z", "fixture-pi", "tool-test",
                                         "test-only", 0.9, "synthetic fixtures; not hardware evidence")
            output = write_calibration(root / "camera.toml",
                                       {"focal_x_px": 500.0,
                                        "distortion_coefficients": [0.1, -0.01, 0.0],
                                        "units": "px and dimensionless"}, metadata)
            parsed = tomllib.loads(output.read_text(encoding="utf-8"))
        self.assertGreater(range_values["person_height_m"], 0.0)
        self.assertEqual(drive_values["left_samples"], 3)
        self.assertEqual(parsed["distortion_coefficients"], [0.1, -0.01, 0.0])
        # This file exists only in TemporaryDirectory and is explicitly tagged as a synthetic fixture.


if __name__ == "__main__":
    unittest.main()
