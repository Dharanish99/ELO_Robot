import unittest

from elo_brain.affect import AffectEngine
from elo_brain.behavior import BehaviorArbiter, BehaviorSignals


class AffectBehaviorTimelineTests(unittest.TestCase):
    def test_event_sequence_changes_drives_and_surprise_decays(self):
        affect = AffectEngine(initial={"social": 0.2, "stimulation": 0.1, "confidence": 0.5, "energy": 0.7})
        initial = affect.snapshot()
        t = 0.0
        for event in ("person_visible", "conversation", "obstacle", "failure", "follow_success", "ignored"):
            affect.event(event, now=t)
            state = affect.step(dt=0.25, now=t + 0.25)
            t += 0.25
        event_state = state
        for _ in range(24):
            state = affect.step(dt=0.25, now=t + 0.25)
            t += 0.25
        self.assertNotEqual(initial.social, event_state.social)
        self.assertNotEqual(initial.confidence, event_state.confidence)
        self.assertLess(state.surprise, event_state.surprise)
        self.assertTrue(0.0 <= state.energy <= 1.0)

    def test_behavior_dwell_idle_rest_composition_and_stop_priority(self):
        arbiter = BehaviorArbiter(minimum_dwell_s=0.35)
        conversation = arbiter.update(BehaviorSignals(conversation=True), now=0.0, wall_timestamp=100.0)
        self.assertEqual(conversation.primary, "Converse")
        brief_gap = arbiter.update(BehaviorSignals(), now=0.1, wall_timestamp=100.1)
        self.assertEqual(brief_gap.primary, "Converse")
        self.assertIn("IdleObserve", brief_gap.active)
        settled_gap = arbiter.update(BehaviorSignals(), now=0.5, wall_timestamp=100.5)
        self.assertEqual(settled_gap.primary, "IdleObserve")
        resting = arbiter.update(BehaviorSignals(energy=0.1, rest=True), now=1.0, wall_timestamp=101.0)
        self.assertEqual(resting.primary, "Rest")
        stopped = arbiter.update(BehaviorSignals(safety_stop=True, follow=True), now=1.01, wall_timestamp=101.01)
        self.assertEqual(stopped.primary, "SafetyStop")
        self.assertFalse(stopped.motion_enabled)

    def test_ten_minute_idle_does_not_create_events_and_rest_recovers_energy(self):
        affect = AffectEngine(initial={"social": 0.05, "stimulation": 0.03, "confidence": 0.5, "energy": 0.10})
        arbiter = BehaviorArbiter()
        initial_event_at = affect.last_event_at
        state = None
        for index in range(2400):
            now = index * 0.25
            state = affect.step(dt=0.25, now=now, resting=True)
            behavior = arbiter.update(BehaviorSignals(rest=True, energy=state.energy),
                                      now=now, wall_timestamp=1_790_000_000.0 + now)
            if now >= arbiter.minimum_dwell_s:
                self.assertEqual(behavior.primary, "Rest")
        self.assertIsNone(initial_event_at)
        self.assertIsNone(affect.last_event_at)
        self.assertGreater(state.energy, 0.10)
        self.assertLessEqual(state.energy, 1.0)


if __name__ == "__main__":
    unittest.main()
