"""
Shared pytest fixtures for ELO AI Backend tests.
"""

from __future__ import annotations

import asyncio
import os
import pytest

# Set test environment before any app imports
os.environ["DEV_MODE"] = "true"
os.environ["ROBOT_DEVICE_TOKEN"] = "test-token-12345"
os.environ["GROQ_API_KEY"] = "test-key"
os.environ["GROQ_MODEL"] = "llama-3.1-8b-instant"
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
os.environ["LOG_LEVEL"] = "WARNING"



@pytest.fixture
def safety_knowledge_path() -> str:
    """Return the path to the safety knowledge directory."""
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "knowledge", "safety")


@pytest.fixture
def sample_pcm_silence() -> bytes:
    """256ms of silence as PCM S16LE 16kHz mono."""
    import numpy as np
    samples = np.zeros(16000 // 4, dtype=np.int16)  # 250ms
    return samples.tobytes()


@pytest.fixture
def sample_pcm_noise() -> bytes:
    """256ms of random noise as PCM S16LE 16kHz mono — simulates speech."""
    import numpy as np
    rng = np.random.default_rng(42)
    samples = (rng.random(16000 // 4) * 32767 * 0.5).astype(np.int16)
    return samples.tobytes()
