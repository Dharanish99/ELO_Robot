import unittest
from unittest.mock import patch

from elo_brain.contracts import MotionRequest, SensorReading, SensorSnapshot, TargetState
from elo_brain.motion import MetricFollowController, ObstaclePlanner, SafetyGate


def target(range_m=2.0, bearing=0.0, range_velocity=0.0):
    return TargetState(
        timestamp=10.0,
        track_id="p1",
        range_m=range_m,
        bearing_rad=bearing,
        range_velocity_mps=range_velocity,
        bearing_velocity_rps=0.0,
        covariance=(0.01, 0.0, 0.0, 0.0, 0.0, 0.01, 0.0, 0.0,
                    0.0, 0.0, 0.1, 0.0, 0.0, 0.0, 0.0, 0.1),
        bbox=(0.4, 0.2, 0.2, 0.6),
        confidence=0.9,
        identity_confidence=0.9,
        range_confidence=0.0 if range_m is None else 0.9,
    )


class MotionSafetyTests(unittest.TestCase):
    def test_legacy_follow_cannot_open_motors_by_accident(self):
        from elo_follow import main as legacy_main

        with patch.dict('os.environ', {'ELO_ENABLE_LEGACY_FOLLOW': '0'}), \
             patch.object(legacy_main, 'ELOPhase1') as legacy_app:
            with self.assertRaisesRegex(SystemExit, 'disabled in the V2 checkout'):
                legacy_main.main()
            legacy_app.assert_not_called()

    def test_follow_requires_calibrated_metric_range_and_respects_deadband(self):
        controller = MetricFollowController()
        self.assertEqual(controller.compute(target(None), now=10.0).linear_mps, 0.0)
        self.assertEqual(controller.compute(target(1.2), now=10.0).linear_mps, 0.0)
        far = controller.compute(target(2.0), now=10.1)
        self.assertGreater(far.linear_mps, 0.0)
        self.assertLessEqual(far.linear_mps, 0.45)

    def test_unknown_or_stale_front_sensor_blocks_forward_motion(self):
        gate = SafetyGate()
        request = MotionRequest(10.0, 0.5, 0.25, 0.0, "follow", "test")
        unknown = SensorSnapshot(front=SensorReading(None, 10.0, False))
        stale = SensorSnapshot(front=SensorReading(2.0, 9.0, True))
        self.assertEqual(gate.apply(request, unknown, now=10.0, dt=0.02).linear_mps, 0.0)
        self.assertEqual(gate.apply(request, stale, now=10.0, dt=0.02).linear_mps, 0.0)

    def test_estop_ttl_bounds_and_slew_are_enforced(self):
        gate = SafetyGate(max_linear_mps=0.45, max_angular_rps=1.6, max_linear_accel_mps2=0.5)
        clear = SensorSnapshot(front=SensorReading(2.0, 10.0, True))
        request = MotionRequest(10.0, 1.0, 2.0, 9.0, "backend", "untrusted")
        bounded = gate.apply(request, clear, now=10.0, dt=0.02)
        self.assertLessEqual(bounded.linear_mps, 0.01)
        self.assertLessEqual(abs(bounded.angular_rps), 1.6)
        stopped = gate.apply(request, clear, now=10.0, dt=0.02, emergency_stop=True)
        expired = gate.apply(request, clear, now=12.0, dt=0.02)
        self.assertEqual((stopped.linear_mps, stopped.angular_rps), (0.0, 0.0))
        self.assertEqual((expired.linear_mps, expired.angular_rps), (0.0, 0.0))

    def test_planner_does_not_treat_unknown_as_clear(self):
        planner = ObstaclePlanner()
        goal = MotionRequest(10.0, 0.2, 0.2, 0.0, "follow", "target")
        unknown = planner.plan(goal, SensorSnapshot(front=SensorReading(None, 10.0, False)), now=10.0)
        clear = planner.plan(goal, SensorSnapshot(front=SensorReading(2.0, 10.0, True),
                                                  left=SensorReading(2.0, 10.0, True),
                                                  right=SensorReading(2.0, 10.0, True)), now=10.0)
        self.assertEqual((unknown.linear_mps, unknown.angular_rps), (0.0, 0.0))
        self.assertGreater(clear.linear_mps, 0.0)


if __name__ == "__main__":
    unittest.main()
