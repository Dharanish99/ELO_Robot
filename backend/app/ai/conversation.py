"""
ELO AI Backend — Conversation Context
Thin module re-exporting session and pipeline helpers for convenience.
Actual conversation management is in sessions/manager.py and core/pipeline.py.
"""

from app.sessions.manager import SessionManager
from app.core.pipeline import AudioPipeline

__all__ = ["SessionManager", "AudioPipeline"]
