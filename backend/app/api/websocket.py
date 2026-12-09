"""
ELO AI Backend — WebSocket Endpoint
Handles the full Pi → Backend WebSocket protocol.
Authentication, audio buffering, and pipeline dispatch.
"""

from __future__ import annotations

import json
import uuid
from typing import Dict, Optional

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.audio.models import AudioSegment
from app.core.logging_setup import get_logger
from app.core.pipeline import AudioPipeline
from app.core.state import InteractionState, RobotState
from app.sessions.events import RobotEventHandler
from app.sessions.manager import SessionManager
from app.sessions.reports import ReportGenerator
from app.transport.robot_protocol import (
    AcknowledgeMessage,
    AudioEndMessage,
    AudioStartMessage,
    ErrorMessage,
    HelloMessage,
    ResponseEndMessage,
    ResponseStartMessage,
    RobotEventMessage,
    TranscriptFinalMessage,
    parse_incoming_message,
)

logger = get_logger(__name__)

router = APIRouter()


class _ConnectionState:
    """Per-connection mutable state."""

    def __init__(self) -> None:
        self.robot_id: Optional[str] = None
        self.session_id: Optional[str] = None
        self.authenticated: bool = False
        self.audio_buffers: Dict[str, bytearray] = {}  # request_id → buffer
        self.active_request_ids: set[str] = set()
        self.robot_state: RobotState = RobotState()
        self.interaction_state: InteractionState = InteractionState.IDLE


def _authenticate(websocket: WebSocket, token: str) -> bool:
    """Validate Bearer token from Authorization header or ?token= query parameter."""
    from app.config import get_settings  # noqa: PLC0415
    settings = get_settings()

    if settings.DEV_MODE and not settings.ROBOT_DEVICE_TOKEN:
        return True  # Allow unauthenticated in DEV_MODE without token

    # Check query parameter: /ws/robot?token=<ROBOT_DEVICE_TOKEN>
    query_token = websocket.query_params.get("token")
    if query_token and query_token == settings.ROBOT_DEVICE_TOKEN:
        return True

    # Check Authorization header: Bearer <ROBOT_DEVICE_TOKEN>
    auth_header = websocket.headers.get("authorization", "")
    if auth_header.startswith("Bearer "):
        provided_token = auth_header[len("Bearer "):]
        return provided_token == settings.ROBOT_DEVICE_TOKEN

    return False


@router.websocket("/ws/robot")
async def robot_websocket(websocket: WebSocket):
    """
    Main WebSocket endpoint for Raspberry Pi communication.
    Protocol:
        Pi → hello (JSON)
        Backend → acknowledge (JSON)
        Pi → audio_start (JSON)
        Pi → binary frames
        Pi → audio_end (JSON)
        Backend → transcript_final (JSON)
        Backend → response_start (JSON)
        Backend → binary WAV
        Backend → response_end (JSON)
        Pi → robot_event (JSON) [any time]
    """
    # ── Authentication ─────────────────────────────────────────────────────────
    if not _authenticate(websocket, ""):
        await websocket.close(code=4001, reason="Unauthorized")
        logger.warning("WebSocket rejected: unauthorized")
        return

    await websocket.accept()
    conn = _ConnectionState()

    # ── Import app-level singletons (set during lifespan) ─────────────────────
    from app.main import (  # noqa: PLC0415
        get_pipeline,
        get_session_manager,
        get_report_generator,
    )

    pipeline: AudioPipeline = get_pipeline()
    session_mgr: SessionManager = get_session_manager()
    report_gen: ReportGenerator = get_report_generator()

    logger.info("[WS] connection accepted")

    try:
        while True:
            message = await websocket.receive()

            if message.get("type") == "websocket.disconnect":
                raise WebSocketDisconnect(code=message.get("code", 1000))

            if "text" in message:
                # ── JSON message ───────────────────────────────────────────────
                await _handle_json_message(
                    websocket=websocket,
                    conn=conn,
                    raw=message["text"],
                    pipeline=pipeline,
                    session_mgr=session_mgr,
                    report_gen=report_gen,
                )

            elif "bytes" in message:
                # ── Binary audio frame ─────────────────────────────────────────
                data: bytes = message["bytes"]
                logger.debug(f"[WS] audio bytes={len(data)}")
                # Append to the current active audio buffer
                for req_id in conn.active_request_ids:
                    conn.audio_buffers.setdefault(req_id, bytearray())
                    conn.audio_buffers[req_id].extend(data)

    except WebSocketDisconnect:
        logger.info(
            "[WS] disconnected",
            robot_id=conn.robot_id,
            session_id=conn.session_id,
        )
        if conn.session_id:
            await _end_session(conn, session_mgr, report_gen)

    except Exception as exc:
        logger.error("WebSocket error", error=str(exc))
        try:
            await websocket.send_text(
                ErrorMessage(code="WEBSOCKET_PROTOCOL_ERROR", message=str(exc)).model_dump_json()
            )
        except Exception:
            pass


async def _handle_json_message(
    websocket: WebSocket,
    conn: _ConnectionState,
    raw: str,
    pipeline: AudioPipeline,
    session_mgr: SessionManager,
    report_gen: ReportGenerator,
) -> None:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("Received invalid JSON over WebSocket")
        return

    msg_type = data.get("type", "")
    parsed = parse_incoming_message(data)

    if msg_type == "hello":
        await _handle_hello(websocket, conn, parsed, session_mgr)

    elif msg_type == "audio_start":
        await _handle_audio_start(websocket, conn, parsed)

    elif msg_type == "audio_end":
        await _handle_audio_end(websocket, conn, parsed, pipeline)

    elif msg_type == "robot_event":
        await _handle_robot_event(conn, parsed)

    else:
        logger.debug("Unknown message type received, ignoring", msg_type=msg_type)


async def _handle_hello(
    websocket: WebSocket,
    conn: _ConnectionState,
    msg: HelloMessage,
    session_mgr: SessionManager,
) -> None:
    conn.robot_id = msg.robot_id
    conn.authenticated = True

    # Create a new session
    from app.config import get_settings  # noqa: PLC0415
    settings = get_settings()
    session_id = await session_mgr.create_session(
        robot_id=msg.robot_id,
        report_visible=settings.REPORT_VISIBILITY,
    )
    conn.session_id = session_id

    logger.info(
        f"[WS] hello received robot_id={msg.robot_id} session_id={session_id}",
        robot_id=msg.robot_id,
        protocol=msg.protocol,
        session_id=session_id,
    )

    ack = AcknowledgeMessage(
        session_id=session_id,
        robot_id=msg.robot_id,
    )
    await websocket.send_text(ack.model_dump_json())


async def _handle_audio_start(
    websocket: WebSocket,
    conn: _ConnectionState,
    msg: AudioStartMessage,
) -> None:
    req_id = msg.request_id
    conn.active_request_ids.add(req_id)
    conn.audio_buffers[req_id] = bytearray()
    conn.interaction_state = InteractionState.LISTENING

    logger.info(
        f"[WS] audio_start session={conn.session_id} request={req_id}",
        session_id=conn.session_id,
        request_id=req_id,
    )


async def _handle_audio_end(
    websocket: WebSocket,
    conn: _ConnectionState,
    msg: AudioEndMessage,
    pipeline: AudioPipeline,
) -> None:
    req_id = msg.request_id
    conn.active_request_ids.discard(req_id)
    conn.interaction_state = InteractionState.THINKING

    audio_bytes = bytes(conn.audio_buffers.pop(req_id, bytearray()))
    logger.info(
        f"[WS] audio_end session={conn.session_id} request={req_id} bytes={len(audio_bytes)}",
        session_id=conn.session_id,
        request_id=req_id,
        bytes=len(audio_bytes),
    )

    if not audio_bytes:
        logger.warning("Audio_end received with empty buffer", request_id=req_id)
        await websocket.send_text(
            ErrorMessage(
                request_id=req_id,
                code="STT_NO_SPEECH",
                message="No audio data received",
            ).model_dump_json()
        )
        return

    audio_segment = AudioSegment(
        raw_bytes=audio_bytes,
        sample_rate=16000,
        channels=1,
        encoding="pcm_s16le",
    )

    # Run the full pipeline
    result = await pipeline.process(
        audio=audio_segment,
        session_id=conn.session_id or "",
        robot_id=conn.robot_id or "",
        robot_state=conn.robot_state,
        request_id=req_id,
    )

    # ── Send transcript ────────────────────────────────────────────────────────
    if result.transcript:
        transcript_msg = TranscriptFinalMessage(
            request_id=req_id,
            text=result.transcript.text,
            engine=result.transcript.engine,
            fallback_used=result.transcript.fallback_used,
            confidence=result.transcript.confidence,
        )
        await websocket.send_text(transcript_msg.model_dump_json())

    if not result.elo_response:
        error_code = result.error_code or "PIPELINE_ERROR"
        error_msg = result.error or "Pipeline produced no response"
        logger.warning(
            f"[WS] pipeline error request={req_id} code={error_code}",
            request_id=req_id,
            error_code=error_code,
            error=error_msg,
        )
        await websocket.send_text(
            ErrorMessage(
                request_id=req_id,
                code=error_code,
                message=error_msg,
            ).model_dump_json()
        )
        return

    # ── Send response start ────────────────────────────────────────────────────
    conn.interaction_state = InteractionState.SPEAKING
    response_start = ResponseStartMessage(
        request_id=req_id,
        text=result.elo_response.text,
        emotion=result.elo_response.emotion.value,
        intent=result.elo_response.intent.value,
    )
    logger.info(f"[WS] response_start sent request={req_id}")
    await websocket.send_text(response_start.model_dump_json())

    # ── Send WAV audio ─────────────────────────────────────────────────────────
    if result.audio_result and result.audio_result.audio_bytes:
        logger.info(f"[WS] binary audio bytes={len(result.audio_result.audio_bytes)}")
        await websocket.send_bytes(result.audio_result.audio_bytes)
    else:
        logger.warning("TTS produced no audio", request_id=req_id, error=result.audio_result.error if result.audio_result else "none")

    # ── Send response end ──────────────────────────────────────────────────────
    conn.interaction_state = InteractionState.IDLE
    response_end = ResponseEndMessage(
        request_id=req_id,
        error=result.audio_result.error if result.audio_result else None,
    )
    logger.info(f"[WS] response_end sent request={req_id}")
    await websocket.send_text(response_end.model_dump_json())


async def _handle_robot_event(
    conn: _ConnectionState,
    msg: RobotEventMessage,
) -> None:
    from app.main import get_event_handler  # noqa: PLC0415
    event_handler: RobotEventHandler = get_event_handler()

    await event_handler.handle(
        event_type=msg.event,
        session_id=conn.session_id,
        data=msg.data,
    )


async def _end_session(
    conn: _ConnectionState,
    session_mgr: SessionManager,
    report_gen: ReportGenerator,
) -> None:
    """Called when the WebSocket disconnects to finalize the session."""
    if not conn.session_id:
        return

    try:
        await session_mgr.end_session(conn.session_id)
        await report_gen.generate(conn.session_id)
    except Exception as exc:
        logger.error(
            "Failed to finalize session on disconnect",
            session_id=conn.session_id,
            error=str(exc),
        )
