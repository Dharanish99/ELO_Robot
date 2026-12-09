"""Unit tests — Dynamic prompt builder."""

from __future__ import annotations

import pytest

from app.ai.prompts import build_prompt
from app.core.state import RobotState, PhysicalMode


def test_prompt_has_system_message():
    messages = build_prompt(
        user_message="What is a black hole?",
        recent_turns=[],
        memories=[],
    )
    assert messages[0]["role"] == "system"
    assert len(messages[0]["content"]) > 100


def test_prompt_includes_elo_identity():
    messages = build_prompt(
        user_message="Hello",
        recent_turns=[],
        memories=[],
    )
    system_content = messages[0]["content"]
    assert "ELO" in system_content
    assert "robot" in system_content.lower()


def test_prompt_includes_safety_policy():
    messages = build_prompt(
        user_message="Hello",
        recent_turns=[],
        memories=[],
    )
    system_content = messages[0]["content"]
    assert "SAFETY" in system_content.upper()


def test_prompt_includes_output_schema():
    messages = build_prompt(
        user_message="Hello",
        recent_turns=[],
        memories=[],
    )
    system_content = messages[0]["content"]
    assert "emotion" in system_content
    assert "memory_candidates" in system_content


def test_prompt_includes_user_message():
    user_msg = "Tell me about the ocean."
    messages = build_prompt(
        user_message=user_msg,
        recent_turns=[],
        memories=[],
    )
    # Last message must be from user
    assert messages[-1]["role"] == "user"
    assert messages[-1]["content"] == user_msg


def test_prompt_includes_memories():
    memories = [
        {"type": "interest", "content": "The child loves dinosaurs.", "importance": 0.8},
    ]
    messages = build_prompt(
        user_message="What did dinosaurs eat?",
        recent_turns=[],
        memories=memories,
    )
    system_content = messages[0]["content"]
    assert "dinosaurs" in system_content.lower()


def test_prompt_includes_recent_turns():
    turns = [
        {"speaker": "child", "text": "I like space."},
        {"speaker": "elo", "text": "Space is incredible!"},
    ]
    messages = build_prompt(
        user_message="What is a black hole?",
        recent_turns=turns,
        memories=[],
    )
    # Should have: system + 2 history turns + current user message
    assert len(messages) == 4
    assert messages[1]["role"] == "user"
    assert messages[2]["role"] == "assistant"


def test_prompt_includes_robot_context():
    state = RobotState()
    state.physical_mode = PhysicalMode.FOLLOWING
    messages = build_prompt(
        user_message="Hi",
        recent_turns=[],
        memories=[],
        robot_state=state,
    )
    system_content = messages[0]["content"]
    assert "FOLLOWING" in system_content


def test_prompt_includes_safety_context():
    messages = build_prompt(
        user_message="My knee hurts",
        recent_turns=[],
        memories=[],
        safety_context="This is a medical topic. General info only.",
    )
    system_content = messages[0]["content"]
    assert "medical" in system_content.lower()


def test_prompt_rebuilt_each_call():
    """Two calls with different data must produce different prompts."""
    m1 = build_prompt("Hello", [], [])
    m2 = build_prompt("Tell me about Mars", [], [{"type": "interest", "content": "loves space", "importance": 0.9}])
    # System content differs because memories differ
    assert m1[0]["content"] != m2[0]["content"]
