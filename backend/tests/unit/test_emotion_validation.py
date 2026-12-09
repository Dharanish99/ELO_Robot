"""Unit tests — Emotion enum validation."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.ai.schemas import ELOResponse, EmotionEnum, IntentEnum


def test_all_valid_emotions():
    """All defined emotions must parse successfully."""
    valid = [
        "neutral", "happy", "excited", "curious", "thinking",
        "confused", "surprised", "sad", "playful", "sleepy", "angry", "scared"
    ]
    for emotion in valid:
        r = ELOResponse(text="Test.", emotion=emotion, intent="answer")
        assert r.emotion.value == emotion


def test_invalid_emotion_rejected():
    """Arbitrary emotion strings must be rejected by Pydantic."""
    with pytest.raises(ValidationError):
        ELOResponse(text="Test.", emotion="overwhelmed", intent="answer")


def test_empty_text_rejected():
    with pytest.raises(ValidationError):
        ELOResponse(text="", emotion="neutral", intent="answer")


def test_whitespace_only_text_rejected():
    with pytest.raises(ValidationError):
        ELOResponse(text="   ", emotion="neutral", intent="answer")


def test_default_emotion_is_neutral():
    r = ELOResponse(text="Hello!")
    assert r.emotion == EmotionEnum.NEUTRAL


def test_memory_candidate_type_validation():
    from app.ai.schemas import MemoryCandidate
    valid_types = [
        "preference", "interest", "learning_fact", "conversation_fact",
        "vocabulary", "goal", "personality_note", "parent_instruction"
    ]
    for t in valid_types:
        mc = MemoryCandidate(type=t, content="The child likes dinosaurs.", importance=0.7)
        assert mc.type == t


def test_invalid_memory_type_rejected():
    from app.ai.schemas import MemoryCandidate
    with pytest.raises(ValidationError):
        MemoryCandidate(type="secret_log", content="...", importance=0.5)


def test_importance_bounds():
    from app.ai.schemas import MemoryCandidate
    with pytest.raises(ValidationError):
        MemoryCandidate(type="interest", content="...", importance=1.5)
    with pytest.raises(ValidationError):
        MemoryCandidate(type="interest", content="...", importance=-0.1)
