import unittest

from elo_brain.capabilities import CapabilityRegistry
from elo_brain.replay import BoundedSessionRecorder


class LifecycleReplayTests(unittest.TestCase):
    def test_capability_dependencies_have_grace_and_deduplicated_owners(self):
        registry = CapabilityRegistry({"following": ("vision", "obstacle_avoidance")}, grace_s=20.0)
        started = registry.acquire("following", owner="dashboard", now=0.0)
        self.assertEqual(set(started), {"vision", "obstacle_avoidance", "following"})
        self.assertEqual(registry.acquire("following", owner="dashboard", now=1.0), ())
        registry.release("following", owner="dashboard", now=2.0)
        self.assertEqual(registry.expire(now=21.9), ())
        stopped = registry.expire(now=22.0)
        self.assertEqual(set(stopped), {"following", "obstacle_avoidance", "vision"})

    def test_bounded_recorder_keeps_newest_events_and_reports_drops(self):
        recorder = BoundedSessionRecorder(max_events=2)
        recorder.record("target", {"id": "a"}, timestamp=1.0)
        recorder.record("motion", {"v": 0.1}, timestamp=2.0)
        recorder.record("health", {"rss": 100}, timestamp=3.0)
        events = recorder.snapshot()
        self.assertEqual([event.sequence for event in events], [2, 3])
        self.assertEqual(recorder.dropped_events, 1)


if __name__ == "__main__":
    unittest.main()
