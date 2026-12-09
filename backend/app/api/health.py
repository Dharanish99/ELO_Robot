"""
ELO AI Backend — Health & Metrics Endpoints
GET /health
GET /ready
GET /metrics
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.core.logging_setup import get_logger
from app.core.metrics import metrics

logger = get_logger(__name__)

router = APIRouter()


class ComponentHealth(BaseModel):
    vad: bool = False
    stt_primary: bool = False
    stt_fallback: bool = False
    tts: bool = False
    llm: bool = False
    database: bool = False


class HealthResponse(BaseModel):
    status: str
    service: str = "elo-ai"
    components: ComponentHealth
    dev_mode: bool = False


def _get_component_health() -> ComponentHealth:
    """Query the live health status of all components."""
    from app.main import (  # noqa: PLC0415
        get_vad,
        get_stt,
        get_tts,
        get_llm_client,
    )

    try:
        vad_ok = get_vad().is_loaded
    except Exception:
        vad_ok = False

    try:
        stt = get_stt()
        stt_primary_ok = stt.primary.is_available
        stt_fallback_ok = stt.fallback.is_available
    except Exception:
        stt_primary_ok = False
        stt_fallback_ok = False

    try:
        tts_ok = get_tts().is_available
    except Exception:
        tts_ok = False

    try:
        llm_ok = get_llm_client().is_available
    except Exception:
        llm_ok = False

    # Database check: verify the engine exists
    try:
        from app.core.database import get_engine  # noqa: PLC0415
        get_engine()
        db_ok = True
    except Exception:
        db_ok = False

    return ComponentHealth(
        vad=vad_ok,
        stt_primary=stt_primary_ok,
        stt_fallback=stt_fallback_ok,
        tts=tts_ok,
        llm=llm_ok,
        database=db_ok,
    )


@router.get("/health")
async def health() -> Dict[str, Any]:
    """Full health check with component status."""
    from app.config import get_settings  # noqa: PLC0415
    settings = get_settings()

    components = _get_component_health()
    all_ok = all([
        components.vad,
        components.stt_primary or components.stt_fallback,  # At least one STT
        components.tts,
        components.llm,
        components.database,
    ])

    status = "ok" if all_ok else "degraded"

    now_iso = datetime.now(timezone.utc).isoformat()
    return {
        "status": status,
        "serverTime": now_iso,
        "service": "elo-ai",
        "components": components.model_dump(),
        "dev_mode": settings.DEV_MODE,
    }


@router.get("/status")
@router.get("/api/state")
async def get_robot_status(request: Request) -> Dict[str, Any]:
    """
    Returns full telemetry of ELO robot state for dashboard polling.
    Matches Raspberry Pi ELO Core GET /status specification.
    """
    robot_state = getattr(request.app.state, "robot_state", None)

    state_str = "stopped"
    obstacle = False
    obstacle_detail = None
    if robot_state:
        from app.core.state import PhysicalMode  # noqa: PLC0415
        if robot_state.physical_mode == PhysicalMode.FOLLOWING:
            state_str = "moving"
        elif robot_state.physical_mode == PhysicalMode.INTERACTING:
            state_str = "interacting"
        elif robot_state.physical_mode == PhysicalMode.STOPPED:
            state_str = "stopped"
        obstacle = bool(robot_state.obstacle_detected)
        if obstacle:
            obstacle_detail = "Obstacle detected nearby"

    now_iso = datetime.now(timezone.utc).isoformat()
    return {
        "online": True,
        "state": state_str,
        "mode": state_str,
        "target_id": None,
        "obstacle": obstacle,
        "obstacle_detail": obstacle_detail,
        "ai_connected": True,
        "audio_ready": True,
        "last_updated": now_iso,
        "updatedAt": now_iso,
    }


@router.get("/ready")
async def ready():
    """
    Readiness probe.
    Returns 200 if the critical pipeline can run, 503 otherwise.
    """
    components = _get_component_health()

    critical_ok = (
        components.database
        and (components.stt_primary or components.stt_fallback)
        and components.tts
        and components.llm
    )

    if critical_ok:
        return {
            "status": "ok",
            "components": components.model_dump(),
        }
    else:
        return JSONResponse(
            status_code=503,
            content={
                "status": "degraded",
                "components": components.model_dump(),
            },
        )


@router.get("/metrics")
async def get_metrics() -> Dict[str, Any]:
    """Return current metrics snapshot."""
    return metrics().snapshot()
