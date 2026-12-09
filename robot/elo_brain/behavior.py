from __future__ import annotations

from dataclasses import dataclass
import time

from .contracts import BehaviourState


@dataclass(frozen=True)
class BehaviorSignals:
    safety_stop: bool = False
    stuck: bool = False
    conversation: bool = False
    greet: bool = False
    follow: bool = False
    target_visible: bool = False
    attention: bool = False
    reaction: bool = False
    rest: bool = False
    energy: float = 1.0


class BehaviorArbiter:
    """Deterministic local arbitration; social and locomotion behaviors compose."""

    PRIORITY = {
        "SafetyStop": 1000,
        "Stuck": 900,
        "Converse": 700,
        "Greet": 650,
        "PersonFollow": 600,
        "AttentionTrack": 500,
        "React": 450,
        "IdleObserve": 200,
        "Rest": 100,
    }

    def __init__(self, minimum_dwell_s: float = 0.35, incumbency_bonus: float = 25.0,
                 hysteresis: float = 15.0) -> None:
        self.minimum_dwell_s = max(0.0, float(minimum_dwell_s))
        self.incumbency_bonus = max(0.0, float(incumbency_bonus))
        self.hysteresis = max(0.0, float(hysteresis))
        self.current_primary = "IdleObserve"
        self.current_since = 0.0

    @staticmethod
    def _candidates(signals: BehaviorSignals) -> list[str]:
        if signals.safety_stop:
            return ["SafetyStop"]
        candidates: list[str] = []
        if signals.stuck:
            candidates.append("Stuck")
        if signals.conversation:
            candidates.append("Converse")
        if signals.greet:
            candidates.append("Greet")
        if signals.follow:
            candidates.append("PersonFollow")
        if signals.attention:
            candidates.append("AttentionTrack")
        if signals.reaction:
            candidates.append("React")
        if signals.rest or signals.energy <= 0.12:
            candidates.append("Rest")
        if not candidates:
            candidates.append("IdleObserve")
        return candidates

    def update(self, signals: BehaviorSignals, now: float | None = None,
               wall_timestamp: float | None = None) -> BehaviourState:
        timestamp = time.monotonic() if now is None else float(now)
        output_timestamp = time.time() if wall_timestamp is None else float(wall_timestamp)
        candidates = self._candidates(signals)
        scores = {name: float(self.PRIORITY[name]) for name in candidates}
        if self.current_primary in scores:
            scores[self.current_primary] += self.incumbency_bonus
        winner = max(candidates, key=lambda name: (scores[name], name == self.current_primary))
        elapsed = timestamp - self.current_since
        if not signals.safety_stop and winner != self.current_primary and elapsed < self.minimum_dwell_s:
            incumbent_score = float(self.PRIORITY.get(self.current_primary, 0))
            if scores[winner] < incumbent_score + self.hysteresis:
                winner = self.current_primary
        if winner != self.current_primary:
            self.current_primary = winner
            self.current_since = timestamp

        # Orthogonal capabilities stay active together; only urgent safety/stuck
        # conditions suppress requested translation.
        active = []
        if signals.safety_stop:
            active.append("SafetyStop")
        else:
            if signals.stuck:
                active.append("Stuck")
            if signals.conversation:
                active.append("Converse")
            if signals.greet:
                active.append("Greet")
            if signals.follow:
                active.append("PersonFollow")
            if signals.attention:
                active.append("AttentionTrack")
            if signals.reaction:
                active.append("React")
            if signals.rest or signals.energy <= 0.12:
                active.append("Rest")
            if not active:
                active.append("IdleObserve")
        motion_enabled = bool(
            signals.follow and signals.target_visible and not signals.safety_stop
            and not signals.stuck and signals.energy > 0.02
        )
        expression = "safety_stop" if signals.safety_stop else winner
        return BehaviourState(output_timestamp, winner, tuple(active), motion_enabled, expression)
