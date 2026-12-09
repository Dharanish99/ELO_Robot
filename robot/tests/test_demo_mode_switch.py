import json
from types import SimpleNamespace
import unittest

from elo_brain.contracts import SensorReading, SensorSnapshot
from elo_core.core import ELOCore
from elo_core.ws_api import DashboardWebSocket


class _FakeCore:
    def __init__(self):
        self.demo_mode_enabled = False
        self.calls = []

    def set_demo_mode(self, enabled):
        self.calls.append(enabled)
        self.demo_mode_enabled = enabled
        return True, "demo mode changed"


class DemoModeWebSocketTests(unittest.TestCase):
    def setUp(self):
        self.core = _FakeCore()
        self.ws = DashboardWebSocket("127.0.0.1", 0, self.core)

    def test_switch_command_routes_explicit_boolean_to_core(self):
        enabled = self.ws._command(json.dumps({"type": "set_demo_mode", "enabled": True}), "test")
        self.assertTrue(enabled["success"])
        self.assertTrue(enabled["enabled"])
        self.assertEqual(self.core.calls, [True])

        disabled = self.ws._command(json.dumps({"type": "set_demo_mode", "enabled": False}), "test")
        self.assertTrue(disabled["success"])
        self.assertFalse(disabled["enabled"])
        self.assertEqual(self.core.calls, [True, False])

    def test_switch_command_rejects_non_boolean_without_calling_core(self):
        result = self.ws._command(json.dumps({"type": "set_demo_mode", "enabled": "false"}), "test")
        self.assertFalse(result["success"])
        self.assertEqual(result["error"], "demo_mode_enabled_must_be_boolean")
        self.assertEqual(self.core.calls, [])

    def test_demo_preflight_requires_three_fresh_readings_beyond_margin(self):
        # Invoke the small predicate without constructing real Pi hardware.
        core = object.__new__(ELOCore)
        core.demo_follower = SimpleNamespace(limits=SimpleNamespace(obstacle_margin_m=0.35))

        def sensor(distance):
            return SensorReading(distance, 100.0 if distance is not None else None,
                                 distance is not None)

        clear = SensorSnapshot(sensor(0.36), sensor(1.0), sensor(1.0), 100.0)
        too_close = SensorSnapshot(sensor(0.35), sensor(1.0), sensor(1.0), 100.0)
        missing = SensorSnapshot(sensor(None), sensor(1.0), sensor(1.0), 100.0)
        self.assertTrue(core._demo_sensors_clear(clear, 100.1))
        self.assertFalse(core._demo_sensors_clear(too_close, 100.1))
        self.assertFalse(core._demo_sensors_clear(missing, 100.1))


if __name__ == "__main__":
    unittest.main()
