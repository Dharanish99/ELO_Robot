"""
ELO AI Backend — Robot Event Handlers
Processes events received from the Raspberry Pi over WebSocket.
Unknown events are safely ignored and logged.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional

from app.core.database import RobotEventRecord, get_session_factory
from app.core.logging_setup import get_logger
from app.core.state import PhysicalMode, RobotState

logger = get_logger(__name__)

# All supported event types
SUPPORTED_EVENTS = {
    "session_started",
    "session_ended",
    "mode_changed",
    "target_selected",
    "target_lost",
    "target_reacquired",
    "obstacle_detected",
    "obstacle_avoidance",
    "safety_stop",
    "follow_started",
    "follow_stopped",
    "interaction_started",
    "interaction_ended",
    "backend_connected",
    "backend_disconnected",
}


class RobotEventHandler:
    """
    Handles incoming robot events from the Pi.
    Updates robot state and persists events to the database.
    """

    def __init__(self, robot_state: RobotState) -> None:
        self._state = robot_state

    async def handle(
        self,
        event_type: str,
        session_id: Optional[str],
        data: Optional[Dict[str, Any]],
    ) -> None:
        """
        Process a robot event.
        Unknown events are logged and ignored — not an error.
        """
        if event_type not in SUPPORTED_EVENTS:
            logger.debug(
                "Received unknown robot event type, ignoring",
                event_type=event_type,
            )
            return

        logger.info("Robot event received", event_type=event_type, session_id=session_id)

        # ── Update robot state ─────────────────────────────────────────────────
        await self._update_state(event_type, data or {})

        # ── Persist to database ────────────────────────────────────────────────
        await self._persist_event(event_type, session_id, data or {})

    async def _update_state(self, event_type: str, data: dict) -> None:
        """Update the RobotState singleton based on the event."""
        try:
            if event_type == "mode_changed":
                mode_str = data.get("mode", "").upper()
                try:
                    self._state.physical_mode = PhysicalMode(mode_str)
                except ValueError:
                    logger.warning("Unknown physical mode", mode=mode_str)

            elif event_type == "target_selected":
                self._state.target_acquired = True
                self._state.person_detected = True

            elif event_type == "target_lost":
                self._state.target_acquired = False

            elif event_type == "target_reacquired":
                self._state.target_acquired = True

            elif event_type == "obstacle_detected":
                self._state.obstacle_detected = True

            elif event_type in ("obstacle_avoidance", "safety_stop"):
                self._state.obstacle_detected = True

            elif event_type == "follow_started":
                self._state.physical_mode = PhysicalMode.FOLLOWING

            elif event_type == "follow_stopped":
                self._state.physical_mode = PhysicalMode.STOPPED
                self._state.target_acquired = False

            elif event_type == "interaction_started":
                self._state.person_detected = True

        except Exception as exc:
            logger.error("Failed to update robot state", event_type=event_type, error=str(exc))

    async def _persist_event(
        self,
        event_type: str,
        session_id: Optional[str],
        data: dict,
    ) -> None:
        """Persist the event to robot_events table."""
        import json  # noqa: PLC0415

        try:
            factory = get_session_factory()
            async with factory() as db:
                record = RobotEventRecord(
                    id=str(uuid.uuid4()),
                    session_id=session_id,
                    timestamp=datetime.now(timezone.utc),
                    event_type=event_type,
                    payload_json=json.dumps(data),
                )
                db.add(record)
                await db.commit()
        except Exception as exc:
            # Database failure must not crash the event handling
            logger.error("Failed to persist robot event", error=str(exc), event_type=event_type)
