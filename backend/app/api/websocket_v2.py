"""V2 endpoint, separate from the unchanged legacy protocol."""

import asyncio
import secrets

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.v2.protocol import ProtocolError
from app.v2.session import Session

router = APIRouter()


@router.websocket("/ws/robot/v2")
async def websocket_v2(websocket: WebSocket):
    from app.config import get_settings

    settings = get_settings()
    if not settings.V2_ENABLED:
        await websocket.close(code=1008, reason="V2 disabled")
        return
    header = websocket.headers.get("authorization", "")
    provided = header[len("Bearer ") :] if header.startswith("Bearer ") else ""
    if (
        not provided
        or not settings.ROBOT_DEVICE_TOKEN
        or not secrets.compare_digest(provided, settings.ROBOT_DEVICE_TOKEN)
    ):
        await websocket.close(code=4001, reason="Unauthorized")
        return
    services = websocket.app.state.v2
    if len(services.sessions) >= settings.V2_MAX_CONNECTIONS:
        await websocket.close(code=1013, reason="Capacity reached")
        return
    session = Session(websocket, services)
    services.sessions.add(session)
    await websocket.accept()
    try:
        while not session.closed:
            try:
                async with asyncio.timeout(settings.V2_IDLE_TIMEOUT):
                    message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    break
                if message.get("text") is not None:
                    await session.handle_text(message["text"])
                elif message.get("bytes") is not None:
                    await session.handle_audio(message["bytes"])
            except ProtocolError as exc:
                await session.control("error", code=exc.code, message=str(exc))
    except (WebSocketDisconnect, TimeoutError):
        services.logger.info("v2_transport_closed")
    except Exception as exc:
        services.logger.warning("v2_transport_failed", exception=type(exc).__name__)
    finally:
        await session.close()
        services.sessions.discard(session)
        try:
            await websocket.close()
        except (RuntimeError, WebSocketDisconnect):
            # ASGI may already have observed a peer close.
            services.logger.debug("v2_socket_already_closed")
