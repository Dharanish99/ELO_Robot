from __future__ import annotations

import unittest

from elo_brain.contracts import MotionRequest, SensorReading, SensorSnapshot, TargetState
from elo_brain.motion import MetricFollowController, ObstaclePlanner, SafetyGate


def _reading(distance, stamp=10.0):
    return SensorReading(distance, stamp if distance is not None else None, distance is not None)


def _snapshot(front, left, right, stamp=10.0):
    return SensorSnapshot(_reading(front, stamp), _reading(left, stamp), _reading(right, stamp), stamp)


def _goal(angular=0.0, linear=0.25, stamp=10.0):
    return MotionRequest(stamp, 0.1, linear, angular, "synthetic", "planner-test")


class PlannerScenarioTests(unittest.TestCase):
    def test_clear_unknown_doorway_and_side_obstacle_arcs(self):
        planner = ObstaclePlanner()
        clear = planner.plan(_goal(), _snapshot(1.2, 0.8, 0.8), now=10.0)
        unknown = planner.plan(_goal(), _snapshot(None, 0.8, 0.8), now=10.0)
        left_obstacle = ObstaclePlanner().plan(_goal(), _snapshot(0.3, 0.2, 0.9), now=10.0)
        right_obstacle = ObstaclePlanner().plan(_goal(), _snapshot(0.3, 0.9, 0.2), now=10.0)
        doorway = ObstaclePlanner().plan(_goal(), _snapshot(0.36, 0.6, 0.6), now=10.0)
        self.assertEqual(clear.reason, "goal_arc")
        self.assertEqual(unknown.reason, "front_sensor_unknown")
        self.assertEqual(unknown.linear_mps, 0.0)
        self.assertEqual(left_obstacle.reason, "obstacle_arc_turn")
        self.assertLess(left_obstacle.angular_rps, 0.0)
        self.assertEqual(right_obstacle.reason, "obstacle_arc_turn")
        self.assertGreater(right_obstacle.angular_rps, 0.0)
        self.assertEqual(doorway.reason, "obstacle_arc_turn")

    def test_dead_end_target_behind_obstacle_dropout_and_recovery(self):
        planner = ObstaclePlanner()
        gate = SafetyGate()
        dead_end_sensors = _snapshot(0.3, 0.3, 0.3)
        dead_end = planner.plan(_goal(), dead_end_sensors, now=10.0)
        self.assertEqual(dead_end.reason, "stuck_no_safe_arc")
        self.assertEqual(gate.apply(dead_end, dead_end_sensors, now=10.0, dt=0.05).linear_mps, 0.0)
        target_behind_obstacle = planner.plan(_goal(), _snapshot(0.3, None, None), now=10.1)
        self.assertEqual(target_behind_obstacle.reason, "stuck_no_safe_arc")
        dropout = ObstaclePlanner().plan(_goal(), _snapshot(None, 0.9, 0.9), now=10.0)
        self.assertEqual(dropout.reason, "front_sensor_unknown")
        clear = _snapshot(1.2, 0.9, 0.9, stamp=10.9)
        recovered = planner.plan(_goal(stamp=10.9), clear, now=10.9)
        self.assertEqual(recovered.reason, "goal_arc")

    def test_metric_follow_response_and_command_slew_share_runtime_modules(self):
        controller = MetricFollowController()
        covariance = (0.01, 0.0, 0.0, 0.0, 0.0, 0.01, 0.0, 0.0,
                      0.0, 0.0, 0.1, 0.0, 0.0, 0.0, 0.0, 0.1)
        def target(range_velocity):
            return TargetState(10.0, "person", 2.0, 0.0, range_velocity, 0.0,
                               covariance, (0.4, 0.2, 0.2, 0.6), 0.9, 0.9, 0.9)
        approaching = controller.compute(target(-0.3), now=10.0)
        walking_away = controller.compute(target(0.3), now=10.1)
        self.assertGreater(walking_away.linear_mps, approaching.linear_mps)

        gate = SafetyGate()
        clear = _snapshot(2.0, 1.0, 1.0)
        first = gate.apply(_goal(linear=0.4), clear, now=10.0, dt=0.05)
        second = gate.apply(_goal(angular=1.0, linear=0.4, stamp=10.05),
                            _snapshot(2.0, 1.0, 1.0, stamp=10.05), now=10.05, dt=0.05)
        self.assertLessEqual(second.linear_mps - first.linear_mps, 0.025001)
        self.assertLessEqual(second.angular_rps - first.angular_rps, 0.150001)


if __name__ == "__main__":
    unittest.main()
