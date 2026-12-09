from __future__ import annotations

import unittest

from elo_runtime.dashboard_sim import exercise_dashboard_protocol


class DashboardProtocolSimulationTests(unittest.TestCase):
    def test_ws_app_protocol_commands_state_preview_and_reconnect(self):
        report = exercise_dashboard_protocol()
        self.assertEqual(report["classification"], "SIMULATED PASS", report["checks"])
        self.assertTrue(all(report["checks"].values()))
        self.assertEqual(report["endpoint"], "/ws/app (Pi V2 alias for /v2/ws)")
        self.assertEqual(report["physical_authority"], "disabled")


if __name__ == "__main__":
    unittest.main()
