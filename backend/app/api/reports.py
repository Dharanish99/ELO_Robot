"""
ELO AI Backend — Reports REST API
GET /api/reports?limit=15
GET /api/reports/{report_id}
GET /api/session/current
GET /api/restrictions
POST /api/restrictions
POST /api/privacy/visibility
POST /api/privacy/mute
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.database import ReportRecord, SessionRecord, TurnRecord, get_session_factory
from app.core.logging_setup import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api")

# In-memory settings for daily limit & privacy states
_daily_limit_minutes: int = 45
_privacy_exclude_from_report: bool = False
_privacy_mute_mic: bool = False


# ─────────────────────────────────────────────────────────────────────────────
# Response Models (Compatible with both ELO_Dashboard and Backend API specs)
# ─────────────────────────────────────────────────────────────────────────────

class ReportSummary(BaseModel):
    id: str
    date: Optional[str] = None
    startedAt: Optional[str] = None
    endedAt: Optional[str] = None
    durationMinutes: float = 0.0
    distanceFollowedMeters: Optional[float] = None
    obstaclesAvoided: int = 0
    questionsAsked: int = 0
    questions: int = 0
    vocabularyLearned: List[str] = Field(default_factory=list)
    vocabulary: List[str] = Field(default_factory=list)
    moodCheckIn: Optional[str] = None
    mood: Optional[str] = None
    breathingExerciseCompleted: bool = False
    summary: Optional[str] = None
    topics: List[str] = Field(default_factory=list)


class EmotionTimelineEntry(BaseModel):
    emotion: str
    timestamp: str


class ReportDetail(BaseModel):
    id: str
    date: Optional[str] = None
    startedAt: Optional[str] = None
    endedAt: Optional[str] = None
    durationMinutes: float = 0.0
    distanceMeters: Optional[float] = None
    distanceFollowedMeters: Optional[float] = None
    obstaclesAvoided: int = 0
    avoided: Optional[int] = None
    questionsAsked: int = 0
    questions: int = 0
    moodCheckIn: Optional[str] = None
    mood: Optional[str] = None
    breathingExerciseCompleted: bool = False
    summary: Optional[str] = None
    topics: List[str] = Field(default_factory=list)
    vocabularyLearned: List[str] = Field(default_factory=list)
    vocabulary: List[str] = Field(default_factory=list)
    emotionTimeline: List[Dict[str, str]] = Field(default_factory=list)
    safetyEvents: List[Dict[str, Any]] = Field(default_factory=list)
    transcript: List[Dict[str, Any]] = Field(default_factory=list)
    generation: Dict[str, Any] = Field(default_factory=dict)


class CurrentSession(BaseModel):
    session_id: Optional[str] = None
    robot_id: Optional[str] = None
    started_at: Optional[str] = None
    turn_count: int = 0
    is_active: bool = False
    elapsedMinutes: float = 0.0
    dailyLimitMinutes: int = 45


class RestrictionsResponse(BaseModel):
    dailyLimitMinutes: int


class SetRestrictionsRequest(BaseModel):
    dailyLimitMinutes: int


class PrivacyResponse(BaseModel):
    enabled: bool


class SetPrivacyRequest(BaseModel):
    enabled: bool


# ─────────────────────────────────────────────────────────────────────────────
# Routes
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/reports", response_model=List[ReportSummary])
async def list_reports(limit: int = Query(default=15, ge=1, le=100)):
    """Return a list of recent session reports (summary view)."""
    factory = get_session_factory()

    async with factory() as db:
        result = await db.execute(
            select(ReportRecord, SessionRecord)
            .join(SessionRecord, ReportRecord.session_id == SessionRecord.id)
            .order_by(ReportRecord.generated_at.desc())
            .limit(limit)
        )
        rows = result.fetchall()

    summaries = []
    for report, session in rows:
        topics = _parse_json_list(report.topics_json)
        vocab = _parse_json_list(report.vocabulary_json)
        movement = _parse_json_dict(report.movement_json)
        duration_min = round(session.duration_seconds / 60.0, 1) if session.duration_seconds else 0.0
        date_iso = _to_iso_z(session.started_at) or _to_iso_z(report.generated_at)
        ended_iso = _to_iso_z(session.ended_at)
        obstacles_avoided = movement.get("obstacle_count", 0)

        summaries.append(ReportSummary(
            id=report.session_id,
            date=date_iso,
            startedAt=date_iso,
            endedAt=ended_iso,
            durationMinutes=duration_min,
            distanceFollowedMeters=None,
            obstaclesAvoided=obstacles_avoided,
            questionsAsked=report.questions_count,
            questions=report.questions_count,
            vocabularyLearned=vocab,
            vocabulary=vocab,
            moodCheckIn=report.mood,
            mood=report.mood,
            breathingExerciseCompleted=False,
            summary=report.summary,
            topics=topics,
        ))

    return summaries


@router.get("/reports/{report_id}", response_model=ReportDetail)
async def get_report(report_id: str):
    """Return the full detail view of a session report."""
    factory = get_session_factory()

    async with factory() as db:
        # Load report and session
        result = await db.execute(
            select(ReportRecord, SessionRecord)
            .join(SessionRecord, ReportRecord.session_id == SessionRecord.id)
            .where(ReportRecord.session_id == report_id)
        )
        row = result.first()

        if not row:
            raise HTTPException(status_code=404, detail=f"Report not found: {report_id}")

        report, session = row

        # Load transcript turns
        turns_result = await db.execute(
            select(TurnRecord)
            .where(TurnRecord.session_id == report_id)
            .order_by(TurnRecord.timestamp)
        )
        turns = turns_result.scalars().all()

    topics = _parse_json_list(report.topics_json)
    vocab = _parse_json_list(report.vocabulary_json)
    emotion_summary = _parse_json_dict(report.emotion_summary_json)
    movement = _parse_json_dict(report.movement_json)
    safety = _parse_json_dict(report.safety_json)
    duration_min = round(session.duration_seconds / 60.0, 1) if session.duration_seconds else 0.0
    date_iso = _to_iso_z(session.started_at) or _to_iso_z(report.generated_at)
    ended_iso = _to_iso_z(session.ended_at)
    obstacles_avoided = movement.get("obstacle_count", 0)

    # Build transcript
    transcript = [
        {
            "speaker": t.speaker,
            "text": t.text,
            "timestamp": _to_time_str(t.timestamp),
            "emotion": t.emotion,
        }
        for t in turns
    ]

    # Build emotion timeline
    emotion_timeline = [
        {"emotion": t.emotion, "timestamp": _to_iso_z(t.timestamp)}
        for t in turns
        if t.speaker == "elo" and t.emotion and t.timestamp
    ]

    # Safety events
    safety_events = []
    if safety.get("total_safety_events", 0) > 0:
        safety_events = [{"count": safety.get("total_safety_events", 0), "actions": safety.get("actions", {})}]

    return ReportDetail(
        id=report.session_id,
        date=date_iso,
        startedAt=date_iso,
        endedAt=ended_iso,
        durationMinutes=duration_min,
        distanceMeters=None,
        distanceFollowedMeters=None,
        obstaclesAvoided=obstacles_avoided,
        avoided=obstacles_avoided,
        questionsAsked=report.questions_count,
        questions=report.questions_count,
        moodCheckIn=report.mood,
        mood=report.mood,
        breathingExerciseCompleted=False,
        summary=report.summary,
        topics=topics,
        vocabularyLearned=vocab,
        vocabulary=vocab,
        emotionTimeline=emotion_timeline,
        safetyEvents=safety_events,
        transcript=transcript,
        generation={"llmSummaryUsed": report.llm_summary_used},
    )


@router.get("/session/current", response_model=CurrentSession)
async def get_current_session():
    """Return info about the current active session."""
    from app.main import get_session_manager  # noqa: PLC0415
    mgr = get_session_manager()

    active = mgr.get_active_sessions()
    if not active:
        return CurrentSession(
            is_active=False,
            elapsedMinutes=0.0,
            dailyLimitMinutes=_daily_limit_minutes,
        )

    # Return the most recent active session
    latest = active[-1]
    live = mgr.get_live_session(latest["session_id"])
    started_dt = None
    if live and live.started_at:
        started_dt = live.started_at
    elapsed = 0.0
    if started_dt:
        elapsed = round((datetime.now(timezone.utc) - started_dt).total_seconds() / 60.0, 1)

    return CurrentSession(
        session_id=latest["session_id"],
        robot_id=latest["robot_id"],
        started_at=_to_iso_z(started_dt) if started_dt else latest.get("started_at"),
        turn_count=live.turn_count if live else 0,
        is_active=True,
        elapsedMinutes=elapsed,
        dailyLimitMinutes=_daily_limit_minutes,
    )


@router.get("/restrictions", response_model=RestrictionsResponse)
async def get_restrictions():
    """Return daily interaction limit configured for the child."""
    return RestrictionsResponse(dailyLimitMinutes=_daily_limit_minutes)


@router.post("/restrictions", response_model=RestrictionsResponse)
async def set_restrictions(req: SetRestrictionsRequest):
    """Set daily interaction limit configured for the child."""
    global _daily_limit_minutes
    if req.dailyLimitMinutes < 0:
        raise HTTPException(status_code=400, detail="dailyLimitMinutes must be non-negative")
    _daily_limit_minutes = req.dailyLimitMinutes
    logger.info("Daily limit updated", limit_minutes=_daily_limit_minutes)
    return RestrictionsResponse(dailyLimitMinutes=_daily_limit_minutes)


@router.post("/privacy/visibility", response_model=PrivacyResponse)
async def set_privacy_visibility(req: SetPrivacyRequest):
    """Set privacy visibility to exclude current session from reporting."""
    global _privacy_exclude_from_report
    _privacy_exclude_from_report = req.enabled
    logger.info("Privacy visibility updated", exclude_from_report=_privacy_exclude_from_report)
    return PrivacyResponse(enabled=_privacy_exclude_from_report)


@router.post("/privacy/mute", response_model=PrivacyResponse)
async def set_privacy_mute(req: SetPrivacyRequest):
    """Set microphone hardware mute state."""
    global _privacy_mute_mic
    _privacy_mute_mic = req.enabled
    logger.info("Microphone mute updated", muted=_privacy_mute_mic)
    return PrivacyResponse(enabled=_privacy_mute_mic)


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _to_iso_z(dt: Optional[Any]) -> Optional[str]:
    """Format datetime into standard UTC ISO 8601 string parseable across all JS engines."""
    if not dt:
        return None
    if isinstance(dt, datetime):
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.isoformat()
    s = str(dt).replace(" ", "T")
    if not s.endswith("Z") and "+" not in s:
        s += "Z"
    return s


def _to_time_str(dt: Optional[Any]) -> str:
    """Format datetime into clean HH:MM:SS format."""
    if not dt:
        return ""
    if isinstance(dt, datetime):
        return dt.strftime("%H:%M:%S")
    s = str(dt)
    if " " in s:
        time_part = s.split(" ")[1]
        return time_part.split(".")[0]
    if "T" in s:
        time_part = s.split("T")[1]
        return time_part.split(".")[0]
    return s


def _parse_json_list(value: Optional[str]) -> list:
    if not value:
        return []
    try:
        return json.loads(value)
    except Exception:
        return []


def _parse_json_dict(value: Optional[str]) -> dict:
    if not value:
        return {}
    try:
        return json.loads(value)
    except Exception:
        return {}
