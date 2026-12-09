"""
ELO AI Backend — Robot WebSocket Protocol Models
All message types exchanged between the Pi and the AI backend.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class BaseMessage(BaseModel):
    type: str


class HelloMessage(BaseModel):
    type: str = "hello"
    protocol: str = "1.0"
    robot_id: str
    session_id: str
    capabilities: Dict[str, bool] = Field(default_factory=dict)


class AudioStartMessage(BaseModel):
    type: str = "audio_start"
    request_id: str
    session_id: str
    encoding: str = "pcm_s16le"
    sample_rate: int = 16000
    channels: int = 1


class AudioEndMessage(BaseModel):
    type: str = "audio_end"
    request_id: str
    session_id: str


class RobotEventMessage(BaseModel):
    type: str = "robot_event"
    event: str
    timestamp: Optional[str] = None
    data: Dict[str, Any] = Field(default_factory=dict)


# ─────────────────────────────────────────────────────────────────────────────
# Outgoing messages (backend → Pi)
# ─────────────────────────────────────────────────────────────────────────────

class TranscriptFinalMessage(BaseModel):
    type: str = "transcript_final"
    request_id: str
    text: str
    engine: str
    fallback_used: bool = False
    confidence: Optional[float] = None


class ResponseStartMessage(BaseModel):
    type: str = "response_start"
    request_id: str
    text: str
    emotion: str = "neutral"
    intent: str = "answer"


class ResponseEndMessage(BaseModel):
    type: str = "response_end"
    request_id: str
    error: Optional[str] = None


class ErrorMessage(BaseModel):
    type: str = "error"
    request_id: Optional[str] = None
    code: str
    message: str


class AcknowledgeMessage(BaseModel):
    type: str = "acknowledge"
    session_id: str
    robot_id: str
    server_time: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


def parse_incoming_message(data: Dict[str, Any]) -> Optional[BaseMessage]:
    """Parse an incoming JSON message into the appropriate model."""
    msg_type = data.get("type", "")

    try:
        if msg_type == "hello":
            return HelloMessage(**data)
        elif msg_type == "audio_start":
            return AudioStartMessage(**data)
        elif msg_type == "audio_end":
            return AudioEndMessage(**data)
        elif msg_type == "robot_event":
            return RobotEventMessage(**data)
        else:
            return None  # Unknown type — caller decides how to handle
    except Exception:
        return None
