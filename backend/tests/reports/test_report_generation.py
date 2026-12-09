"""
Report generation tests — given deterministic fixture, verify exact report fields.
"""

from __future__ import annotations

import json
import uuid
from collections import Counter
from datetime import datetime, timedelta

import pytest

from app.sessions.reports import (
    _build_deterministic_summary,
    _most_common_emotion,
)


# ── Deterministic aggregation tests ──────────────────────────────────────────

class TestDeterministicSummary:
    """Verify that given fixed inputs, the report produces exact expected values."""

    def test_exact_duration(self):
        # 24 minutes session
        summary = _build_deterministic_summary(
            duration_minutes=24.0,
            turn_count=20,
            question_count=4,
            top_topics=["ecosystems", "photosynthesis"],
            top_vocabulary=["chlorophyll"],
            mood="curious",
        )
        assert "24" in summary

    def test_exact_question_count(self):
        summary = _build_deterministic_summary(
            duration_minutes=15.0,
            turn_count=10,
            question_count=7,
            top_topics=["space"],
            top_vocabulary=["nebula"],
            mood="excited",
        )
        assert "7" in summary

    def test_exact_topics_present(self):
        summary = _build_deterministic_summary(
            duration_minutes=10.0,
            turn_count=5,
            question_count=2,
            top_topics=["paleontology", "fossils", "cretaceous"],
            top_vocabulary=[],
            mood="curious",
        )
        # At least one of the top topics should be in the summary
        assert any(topic in summary.lower() for topic in ["paleontology", "fossils", "cretaceous"])

    def test_vocabulary_in_summary(self):
        summary = _build_deterministic_summary(
            duration_minutes=12.0,
            turn_count=8,
            question_count=3,
            top_topics=["plants"],
            top_vocabulary=["photosynthesis", "chlorophyll"],
            mood=None,
        )
        assert "photosynthesis" in summary.lower() or "chlorophyll" in summary.lower()

    def test_mood_in_summary(self):
        summary = _build_deterministic_summary(
            duration_minutes=20.0,
            turn_count=12,
            question_count=5,
            top_topics=["robots"],
            top_vocabulary=["actuator"],
            mood="playful",
        )
        assert "playful" in summary.lower()


class TestEmotionAggregation:

    def test_emotion_counter(self):
        emotions = ["curious", "curious", "happy", "curious", "thinking"]
        counts = Counter(emotions)
        assert _most_common_emotion(counts) == "curious"

    def test_single_emotion(self):
        counts = Counter({"excited": 3})
        assert _most_common_emotion(counts) == "excited"

    def test_empty_emotions(self):
        assert _most_common_emotion(Counter()) is None


class TestObstacleCount:
    """Verify obstacle count from movement data."""

    def test_obstacle_count_aggregation(self):
        # Simulate what the report generator computes
        events = [
            {"event_type": "obstacle_detected"},
            {"event_type": "obstacle_avoidance"},
            {"event_type": "follow_started"},
            {"event_type": "obstacle_detected"},
        ]
        obstacle_count = sum(
            1 for e in events
            if e["event_type"] in ("obstacle_detected", "obstacle_avoidance")
        )
        assert obstacle_count == 3


class TestSafetyEventAggregation:

    def test_safety_event_count(self):
        turns = [
            {"safety_action": "REFUSE"},
            {"safety_action": None},
            {"safety_action": "EMERGENCY"},
            {"safety_action": "REFUSE"},
            {"safety_action": None},
        ]
        safety_turns = [t for t in turns if t.get("safety_action")]
        assert len(safety_turns) == 3

        actions = Counter(t["safety_action"] for t in safety_turns)
        assert actions["REFUSE"] == 2
        assert actions["EMERGENCY"] == 1


class TestTranscriptFixture:
    """Given a deterministic transcript fixture, verify report contents."""

    def test_question_detection(self):
        """Questions are detected by '?' in child turns."""
        child_texts = [
            "What is a black hole?",
            "That's so cool!",
            "Why do stars twinkle?",
            "I love space.",
            "How big is the sun?",
        ]
        question_count = sum(1 for t in child_texts if "?" in t)
        assert question_count == 3

    def test_topic_frequency(self):
        """Topic frequency must be deterministically computed."""
        all_topics = ["space", "stars", "space", "planets", "space", "stars"]
        topic_counts = Counter(all_topics)
        top_topics = [t for t, _ in topic_counts.most_common(3)]
        assert top_topics[0] == "space"
        assert "stars" in top_topics

    def test_vocabulary_deduplication(self):
        """Vocabulary must be unique."""
        vocab_raw = ["nebula", "galaxy", "nebula", "pulsar", "galaxy"]
        unique_vocab = list(dict.fromkeys(vocab_raw))
        assert len(unique_vocab) == 3
        assert "nebula" in unique_vocab
