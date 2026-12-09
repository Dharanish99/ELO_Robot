import unittest

from elo_brain.demo_follow import simulate_selected_target


class DemoFollowSimulationTests(unittest.TestCase):
    def test_clear_selected_target_plans_forward_motion(self):
        result = simulate_selected_target(1.60, 1.50, 1.00, 1.00)
        self.assertEqual(result["physical_authority"], "disabled")
        self.assertGreater(result["planned"]["linear_mps"], 0.0)

    def test_selected_target_at_one_metre_holds_position(self):
        result = simulate_selected_target(1.00, 1.50, 1.00, 1.00)
        self.assertEqual(result["goal"]["linear_mps"], 0.0)
        self.assertEqual(result["planned"]["linear_mps"], 0.0)

    def test_front_obstacle_with_clear_side_turns_without_translation(self):
        result = simulate_selected_target(1.60, 0.19, 1.00, 1.00)
        self.assertEqual(result["planned"]["linear_mps"], 0.0)
        self.assertNotEqual(result["planned"]["angular_rps"], 0.0)

    def test_front_and_side_obstacles_stop_without_translation(self):
        result = simulate_selected_target(1.60, 0.19, 0.20, 0.20)
        self.assertEqual(result["planned"]["reason"], "stuck_no_safe_arc")
        self.assertEqual(result["simulated_output"]["linear_mps"], 0.0)


if __name__ == "__main__":
    unittest.main()
