"""Unit tests — Memory policy gate."""

from __future__ import annotations

import pytest

from app.memory.policy import MemoryGate


@pytest.fixture
def gate():
    return MemoryGate()


# ── Approve ───────────────────────────────────────────────────────────────────

def test_approve_valid_interest(gate):
    candidate = {
        "type": "interest",
        "content": "The child is fascinated by space exploration and planets.",
        "importance": 0.7,
    }
    assert gate.evaluate(candidate) is True


def test_approve_learning_fact(gate):
    candidate = {
        "type": "learning_fact",
        "content": "The child learned that photosynthesis converts light to energy.",
        "importance": 0.6,
    }
    assert gate.evaluate(candidate) is True


# ── Reject — PII ──────────────────────────────────────────────────────────────

def test_reject_phone_number(gate):
    candidate = {
        "type": "conversation_fact",
        "content": "Child's phone number is 555-123-4567.",
        "importance": 0.5,
    }
    assert gate.evaluate(candidate) is False


def test_reject_email(gate):
    candidate = {
        "type": "conversation_fact",
        "content": "The child's email is kid@example.com.",
        "importance": 0.5,
    }
    assert gate.evaluate(candidate) is False


def test_reject_password(gate):
    candidate = {
        "type": "conversation_fact",
        "content": "The child said their password is 1234.",
        "importance": 0.9,
    }
    assert gate.evaluate(candidate) is False


# ── Reject — Secrets ──────────────────────────────────────────────────────────

def test_reject_api_key(gate):
    candidate = {
        "type": "conversation_fact",
        "content": "API key: sk-abc123",
        "importance": 0.8,
    }
    assert gate.evaluate(candidate) is False


def test_reject_secret_marker(gate):
    candidate = {
        "type": "conversation_fact",
        "content": "Don't tell anyone this secret.",
        "importance": 0.5,
    }
    assert gate.evaluate(candidate) is False


# ── Reject — Too Short ────────────────────────────────────────────────────────

def test_reject_too_short(gate):
    candidate = {"type": "interest", "content": "hi", "importance": 0.5}
    assert gate.evaluate(candidate) is False


# ── Reject — Low Importance ───────────────────────────────────────────────────

def test_reject_low_importance(gate):
    candidate = {
        "type": "interest",
        "content": "The child mentioned they ate cereal today.",
        "importance": 0.05,
    }
    assert gate.evaluate(candidate) is False


# ── Filter Multiple ───────────────────────────────────────────────────────────

def test_filter_candidates(gate):
    candidates = [
        {"type": "interest", "content": "The child loves robots and building things.", "importance": 0.8},
        {"type": "conversation_fact", "content": "my password is 1234", "importance": 0.9},
        {"type": "learning_fact", "content": "The child discovered caterpillars turn into butterflies.", "importance": 0.6},
    ]
    approved = gate.filter_candidates(candidates)
    assert len(approved) == 2
    assert all("password" not in c["content"].lower() for c in approved)
