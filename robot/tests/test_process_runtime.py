import unittest
import time

from elo_runtime.contracts import IPCError, make_envelope, validate_envelope
from elo_runtime.supervisor import OfflineProcessHarness, ProcessRequestError


class ProcessRuntimeTests(unittest.TestCase):
    def test_ipc_rejects_oversize_payload_and_unknown_schema(self):
        with self.assertRaises(IPCError):
            make_envelope("command", {"blob": "x" * (64 * 1024)}, timestamp=1.0)
        message = make_envelope("health", {}, timestamp=1.0)
        message["schema_version"] = 2
        with self.assertRaises(IPCError):
            validate_envelope(message)

    def test_three_mock_processes_health_input_output_shutdown_and_restart(self):
        with OfflineProcessHarness(queue_capacity=4) as harness:
            self.assertEqual(set(harness.nodes), {"vision", "brain", "voice"})
            vision = harness.request("vision", "vision_frame", {
                "frame_timestamp": 1_790_000_000.0,
                "frame_size": [640, 480],
                "detections": [{"track_id": "p1", "bbox": [0.4, 0.1, 0.2, 0.6],
                                "confidence": 0.9}],
            })
            self.assertEqual(len(vision["observations"]), 1)
            self.assertIsNone(vision["observations"][0]["range_m"])
            self.assertEqual(vision["evidence"], "synthetic_or_replay")
            stale_sensor = {"front": {"distance_m": None, "timestamp": None, "valid": False},
                            "left": {"distance_m": 1.0, "timestamp": 1_790_000_000.0, "valid": True},
                            "right": {"distance_m": 1.0, "timestamp": 1_790_000_000.0, "valid": True}}
            target = {"timestamp": time.time(), "track_id": "p1", "range_m": 2.0,
                      "bearing_rad": 0.0, "range_velocity_mps": 0.0,
                      "bearing_velocity_rps": 0.0,
                      "covariance": [0.01, 0, 0, 0, 0, 0.01, 0, 0,
                                     0, 0, 0.01, 0, 0, 0, 0, 0.01],
                      "bbox": [0.4, 0.1, 0.2, 0.6], "confidence": 0.9,
                      "identity_confidence": 0.9, "range_confidence": 0.9,
                      "range_source": "synthetic"}
            brain = harness.request("brain", "brain_tick", {"follow": True, "target": target,
                                                              "sensors": stale_sensor})
            self.assertEqual(brain["planned"]["reason"], "front_sensor_unknown")
            self.assertEqual(brain["physical_authority"], "disabled")
            voice = harness.request("voice", "begin_turn", {})
            self.assertTrue(voice["turn_id"])
            old_generation = harness.nodes["voice"].generation
            health = harness.restart("voice")
            self.assertEqual(health["mode"], "offline_simulation")
            self.assertNotEqual(old_generation, harness.nodes["voice"].generation)

    def test_watchdog_restarts_failed_child_then_marks_it_degraded_at_limit(self):
        with OfflineProcessHarness(roles=("voice",), max_restarts=2) as harness:
            for expected_count in (1, 2):
                process = harness.nodes["voice"].process
                process.terminate()
                process.join(timeout=1.0)
                decision = harness.watchdog_check(timeout_s=0.5)["voice"]
                self.assertEqual(decision["status"], "restarted")
                self.assertEqual(decision["restart_count"], expected_count)
            process = harness.nodes["voice"].process
            process.terminate()
            process.join(timeout=1.0)
            decision = harness.watchdog_check(timeout_s=0.5)["voice"]
            self.assertEqual(decision["status"], "degraded")
            with self.assertRaisesRegex(ProcessRequestError, "degraded"):
                harness.request("voice", "health")


if __name__ == "__main__":
    unittest.main()
