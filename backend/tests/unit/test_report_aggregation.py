"""Unit tests — Report aggregation (deterministic)."""

from __future__ import annotations

from collections import Counter

import pytest

from app.sessions.reports import _build_deterministic_summary, _most_common_emotion


def test_most_common_emotion_basic():
    counts = Counter({"curious": 5, "happy": 3, "neutral": 2})
    assert _most_common_emotion(counts) == "curious"


def test_most_common_emotion_empty():
    assert _most_common_emotion(Counter()) is None


def test_summary_includes_duration():
    summary = _build_deterministic_summary(
        duration_minutes=24.0,
        turn_count=10,
        question_count=4,
        top_topics=["ecosystems", "photosynthesis"],
        top_vocabulary=["chlorophyll"],
        mood="curious",
    )
    assert "24" in summary


def test_summary_includes_topics():
    summary = _build_deterministic_summary(
        duration_minutes=15.0,
        turn_count=8,
        question_count=2,
        top_topics=["dinosaurs", "fossils"],
        top_vocabulary=["paleontology"],
        mood="excited",
    )
    assert "dinosaurs" in summary.lower()


def test_summary_includes_question_count():
    summary = _build_deterministic_summary(
        duration_minutes=10.0,
        turn_count=5,
        question_count=3,
        top_topics=["space"],
        top_vocabulary=["nebula", "galaxy"],
        mood="curious",
    )
    assert "3" in summary
    assert "question" in summary.lower()


def test_summary_with_no_topics():
    summary = _build_deterministic_summary(
        duration_minutes=5.0,
        turn_count=3,
        question_count=0,
        top_topics=[],
        top_vocabulary=[],
        mood=None,
    )
    assert len(summary) > 10


def test_summary_mood_included():
    summary = _build_deterministic_summary(
        duration_minutes=20.0,
        turn_count=6,
        question_count=2,
        top_topics=["oceans"],
        top_vocabulary=["bioluminescence"],
        mood="curious",
    )
    assert "curious" in summary.lower()


def test_short_session():
    summary = _build_deterministic_summary(
        duration_minutes=0.5,  # Less than 1 minute
        turn_count=2,
        question_count=1,
        top_topics=[],
        top_vocabulary=[],
        mood=None,
    )
    assert "brief" in summary.lower() or "interaction" in summary.lower()
