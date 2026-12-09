"""
ELO AI Backend — Robot Events Router
HTTP endpoint for telemetry and physical robot events from Raspberry Pi.
POST /api/robot/events
"""

from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, timezone
from typing import Any, Deque, Dict, List, Optional

from fastapi import APIRouter, Request, status
from pydantic import BaseModel, Field

from app.core.logging_setup import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/robot", tags=["robot"])

# In-memory bounded cache for recent events
_recent_events: Deque[Dict[str, Any]] = deque(maxlen=200)


class RobotEvent(BaseModel):
    robot_id: Optional[str] = Field(default="elo-01", description="Identifier of the emitting robot")
    event: str = Field(..., description="Event type, e.g. obstacle_detected, mode_changed")
    session_id: Optional[str] = Field(default=None, description="Active session ID if available")
    timestamp: Optional[str] = Field(default=None, description="ISO timestamp of the event")
    data: Optional[Dict[str, Any]] = Field(default_factory=dict, description="Event payload data")


class RobotEventResponse(BaseModel):
    status: str = "accepted"
    event: str
    received_at: str


@router.post(
    "/events",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=RobotEventResponse,
    summary="Ingest physical robot event",
)
async def post_robot_event(
    event: RobotEvent,
    request: Request,
) -> RobotEventResponse:
    """
    Ingests physical robot events (obstacle detection, mode changes, battery, vision).
    Events update in-memory robot state and are persisted to the database.
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    record = {
        "robot_id": event.robot_id,
        "event": event.event,
        "session_id": event.session_id,
        "timestamp": event.timestamp or now_iso,
        "data": event.data or {},
        "received_at": now_iso,
    }
    _recent_events.append(record)

    logger.info(
        "Received HTTP robot event",
        event_type=event.event,
        robot_id=event.robot_id,
        session_id=event.session_id,
    )

    # 1. Dispatch to RobotEventHandler
    try:
        from app.main import get_event_handler  # noqa: PLC0415
        event_handler = get_event_handler()
        await event_handler.handle(
            event_type=event.event,
            session_id=event.session_id,
            data=event.data or {},
        )
    except Exception as exc:
        logger.warning("Failed to dispatch to RobotEventHandler", error=str(exc))

    # 2. Forward to SessionManager if registered
    session_mgr = getattr(request.app.state, "session_manager", None)
    if session_mgr:
        for hook in ("record_robot_event", "ingest_robot_event", "handle_event"):
            fn = getattr(session_mgr, hook, None)
            if callable(fn):
                try:
                    res = fn(event)
                    if asyncio.iscoroutine(res):
                        await res
                except Exception as exc:
                    logger.debug("SessionManager event hook failed", error=str(exc))
                break

    return RobotEventResponse(
        status="accepted",
        event=event.event,
        received_at=now_iso,
    )


@router.get(
    "/events/recent",
    response_model=List[Dict[str, Any]],
    summary="List recent robot events",
)
@router.get(
    "/events",
    response_model=List[Dict[str, Any]],
    summary="List recent robot events",
)
async def get_recent_events(limit: int = 50) -> List[Dict[str, Any]]:
    """Return the most recent robot events from memory buffer."""
    events = list(_recent_events)
    return events[-limit:]
