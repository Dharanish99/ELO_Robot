import tempfile
import time
import unittest

from elo_brain.contracts import SensorReading, SensorSnapshot, TargetState
from elo_core.demo_uncalibrated import DemoLimits, UncalibratedDemoFollower


class FakeMotor:
    def __init__(self):
        self.writes = []
        self.stop_count = 0

    def acquire(self):
        return None

    def set_calibrated(self, left, right):
        self.writes.append((left, right))

    def stop(self):
        self.stop_count += 1


def target(timestamp=100.0, height=0.20, center_x=0.50, track_id="target-1"):
    return TargetState(
        timestamp=timestamp,
        track_id=track_id,
        range_m=None,
        bearing_rad=0.0,
        range_velocity_mps=0.0,
        bearing_velocity_rps=0.0,
        covariance=(0.01, 0.0, 0.0, 0.0, 0.0, 0.01, 0.0, 0.0,
                    0.0, 0.0, 0.01, 0.0, 0.0, 0.0, 0.0, 0.01),
        bbox=(center_x - 0.1, 0.10, 0.20, height),
        confidence=0.95,
        identity_confidence=0.95,
        range_confidence=0.0,
    )


def sensors(timestamp=100.0, front=1.0, left=1.0, right=1.0):
    def reading(distance):
        return SensorReading(distance, timestamp, distance is not None)
    return SensorSnapshot(reading(front), reading(left), reading(right), timestamp)


class UncalibratedDemoFollowerTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.motor = FakeMotor()
        self.demo = UncalibratedDemoFollower(self.motor, self.directory.name)
        self.demo.arm("target-1")
        self.mono = time.monotonic()

    def tearDown(self):
        self.demo.close()
        self.directory.cleanup()

    def step(self, **values):
        target_value = values.pop("target", target())
        sensor_value = values.pop("sensors", sensors())
        return self.demo.step(target_value, sensor_value, now_wall=100.05, now_mono=self.mono, **values)

    def test_clear_target_uses_ramped_25_percent_capped_output(self):
        result = self.step()
        self.assertTrue(result.active)
        self.assertGreater(result.left_percent, 0.0)
        self.assertLessEqual(max(result.left_percent, result.right_percent), 25.0)
        self.assertLessEqual(max(result.left_percent, result.right_percent), 0.31)

    def test_missing_target_stops(self):
        result = self.step(target=None)
        self.assertEqual((result.left_percent, result.right_percent), (0.0, 0.0))
        self.assertEqual(result.reason, "target_missing_or_tracker_lost")

    def test_stale_frame_stops(self):
        result = self.demo.step(target(), sensors(), now_wall=100.31, now_mono=self.mono)
        self.assertEqual(result.reason, "frame_stale")
        self.assertEqual((result.left_percent, result.right_percent), (0.0, 0.0))

    def test_large_bbox_stops(self):
        result = self.step(target=target(height=0.60))
        self.assertEqual(result.reason, "target_too_close")

    def test_sensor_margin_stops(self):
        result = self.step(sensors=sensors(front=0.35))
        self.assertEqual(result.reason, "obstacle_within_margin")

    def test_missing_sensor_stops(self):
        result = self.step(sensors=sensors(front=None))
        self.assertEqual(result.reason, "sensor_missing_or_stale")

    def test_time_limit_latches(self):
        self.demo.step(target(), sensors(), now_wall=100.05, now_mono=self.mono)
        result = self.demo.step(target(), sensors(), now_wall=100.06, now_mono=self.mono + 60.0)
        self.assertEqual(result.reason, "continuous_drive_time_limit")
        again = self.demo.step(target(), sensors(), now_wall=100.07, now_mono=70.1)
        self.assertEqual(again.reason, "continuous_drive_time_limit")

    def test_manual_stop_latches(self):
        self.demo.stop("dashboard_stop")
        result = self.step()
        self.assertEqual(result.reason, "dashboard_stop")

    def test_control_watchdog_stops_retained_motor_command(self):
        self.demo.step(target(), sensors(), now_wall=100.05, now_mono=self.mono)
        self.assertTrue(self.demo.watchdog_tick(now_mono=self.mono + 0.19) is False)
        self.assertTrue(self.demo.watchdog_tick(now_mono=self.mono + 0.21))
        self.assertEqual(self.demo.snapshot()["latchedReason"], "control_watchdog_timeout")
        self.assertGreaterEqual(self.motor.stop_count, 1)


if __name__ == "__main__":
    unittest.main()
