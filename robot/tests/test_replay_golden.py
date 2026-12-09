import json
import tempfile
import unittest
from pathlib import Path

from elo_brain.golden import run_golden_suite
from elo_brain.replay import BoundedSessionRecorder, read_jsonl
from elo_brain.replay_runtime import BrainReplayRuntime
from tools.replay_session import run


class ReplayGoldenTests(unittest.TestCase):
    def test_all_sixteen_scenarios_execute_shared_brain_and_keep_physical_gate_disabled(self):
        suite = run_golden_suite()
        self.assertEqual(suite["scenario_count"], 16)
        self.assertTrue(all(item["classification"] == "SIMULATED PASS" for item in suite["results"]))
        self.assertTrue(all(all(item["checks"].values()) for item in suite["results"]))
        by_name = {item["scenario"]: item for item in suite["results"]}
        self.assertEqual(by_name["unknown_ultrasonic"]["metrics"]["unknown_sensor_forward_violations"], 0)
        self.assertEqual(by_name["barge_in_cancel"]["metrics"]["stale_audio_delivered_after_cancel"], 0)
        self.assertEqual(by_name["low_stimulation_idle"]["last_behavior"], "Rest")
        self.assertEqual(by_name["backend_unavailable"]["physical_authority"], "disabled")
        self.assertIsNone(by_name["low_stimulation_idle"]["metrics"]["rss_bytes"])

    def test_session_replay_reexecutes_brain_and_returns_safety_outputs(self):
        recorder = BoundedSessionRecorder()
        stamp = 1_790_000_000.0
        runtime = BrainReplayRuntime()
        bbox = (0.4, 0.1, 0.2, 0.7)
        record = {"sequence": 1, "timestamp": stamp, "event_type": "observation",
                  "payload": {"targets": [{"track_id": "a", "bbox": bbox}],
                              "follow": True,
                              "sensors": {"front": {"distance_m": None, "valid": False}}}}
        recorder.record("observation", record["payload"], timestamp=stamp)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "session.jsonl"
            recorder.write_jsonl(path)
            # The persisted recorder envelope is re-read and passed through the same replay entrypoint.
            report = run(read_jsonl(path))
        self.assertEqual(report["input_observations"], 1)
        self.assertEqual(report["outputs"][0]["physical_authority"], "disabled")
        self.assertEqual(report["outputs"][0]["planned"]["reason"], "front_sensor_unknown")


if __name__ == "__main__":
    unittest.main()
