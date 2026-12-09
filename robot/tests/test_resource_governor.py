import unittest

from elo_brain.resources import ResourceGovernor


class ResourceGovernorTests(unittest.TestCase):
    def test_degradation_order_at_synthetic_90_120_180_240_mib_thresholds(self):
        mib = 1024 * 1024
        governor = ResourceGovernor(warning_bytes=90*mib, high_bytes=120*mib,
                                    critical_bytes=180*mib, emergency_bytes=240*mib)
        self.assertEqual(governor.evaluate(89*mib).actions, ())
        self.assertEqual(governor.evaluate(90*mib).actions, ("drop_app_preview",))
        self.assertEqual(governor.evaluate(120*mib).actions,
                         ("drop_app_preview", "reduce_vision_workload"))
        self.assertEqual(governor.evaluate(180*mib).actions,
                         ("drop_app_preview", "reduce_vision_workload", "fovea_only"))
        self.assertEqual(governor.evaluate(240*mib).actions,
                         ("drop_app_preview", "reduce_vision_workload", "fovea_only", "suspend_vision"))
        self.assertEqual(governor.last_decision.level, "emergency")

    def test_cpu_pressure_degrades_vision_without_shedding_brain_or_voice(self):
        decision = ResourceGovernor().evaluate(100, cpu_percent=95)
        self.assertIn("reduce_vision_workload", decision.actions)
        self.assertNotIn("suspend_vision", decision.actions)
        self.assertEqual(decision.level, "cpu_pressure")


if __name__ == "__main__":
    unittest.main()

