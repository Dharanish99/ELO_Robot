from __future__ import annotations

import json
import math
import uuid


SCHEMA_VERSION = 1
MAX_MESSAGE_BYTES = 64 * 1024
QUEUE_CAPACITY = 16


class IPCError(ValueError):
    pass


def make_envelope(message_type: str, payload: dict | None = None, *, timestamp: float,
                  message_id: str | None = None) -> dict:
    envelope = {"schema_version": SCHEMA_VERSION,
                "message_id": str(uuid.UUID(message_id)) if message_id else str(uuid.uuid4()),
                "type": str(message_type), "timestamp": float(timestamp), "payload": payload or {}}
    validate_envelope(envelope)
    return envelope


def validate_envelope(envelope: dict) -> dict:
    if not isinstance(envelope, dict):
        raise IPCError("IPC envelope must be an object")
    required = {"schema_version", "message_id", "type", "timestamp", "payload"}
    if not required.issubset(envelope):
        raise IPCError("IPC envelope is missing required fields")
    if envelope["schema_version"] != SCHEMA_VERSION:
        raise IPCError("unsupported IPC schema version")
    try:
        uuid.UUID(str(envelope["message_id"]))
    except (ValueError, TypeError, AttributeError) as exc:
        raise IPCError("message_id must be a UUID") from exc
    if not isinstance(envelope["type"], str) or not envelope["type"]:
        raise IPCError("type must be a non-empty string")
    try:
        stamp = float(envelope["timestamp"])
    except (TypeError, ValueError) as exc:
        raise IPCError("timestamp must be finite") from exc
    if not math.isfinite(stamp):
        raise IPCError("timestamp must be finite")
    if not isinstance(envelope["payload"], dict):
        raise IPCError("payload must be an object")
    try:
        encoded = json.dumps(envelope, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise IPCError(f"IPC envelope is not JSON-safe: {exc}") from exc
    if len(encoded) > MAX_MESSAGE_BYTES:
        raise IPCError(f"IPC envelope exceeds {MAX_MESSAGE_BYTES} bytes")
    return envelope
