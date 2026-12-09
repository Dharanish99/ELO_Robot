"""
ELO AI Backend — Session Manager
Creates, tracks, and ends conversation sessions.
"""

from __future__ import annotations

import uuid
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Deque, Dict, List, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import SessionRecord, TurnRecord, get_session_factory
from app.core.logging_setup import get_logger

logger = get_logger(__name__)

_MAX_RECENT_TURNS = 50  # Max turns stored in memory per session


class _LiveSession:
    """In-memory live session state."""

    def __init__(
        self,
        session_id: str,
        robot_id: str,
        report_visible: bool = True,
    ) -> None:
        self.session_id = session_id
        self.robot_id = robot_id
        self.started_at = datetime.now(timezone.utc)
        self.ended_at: Optional[datetime] = None
        self.report_visible = report_visible
        self.recent_turns: Deque[dict] = deque(maxlen=_MAX_RECENT_TURNS)
        self.turn_count = 0
        self.question_count = 0


class SessionManager:
    """
    Manages live session state and persists turns to the database.
    """

    def __init__(self) -> None:
        self._sessions: Dict[str, _LiveSession] = {}

    async def create_session(
        self,
        robot_id: str,
        report_visible: bool = True,
    ) -> str:
        """Create a new session. Returns session_id."""
        session_id = str(uuid.uuid4())
        live = _LiveSession(session_id, robot_id, report_visible)

        # Persist to database
        factory = get_session_factory()
        async with factory() as db:
            record = SessionRecord(
                id=session_id,
                robot_id=robot_id,
                started_at=live.started_at,
                mode="INTERACTING",
                report_visible=report_visible,
                created_at=datetime.now(timezone.utc),
            )
            db.add(record)
            await db.commit()

        # Do not retain a live session when persistence fails during creation.
        self._sessions[session_id] = live
        logger.info("Session created", session_id=session_id, robot_id=robot_id)
        return session_id

    async def end_session(self, session_id: str) -> Optional[float]:
        """End a session. Returns duration in seconds."""
        live = self._sessions.get(session_id)
        if not live:
            logger.warning("end_session: session not found", session_id=session_id)
            return None

        live.ended_at = datetime.now(timezone.utc)
        duration = (live.ended_at - live.started_at).total_seconds()

        factory = get_session_factory()
        async with factory() as db:
            from sqlalchemy import update  # noqa: PLC0415
            from app.core.database import SessionRecord  # noqa: PLC0415
            await db.execute(
                update(SessionRecord)
                .where(SessionRecord.id == session_id)
                .values(ended_at=live.ended_at, duration_seconds=duration)
            )
            await db.commit()

        logger.info("Session ended", session_id=session_id, duration_seconds=round(duration, 1))
        return duration

    async def add_turn(
        self,
        session_id: str,
        speaker: str,
        text: str,
        emotion: Optional[str] = None,
        intent: Optional[str] = None,
        topics: Optional[List[str]] = None,
        vocabulary: Optional[List[str]] = None,
        stt_engine: Optional[str] = None,
        stt_latency_ms: Optional[float] = None,
        llm_latency_ms: Optional[float] = None,
        tts_latency_ms: Optional[float] = None,
        fallback_used: bool = False,
        safety_action: Optional[str] = None,
    ) -> str:
        """Record a conversation turn. Returns turn_id."""
        import json  # noqa: PLC0415

        live = self._sessions.get(session_id)
        turn_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)

        turn_dict = {
            "id": turn_id,
            "speaker": speaker,
            "text": text,
            "emotion": emotion,
            "intent": intent,
            "topics": topics or [],
            "vocabulary": vocabulary or [],
        }

        if live:
            live.recent_turns.append(turn_dict)
            live.turn_count += 1
            # Heuristic: count questions from child
            if speaker == "child" and "?" in text:
                live.question_count += 1

        # Persist to DB only if report_visible
        if not live or live.report_visible:
            factory = get_session_factory()
            async with factory() as db:
                record = TurnRecord(
                    id=turn_id,
                    session_id=session_id,
                    timestamp=now,
                    speaker=speaker,
                    text=text,
                    emotion=emotion,
                    intent=intent,
                    topics_json=json.dumps(topics or []),
                    vocabulary_json=json.dumps(vocabulary or []),
                    stt_engine=stt_engine,
                    stt_latency_ms=stt_latency_ms,
                    llm_latency_ms=llm_latency_ms,
                    tts_latency_ms=tts_latency_ms,
                    fallback_used=fallback_used,
                    safety_action=safety_action,
                )
                db.add(record)
                await db.commit()

        return turn_id

    def get_recent_turns(
        self,
        session_id: str,
        max_turns: int = 10,
    ) -> List[dict]:
        """Return the most recent N turns for prompt context."""
        live = self._sessions.get(session_id)
        if not live:
            return []
        turns = list(live.recent_turns)
        return turns[-max_turns:]

    def get_live_session(self, session_id: str) -> Optional[_LiveSession]:
        return self._sessions.get(session_id)

    def get_active_sessions(self) -> List[dict]:
        active = []
        for sid, live in self._sessions.items():
            if live.ended_at is None:
                active.append({
                    "session_id": sid,
                    "robot_id": live.robot_id,
                    "started_at": live.started_at.isoformat(),
                    "turn_count": live.turn_count,
                })
        return active
