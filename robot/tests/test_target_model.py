import unittest

from elo_brain.contracts import TargetState
from elo_brain.target_model import (
    CameraCalibration,
    MetricTargetModel,
    RangeCalibration,
    TargetSelectionHistory,
)


class TargetModelTests(unittest.TestCase):
    def test_uncalibrated_target_has_bearing_but_no_range(self):
        model = MetricTargetModel(CameraCalibration(635.0, 635.0), RangeCalibration())
        state = model.update(
            track_id="4",
            bbox=(0.4, 0.1, 0.2, 0.8),
            frame_size=(640, 480),
            confidence=0.9,
            timestamp=100.0,
            monotonic_time=10.0,
        )
        self.assertIsNone(state.range_m)
        self.assertAlmostEqual(state.bearing_rad, 0.0, places=3)

    def test_full_body_height_cue_and_clipped_width_cue(self):
        model = MetricTargetModel(
            CameraCalibration(635.0, 635.0),
            RangeCalibration(person_height_m=1.7, shoulder_width_m=0.45, confidence=1.0),
        )
        full = model.estimate_range((0.4, 0.1, 0.2, 0.8), (640, 480))
        clipped = model.estimate_range((0.4, 0.0, 0.2, 0.8), (640, 480))
        self.assertEqual(full.source, "height")
        self.assertEqual(clipped.source, "width")
        self.assertAlmostEqual(full.range_m, 635.0 * 1.7 / (0.8 * 480), places=2)
        self.assertAlmostEqual(clipped.range_m, 635.0 * 0.45 / (0.2 * 640), places=2)

    def test_filter_predicts_velocity_between_observations(self):
        model = MetricTargetModel(
            CameraCalibration(635.0, 635.0), RangeCalibration(person_height_m=1.7, confidence=1.0)
        )
        first = model.update("a", (0.4, 0.1, 0.2, 0.8), (640, 480), 0.9, 100.0, 10.0)
        second = model.update("a", (0.4, 0.1, 0.2, 0.8), (640, 480), 0.9, 100.1, 10.1)
        self.assertEqual(len(second.covariance), 16)
        self.assertIsNotNone(first.range_m)
        self.assertGreaterEqual(second.range_m, 0.0)

    def test_selection_resolves_geometry_at_frame_timestamp_and_rejects_stale(self):
        target = TargetState(
            timestamp=100.0,
            track_id="person-7",
            range_m=None,
            bearing_rad=0.0,
            range_velocity_mps=0.0,
            bearing_velocity_rps=0.0,
            covariance=(1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0,
                        0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0),
            bbox=(0.4, 0.2, 0.2, 0.6),
            confidence=0.9,
            identity_confidence=0.8,
        )
        history = TargetSelectionHistory()
        history.record(100.0, [target])
        selected = history.select(0.5, 0.5, frame_ts=100.0, tolerance=0.02, now=100.1)
        stale = history.select(0.5, 0.5, frame_ts=100.0, tolerance=0.02, now=104.0)
        self.assertTrue(selected.accepted)
        self.assertEqual(selected.track_id, "person-7")
        self.assertFalse(stale.accepted)

    def test_selected_identity_latches_through_short_dropout_then_expires(self):
        target = TargetState(
            timestamp=100.0, track_id="p1", range_m=None, bearing_rad=0.0,
            range_velocity_mps=0.0, bearing_velocity_rps=0.0,
            covariance=(1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0,
                        0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0),
            bbox=(0.2, 0.2, 0.2, 0.5), confidence=0.9, identity_confidence=0.9,
        )
        history = TargetSelectionHistory(pending_s=0.5)
        history.record(100.0, [target])
        history.select(0.3, 0.4, 100.0, 0.01, now=100.0)
        history.record(100.1, [])
        self.assertEqual(history.reconcile(now=100.3), "p1")
        history.record(100.4, [target])
        self.assertEqual(history.reconcile(now=100.4), "p1")
        history.record(100.5, [])
        self.assertIsNone(history.reconcile(now=101.1))

    def test_dual_cue_range_at_synthetic_distances_and_ego_yaw_compensation(self):
        import math
        model = MetricTargetModel(
            CameraCalibration(450.0, 420.0),
            RangeCalibration(person_height_m=1.7, shoulder_width_m=0.42, confidence=1.0),
        )
        for distance in (0.6, 1.0, 1.5, 2.0, 3.0):
            width_px = 450.0 * 0.42 / distance
            height_px = min(480.0, 420.0 * 1.7 / distance)
            box = (0.5 - width_px / 1280.0, 0.0, width_px / 640.0, min(1.0, height_px / 480.0))
            estimate = model.estimate_range(box, (640, 480))
            self.assertIsNotNone(estimate)
            self.assertAlmostEqual(estimate.range_m, distance, delta=0.08)
        plain = MetricTargetModel(CameraCalibration(450.0, 420.0), RangeCalibration())
        first = plain.update("turn", (0.55, 0.1, 0.1, 0.7), (640, 480), 0.9, 100.0, 10.0)
        compensated = plain.update("turn", (0.55, 0.1, 0.1, 0.7), (640, 480), 0.9,
                                   100.1, 10.1, yaw_rate_rad_s=0.4)
        self.assertLess(compensated.bearing_rad, first.bearing_rad)

    def test_personal_ultrasonic_anchor_stays_below_motion_confidence(self):
        model = MetricTargetModel(CameraCalibration(450.0, 420.0), RangeCalibration())
        bbox = (0.42, 0.10, 0.16, 0.70)
        for _ in range(4):
            self.assertFalse(model.anchor("person-a", bbox, (640, 480), 1.5, 0.95, True, True))
        self.assertTrue(model.anchor("person-a", bbox, (640, 480), 1.5, 0.95, True, True))
        state = model.update("person-a", bbox, (640, 480), 0.95, 100.0, monotonic_time=10.0)
        self.assertIsNotNone(state.range_m)
        self.assertEqual(state.range_source, "personal_height")
        self.assertLess(state.range_confidence, 0.5)

    def test_personal_anchor_resets_when_the_scene_is_ambiguous(self):
        model = MetricTargetModel(CameraCalibration(450.0, 420.0), RangeCalibration())
        bbox = (0.42, 0.10, 0.16, 0.70)
        for _ in range(4):
            model.anchor("person-a", bbox, (640, 480), 1.5, 0.95, True, True)
        self.assertFalse(model.anchor("person-a", bbox, (640, 480), 1.5, 0.95, True, False))
        self.assertFalse(model.anchor("person-a", bbox, (640, 480), 1.5, 0.95, True, True))

    def test_delayed_selection_keeps_track_lock_through_similar_person_and_occlusion(self):
        model = MetricTargetModel(CameraCalibration(450.0, 420.0), RangeCalibration())
        history = TargetSelectionHistory(history_s=3.0, pending_s=0.5)
        frame0 = [
            model.update("person-a", (0.20, 0.18, 0.18, 0.60), (640, 480), 0.92, 100.0,
                         monotonic_time=10.0, identity_confidence=0.58),
            model.update("person-b", (0.60, 0.18, 0.18, 0.60), (640, 480), 0.94, 100.0,
                         monotonic_time=10.0, identity_confidence=0.92),
        ]
        history.record(100.0, frame0)
        frame1 = [
            model.update("person-a", (0.21, 0.18, 0.18, 0.60), (640, 480), 0.61, 100.1,
                         monotonic_time=10.1, identity_confidence=0.44),
            model.update("person-b", (0.59, 0.18, 0.18, 0.60), (640, 480), 0.99, 100.1,
                         monotonic_time=10.1, identity_confidence=0.99),
        ]
        history.record(100.1, frame1)
        # The request arrives 200 ms after the displayed frame and resolves against that frame's geometry.
        selected = history.select(0.28, 0.45, frame_ts=100.0, tolerance=0.02, now=100.2)
        self.assertTrue(selected.accepted)
        self.assertEqual(selected.track_id, "person-a")
        self.assertFalse(selected.pending)
        history.record(100.3, [frame1[1]])  # temporary occlusion of the selected, visually similar person
        self.assertEqual(history.reconcile(now=100.4), "person-a")
        recovered = model.update("person-a", (0.22, 0.18, 0.18, 0.60), (640, 480), 0.60, 100.5,
                                 monotonic_time=10.5, identity_confidence=0.40)
        history.record(100.5, [frame1[1], recovered])
        self.assertEqual(history.reconcile(now=100.5), "person-a")


if __name__ == "__main__":
    unittest.main()
