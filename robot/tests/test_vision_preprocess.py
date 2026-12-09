from __future__ import annotations

import unittest

import numpy as np

from elo_vision.preprocess import fovea_box_to_frame, letterbox, normalized_fovea


class VisionPreprocessTests(unittest.TestCase):
    def test_letterbox_round_trip_restores_original_box_geometry(self):
        image = np.zeros((480, 640, 3), dtype=np.uint8)
        _, transform = letterbox(image, (640, 640))
        self.assertEqual((transform.pad_x, transform.pad_y), (0, 80))
        original = transform.box_to_original((100.0, 180.0, 240.0, 200.0))
        self.assertEqual(original, (100.0, 100.0, 240.0, 200.0))

    def test_fovea_crop_clamps_at_edge_and_maps_detection_to_full_frame(self):
        image = np.zeros((480, 640, 3), dtype=np.uint8)
        crop, roi = normalized_fovea(image, 0.98, 0.02, 2.0)
        left, top, right, bottom = roi
        self.assertEqual(crop.shape[:2], (240, 320))
        self.assertEqual((right, top), (640, 0))
        mapped = fovea_box_to_frame((0.25, 0.25, 0.75, 0.75), roi, (640, 480))
        self.assertAlmostEqual(mapped[0], (left + 80) / 640)
        self.assertAlmostEqual(mapped[1], 60 / 480)
        self.assertAlmostEqual(mapped[2], (left + 240) / 640)
        self.assertAlmostEqual(mapped[3], 180 / 480)


if __name__ == "__main__":
    unittest.main()
