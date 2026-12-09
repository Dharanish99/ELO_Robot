import unittest
import time

from elo_brain.behavior import BehaviorArbiter, BehaviorSignals
from elo_brain.expression import ExpressionDirector


class BehaviorExpressionTests(unittest.TestCase):
    def test_conversation_can_compose_with_following(self):
        arbiter = BehaviorArbiter()
        state = arbiter.update(BehaviorSignals(conversation=True, follow=True, target_visible=True), now=1.0)
        self.assertIn("Converse", state.active)
        self.assertIn("PersonFollow", state.active)
        self.assertGreater(state.timestamp, 1_000_000_000)

    def test_safety_stop_overrides_all_behavior_requests(self):
        state = BehaviorArbiter().update(
            BehaviorSignals(safety_stop=True, conversation=True, follow=True, target_visible=True), now=1.0
        )
        self.assertEqual(state.primary, "SafetyStop")
        self.assertEqual(state.motion_enabled, False)

    def test_transient_expression_expires_to_conversation_and_unknown_uses_affect(self):
        director = ExpressionDirector()
        director.set_affect_baseline("happy", now=0.0)
        director.request("thinking", layer="conversation", source="voice", now=0.0)
        director.request("surprise", layer="transient", source="react", now=0.2, ttl_s=1.0)
        self.assertEqual(director.effective(now=0.5).segment, "surprise")
        self.assertEqual(director.effective(now=1.5).segment, "thinking")
        director.clear("voice")
        director.request("not-a-face-segment", layer="conversation", source="backend", now=2.0)
        self.assertEqual(director.effective(now=2.0).segment, "happy_bounce")


if __name__ == "__main__":
    unittest.main()
