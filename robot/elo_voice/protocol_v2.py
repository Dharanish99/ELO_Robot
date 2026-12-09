"""Client for the frozen ELO backend Protocol 2.0 wire contract.

The backend owns the session identifier and sends 640-byte input PCM frames and
52-byte-header output PCM packets as documented in the backend's
PI_BACKEND_PROTOCOL_V2.md. Keep this module free of ALSA and worker concerns so
the wire boundary remains directly testable.
"""
from __future__ import annotations

import json
import struct
import time
import uuid
from typing import Any

from .protocol import VoiceTurnRegistry


PROTOCOL = "2.0"
MAX_CONTROL_BYTES = 4 * 1024
INPUT_FRAME_BYTES = 640
OUTPUT_PCM_MAX_BYTES = 3840
OUTPUT_PCM_HEADER = struct.Struct("!4s16s16sQII")
SAFE_ACTIONS = ("look:left", "look:right", "look:center", "nod")
_TURN_EVENTS = {
    "turn_started",
    "transcript_partial",
    "transcript_final",
    "emotion",
    "clause",
    "action",
    "pcm_output",
    "turn_done",
}


class ProtocolError(RuntimeError):
    """A local validation failure at the backend protocol boundary."""


def encode_control(message: dict[str, Any]) -> str:
    if not isinstance(message, dict) or not isinstance(message.get("type"), str):
        raise ProtocolError("control message needs a type")
    try:
        encoded = json.dumps(message, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ProtocolError(f"control message is not JSON-safe: {exc}") from exc
    if len(encoded.encode("utf-8")) > MAX_CONTROL_BYTES:
        raise ProtocolError("control message exceeds the 4 KiB backend limit")
    return encoded


def decode_control(raw: str | bytes) -> dict[str, Any]:
    if isinstance(raw, bytes):
        raise ProtocolError("binary messages must be backend PCM output packets")
    if len(raw.encode("utf-8")) > MAX_CONTROL_BYTES:
        raise ProtocolError("control message exceeds the 4 KiB backend limit")
    try:
        message = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ProtocolError("invalid control JSON") from exc
    if not isinstance(message, dict) or not isinstance(message.get("type"), str):
        raise ProtocolError("control message must be an object with a type")
    return message


def decode_pcm_output(packet: bytes) -> dict[str, Any]:
    """Decode the backend's 52-byte output header without accepting a WAV blob."""
    data = bytes(packet)
    if len(data) <= OUTPUT_PCM_HEADER.size:
        raise ProtocolError("truncated backend PCM packet")
    try:
        magic, session, turn, epoch, seq, clause = OUTPUT_PCM_HEADER.unpack_from(data)
        session_id = str(uuid.UUID(bytes=session))
        turn_id = str(uuid.UUID(bytes=turn))
    except (struct.error, ValueError) as exc:
        raise ProtocolError("invalid backend PCM packet header") from exc
    pcm = data[OUTPUT_PCM_HEADER.size :]
    if magic != b"ELO2":
        raise ProtocolError("backend PCM packet has an invalid magic value")
    if not pcm or len(pcm) > OUTPUT_PCM_MAX_BYTES or len(pcm) % 4:
        raise ProtocolError("backend PCM must contain 1..960 S16LE stereo samples")
    return {
        "type": "pcm_output",
        "session_id": session_id,
        "turn_id": turn_id,
        "epoch": int(epoch),
        "seq": int(seq),
        "clause_index": int(clause),
        "pcm_s16le": pcm,
    }


def _bounded_text(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value[:limit] if value else None


def backend_state(source: dict[str, Any] | None) -> dict[str, Any]:
    """Translate local state into the backend's strict, bounded state schema."""
    source = source if isinstance(source, dict) else {}
    result: dict[str, Any] = {}
    for key, limit in {
        "mood": 160,
        "seeing": 160,
        "doing": 80,
        "session": 80,
        "last_event": 160,
    }.items():
        value = _bounded_text(source.get(key), limit)
        if value:
            result[key] = value

    affect = source.get("affect")
    if "mood" not in result and isinstance(affect, dict):
        try:
            result["mood"] = (
                f"valence {float(affect.get('valence', 0.0)):+.2f}, "
                f"arousal {float(affect.get('arousal', 0.0)):.2f}"
            )
        except (TypeError, ValueError):
            pass
    if "doing" not in result:
        if source.get("following"):
            result["doing"] = "following"
        else:
            autonomy = _bounded_text(source.get("autonomy"), 60)
            if autonomy:
                result["doing"] = f"autonomy {autonomy}"

    requested = source.get("can")
    if isinstance(requested, (list, tuple)):
        actions = [str(action) for action in requested if str(action) in SAFE_ACTIONS]
    else:
        actions = list(SAFE_ACTIONS)
    result["can"] = actions[:7]
    return result


class BackendV2Session:
    """Negotiated Protocol 2 client used by the active V2 voice worker."""

    def __init__(
        self,
        uri: str,
        robot_id: str = "elo-01",
        timeout_s: float = 2.0,
        websocket_factory=None,
        device_token: str = "",
    ) -> None:
        self.uri = str(uri)
        self.robot_id = str(robot_id)
        self.timeout_s = max(0.05, float(timeout_s))
        self.websocket_factory = websocket_factory
        self.websocket = None
        self.turns = VoiceTurnRegistry()
        self.session_id: str | None = None
        self.epoch: int | None = None
        self._turn_started = False
        self._input_ended = False
        self._last_output_seq = -1
        self.connected = False
        self.last_error = ""
        self.device_token = str(device_token)
        self.last_activity = time.monotonic()

    def connect(self) -> dict[str, Any]:
        if self.websocket is not None:
            self.close()
        if not self.device_token:
            raise ProtocolError("ROBOT_DEVICE_TOKEN is required for backend Protocol 2")
        if self.websocket_factory is None:
            try:
                from websockets.sync.client import connect
            except ImportError as exc:
                raise ProtocolError("websockets>=14 is required for protocol 2") from exc
            factory = connect
        else:
            factory = self.websocket_factory
        headers = {"Authorization": f"Bearer {self.device_token}"} if self.device_token else {}
        try:
            self.websocket = factory(
                self.uri,
                additional_headers=headers or None,
                open_timeout=self.timeout_s,
                max_size=128 * 1024,
                proxy=None,
            )
            self.websocket.send(encode_control({
                "type": "hello",
                "protocol": PROTOCOL,
                "robot_id": self.robot_id,
            }))
            raw = self.websocket.recv(timeout=self.timeout_s)
            response = decode_control(raw)
            self._accept_ready(response)
            self.connected = True
            self.last_error = ""
            self.last_activity = time.monotonic()
            return response
        except Exception as exc:
            self.connected = False
            self.last_error = str(exc)
            self.close()
            raise

    def _accept_ready(self, response: dict[str, Any]) -> None:
        if response.get("type") != "ready" or response.get("protocol") != PROTOCOL:
            raise ProtocolError("backend did not return a Protocol 2 ready event")
        try:
            session_id = str(uuid.UUID(str(response["session_id"])))
        except (KeyError, ValueError, TypeError) as exc:
            raise ProtocolError("backend ready event has no valid session_id") from exc
        input_format = response.get("input")
        output_format = response.get("output")
        if not isinstance(input_format, dict) or not isinstance(output_format, dict):
            raise ProtocolError("backend ready event lacks audio formats")
        if (
            input_format.get("encoding") != "pcm_s16le"
            or input_format.get("sample_rate") != 16000
            or input_format.get("channels") != 1
            or input_format.get("frame_ms") != 20
        ):
            raise ProtocolError("backend input format is incompatible with 640-byte capture frames")
        if (
            output_format.get("encoding") != "pcm_s16le"
            or output_format.get("sample_rate") != 48000
            or output_format.get("channels") != 2
            or output_format.get("header") != "ELO2"
        ):
            raise ProtocolError("backend output format is incompatible with local playback")
        self.session_id = session_id
        self.turns = VoiceTurnRegistry()
        self.epoch = None
        self._turn_started = False
        self._input_ended = False
        self._last_output_seq = -1

    @property
    def turn_id(self) -> str | None:
        return self.turns.turn_id

    @property
    def input_ready(self) -> bool:
        return bool(
            self.connected
            and self._turn_started
            and self.turn_id
            and not self.turns.cancelled
            and not self.turns.completed
            and not self._input_ended
        )

    def begin_turn(
        self,
        sample_rate_hz: int = 16000,
        channels: int = 1,
        encoding: str = "pcm_s16le",
        state: dict[str, Any] | None = None,
    ) -> str:
        if not self.connected or self.websocket is None or self.session_id is None:
            raise ProtocolError("protocol-2 session is not connected")
        if self.turn_id is not None and not self.turns.completed and not self.turns.cancelled:
            self.cancel_turn(self.turn_id, reason="superseded_by_new_turn")
        if (sample_rate_hz, channels, encoding) != (16000, 1, "pcm_s16le"):
            raise ProtocolError("backend input is fixed at 16 kHz mono PCM16")
        turn_id = self.turns.begin()
        self.epoch = None
        self._turn_started = False
        self._input_ended = False
        self._last_output_seq = -1
        self.websocket.send(encode_control({
            "type": "turn_start",
            "session_id": self.session_id,
            "turn_id": turn_id,
            "encoding": "pcm_s16le",
            "sample_rate": 16000,
            "channels": 1,
            "state": backend_state(state),
        }))
        self.last_activity = time.monotonic()
        return turn_id

    def send_audio(self, pcm_s16le: bytes, timestamp_ns: int | None = None) -> None:
        del timestamp_ns
        if not self.input_ready or self.websocket is None:
            raise ProtocolError("audio may be sent only after turn_started")
        payload = bytes(pcm_s16le)
        if len(payload) != INPUT_FRAME_BYTES:
            raise ProtocolError("backend input PCM frames must be exactly 640 bytes")
        self.websocket.send(payload)
        self.last_activity = time.monotonic()

    def end_input(self) -> None:
        if not self.input_ready or self.websocket is None or self.session_id is None or self.turn_id is None:
            raise ProtocolError("audio may end only after turn_started")
        self.websocket.send(encode_control({
            "type": "turn_end",
            "session_id": self.session_id,
            "turn_id": self.turn_id,
        }))
        self._input_ended = True
        self.last_activity = time.monotonic()

    def cancel_turn(self, turn_id: str | None = None, reason: str = "barge_in") -> bool:
        current = self.turn_id
        requested = current if turn_id is None else str(turn_id)
        if current is None or requested != current or self.turns.completed or self.turns.cancelled:
            return False
        cancelled = self.turns.cancel(current)
        if cancelled and self.connected and self.websocket is not None and self.session_id is not None:
            self.websocket.send(encode_control({
                "type": "cancel",
                "session_id": self.session_id,
                "turn_id": current,
                "reason": str(reason)[:80],
            }))
            self.last_activity = time.monotonic()
        return cancelled

    def ping(self) -> None:
        if self.connected and self.websocket is not None:
            self.websocket.send(encode_control({"type": "ping"}))
            self.last_activity = time.monotonic()

    def receive(self, timeout_s: float | None = None) -> dict[str, Any] | None:
        if not self.connected or self.websocket is None:
            return None
        try:
            raw = self.websocket.recv(timeout=self.timeout_s if timeout_s is None else max(0.0, timeout_s))
        except TimeoutError:
            return None
        except Exception as exc:
            self.connected = False
            self.last_error = str(exc)
            if self.turn_id is not None and not self.turns.completed:
                self.turns.cancel(self.turn_id)
            return None
        try:
            message = decode_pcm_output(raw) if isinstance(raw, bytes) else decode_control(raw)
        except ProtocolError as exc:
            self.last_error = str(exc)
            return None
        self.last_activity = time.monotonic()
        return self.accept_output(message)

    def accept_output(self, message: dict[str, Any]) -> dict[str, Any] | None:
        """Accept only the current backend session, turn, epoch, and sequence."""
        if not isinstance(message, dict):
            return None
        kind = message.get("type")
        if kind == "pong":
            if message.get("session_id") != self.session_id:
                return None
            return {**message, "accepted": True, "speech_delivered": False}
        if kind == "error":
            if message.get("session_id") != self.session_id:
                return None
            self.last_error = str(message.get("message") or message.get("code") or "backend error")[:512]
            return {**message, "accepted": True, "speech_delivered": False}
        if kind == "cancelled":
            if not self._matches_turn(message) or not self.turns.cancelled:
                return None
            self._last_output_seq = max(self._last_output_seq, int(message.get("seq", -1)))
            return {**message, "accepted": True, "speech_delivered": False}
        if kind not in _TURN_EVENTS or self.turns.cancelled or self.turns.completed:
            return None
        if not self._matches_turn(message):
            return None
        try:
            seq = int(message["seq"])
            epoch = int(message["epoch"])
        except (KeyError, TypeError, ValueError):
            self.last_error = "backend turn event has invalid epoch or seq"
            return None
        if self.epoch is None:
            if kind != "turn_started" or seq != 0:
                self.last_error = "backend turn did not begin with turn_started sequence zero"
                return None
            self.epoch = epoch
        if epoch != self.epoch or seq != self._last_output_seq + 1:
            self.last_error = "backend event sequence is stale, duplicated, or has a gap"
            return None
        if kind == "turn_started":
            if self._turn_started:
                self.last_error = "duplicate turn_started event"
                return None
            self._turn_started = True
        elif not self._turn_started:
            self.last_error = "backend output arrived before turn_started"
            return None
        if not self.turns.accept(str(message["turn_id"]), seq):
            return None
        self._last_output_seq = seq
        if kind == "turn_done":
            self.turns.complete(str(message["turn_id"]))
        return {**message, "accepted": True, "speech_delivered": kind == "pcm_output"}

    def _matches_turn(self, message: dict[str, Any]) -> bool:
        if message.get("session_id") != self.session_id or str(message.get("turn_id", "")) != self.turn_id:
            return False
        try:
            epoch = int(message["epoch"])
            seq = int(message["seq"])
        except (KeyError, TypeError, ValueError):
            return False
        return epoch > 0 and seq >= 0 and (self.epoch is None or epoch == self.epoch)

    def reconnect(self) -> dict[str, Any]:
        if self.turn_id is not None and not self.turns.completed:
            self.turns.cancel(self.turn_id)
        self.close()
        return self.connect()

    def close(self) -> None:
        current = self.websocket
        self.websocket = None
        self.connected = False
        self.session_id = None
        self.epoch = None
        self._turn_started = False
        self._input_ended = False
        if current is not None:
            try:
                current.close()
            except Exception:
                pass
