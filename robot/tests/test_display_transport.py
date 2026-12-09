from __future__ import annotations

import unittest

from tools.display_transport_sim import run_simulation


class DisplayTransportSimulationTests(unittest.TestCase):
    def test_active_scheduler_keeps_latest_state_under_simulated_uart_faults(self):
        report = run_simulation(duration_s=0.95)
        self.assertEqual(report["classification"], "SIMULATED PASS", report["checks"])
        self.assertTrue(all(report["checks"].values()))
        self.assertEqual(report["latest_segment"], "thinking")
        self.assertEqual(report["physical_authority"], "disabled")
        self.assertIsNotNone(report["metrics"]["gaze_error_mae_rad_simulated"])
        self.assertGreater(report["metrics"]["blink_closed_ms_simulated"], 0.0)


if __name__ == "__main__":
    unittest.main()
