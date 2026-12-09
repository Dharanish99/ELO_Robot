"""Deterministic peer implementing the frozen backend Protocol 2 contract."""
from __future__ import annotations

import socket
import threading
import time
import uuid

from .protocol_v2 import (
    INPUT_FRAME_BYTES,
    OUTPUT_PCM_HEADER,
    PROTOCOL,
    decode_control,
    encode_control,
)


class MockBackend:
    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 0,
        delay_s: float = 0.005,
        disconnect_after: str | None = None,
        delays_s: dict[str, float] | None = None,
    ) -> None:
        self.host = host
        self.delay_s = max(0.0, float(delay_s))
        self.delays_s = {
            str(key): max(0.0, float(value))
            for key, value in (delays_s or {}).items()
        }
        self.disconnect_after = disconnect_after
        self.server = None
        self.thread = None
        self.port = int(port)
        self.stop_event = threading.Event()
        self.connections = 0
        self.received_audio_bytes = 0
        self.received_cancels = 0
        self.authorization_headers: list[str | None] = []
        self.turn_starts: list[dict] = []
        self.errors: list[str] = []

    @staticmethod
    def _turn_message(
        message_type: str,
        session_id: str,
        turn_id: str,
        epoch: int,
        seq: int,
        **extra,
    ) -> str:
        return encode_control({
            "type": message_type,
            "session_id": session_id,
            "turn_id": turn_id,
            "epoch": epoch,
            "seq": seq,
            **extra,
        })

    @staticmethod
    def _pcm_message(session_id: str, turn_id: str, epoch: int, seq: int, clause: int, pcm: bytes) -> bytes:
        return OUTPUT_PCM_HEADER.pack(
            b"ELO2",
            uuid.UUID(session_id).bytes,
            uuid.UUID(turn_id).bytes,
            epoch,
            seq,
            clause,
        ) + pcm

    def _send_cancelled(self, websocket, session_id, turn_id, epoch, seq, reason):
        self.received_cancels += 1
        websocket.send(self._turn_message(
            "cancelled", session_id, turn_id, epoch, seq, reason=str(reason)[:80]
        ))

    def _delay_or_cancel(self, websocket, session_id, turn_id, epoch, next_seq, next_message):
        delay = max(self.delay_s, self.delays_s.get(next_message, 0.0))
        deadline = time.monotonic() + delay
        while time.monotonic() < deadline and not self.stop_event.is_set():
            try:
                raw = websocket.recv(timeout=min(0.01, max(0.001, deadline - time.monotonic())))
            except TimeoutError:
                continue
            except Exception:
                return True
            if isinstance(raw, bytes):
                self.errors.append("unexpected audio after turn_end")
                continue
            try:
                control = decode_control(raw)
            except Exception as exc:
                self.errors.append(str(exc))
                continue
            if (
                control.get("type") == "cancel"
                and control.get("session_id") == session_id
                and control.get("turn_id") == turn_id
            ):
                self._send_cancelled(
                    websocket, session_id, turn_id, epoch, next_seq, control.get("reason", "cancelled")
                )
                return True
        return False

    def _await_audio_end(self, websocket, session_id, turn_id, epoch, next_seq):
        """Consume exact 20 ms input frames until turn_end or local cancellation."""
        while not self.stop_event.is_set():
            try:
                raw = websocket.recv(timeout=0.1)
            except TimeoutError:
                continue
            except Exception:
                return False
            if isinstance(raw, bytes):
                if len(raw) != INPUT_FRAME_BYTES:
                    self.errors.append(f"invalid input frame length {len(raw)}")
                else:
                    self.received_audio_bytes += len(raw)
                continue
            try:
                control = decode_control(raw)
            except Exception as exc:
                self.errors.append(str(exc))
                continue
            if (
                control.get("type") == "cancel"
                and control.get("session_id") == session_id
                and control.get("turn_id") == turn_id
            ):
                self._send_cancelled(
                    websocket, session_id, turn_id, epoch, next_seq, control.get("reason", "cancelled")
                )
                return False
            if (
                control.get("type") == "turn_end"
                and control.get("session_id") == session_id
                and control.get("turn_id") == turn_id
            ):
                return True
            self.errors.append(f"unexpected control during input: {control.get('type')}")
        return False

    def _handler(self, websocket):
        self.connections += 1
        request = getattr(websocket, "request", None)
        headers = getattr(request, "headers", {})
        self.authorization_headers.append(headers.get("Authorization"))
        session_id = None
        current_turn = None
        epoch = 0
        try:
            while not self.stop_event.is_set():
                try:
                    raw = websocket.recv(timeout=0.1)
                except TimeoutError:
                    continue
                except Exception:
                    return
                if isinstance(raw, bytes):
                    self.errors.append("audio arrived before turn_start")
                    continue
                try:
                    message = decode_control(raw)
                except Exception as exc:
                    self.errors.append(str(exc))
                    continue
                kind = message.get("type")
                if kind == "hello":
                    if set(message) != {"type", "protocol", "robot_id"} or message.get("protocol") != PROTOCOL:
                        self.errors.append("invalid hello")
                        websocket.send(encode_control({"type": "error", "message": "invalid hello"}))
                        continue
                    session_id = str(uuid.uuid4())
                    websocket.send(encode_control({
                        "type": "ready",
                        "session_id": session_id,
                        "protocol": PROTOCOL,
                        "simulated": True,
                        "input": {
                            "sample_rate": 16000,
                            "channels": 1,
                            "encoding": "pcm_s16le",
                            "frame_ms": 20,
                        },
                        "output": {
                            "sample_rate": 48000,
                            "channels": 2,
                            "encoding": "pcm_s16le",
                            "header": "ELO2",
                        },
                        "emotions": ["neutral", "curious"],
                        "actions": ["look:left", "nod"],
                        "stt_mode": "windowed",
                        "max_turn_seconds": 30,
                        "audio_queue_frames": 100,
                    }))
                elif kind == "ping" and session_id:
                    websocket.send(encode_control({"type": "pong", "session_id": session_id}))
                elif kind == "turn_start":
                    if session_id is None or message.get("session_id") != session_id:
                        self.errors.append("turn_start session mismatch")
                        continue
                    if message.get("sample_rate") != 16000 or message.get("channels") != 1:
                        self.errors.append("turn_start format mismatch")
                        continue
                    current_turn = str(uuid.UUID(message["turn_id"]))
                    self.turn_starts.append(message)
                    epoch += 1
                    websocket.send(self._turn_message(
                        "turn_started", session_id, current_turn, epoch, 0
                    ))
                    if not self._await_audio_end(websocket, session_id, current_turn, epoch, 1):
                        return
                    outgoing = [
                        ("transcript_partial", {"text": "hello", "engine": "mock", "fallback_used": False,
                                                "provisional": True}),
                        ("transcript_final", {"text": "hello", "engine": "mock", "fallback_used": False,
                                              "confidence": 1.0}),
                        ("emotion", {"emotion": "curious"}),
                        ("action", {"action": "look:left", "request_only": True}),
                        ("clause", {"text": "Hello there.", "clause_index": 0}),
                    ]
                    sequence = 1
                    for event_type, fields in outgoing:
                        if self._delay_or_cancel(
                            websocket, session_id, current_turn, epoch, sequence, event_type
                        ):
                            return
                        websocket.send(self._turn_message(
                            event_type, session_id, current_turn, epoch, sequence, **fields
                        ))
                        sequence += 1
                        if self.disconnect_after == event_type:
                            websocket.close(code=1011, reason="mock disconnect")
                            return
                    for clause, stage, pcm in (
                        (0, "pcm_output", b"\x01\x00\x02\x00"),
                        (0, "pcm_output_chunk_2", b"\x03\x00\x04\x00"),
                    ):
                        if self._delay_or_cancel(
                            websocket, session_id, current_turn, epoch, sequence, stage
                        ):
                            return
                        websocket.send(self._pcm_message(
                            session_id, current_turn, epoch, sequence, clause, pcm
                        ))
                        sequence += 1
                    if self.disconnect_after == "pcm_output":
                        websocket.close(code=1011, reason="mock disconnect")
                        return
                    if self._delay_or_cancel(
                        websocket, session_id, current_turn, epoch, sequence, "turn_done"
                    ):
                        return
                    websocket.send(self._turn_message(
                        "turn_done", session_id, current_turn, epoch, sequence, status="ok"
                    ))
                elif kind == "cancel" and current_turn == message.get("turn_id") and session_id:
                    self._send_cancelled(
                        websocket, session_id, current_turn, epoch, 1, message.get("reason", "cancelled")
                    )
        except Exception as exc:
            if not self.stop_event.is_set():
                self.errors.append(str(exc))

    def start(self):
        try:
            from websockets.sync.server import serve
        except ImportError as exc:
            raise RuntimeError("websockets>=14 is required for mock backend") from exc
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.host, self.port))
        self.port = sock.getsockname()[1]
        sock.listen()
        self.server = serve(
            self._handler,
            sock=sock,
            compression=None,
            max_size=128 * 1024,
            max_queue=4,
            ping_interval=10,
            ping_timeout=10,
        )
        self.thread = threading.Thread(
            target=self.server.serve_forever, name="elo-mock-backend", daemon=True
        )
        self.thread.start()
        return self

    @property
    def uri(self):
        return f"ws://{self.host}:{self.port}/ws/robot/v2"

    def stop(self):
        self.stop_event.set()
        if self.server is not None:
            try:
                self.server.shutdown()
            except Exception:
                pass
        if self.thread is not None:
            self.thread.join(timeout=2.0)

    def __enter__(self):
        return self.start()

    def __exit__(self, exc_type, exc, tb):
        self.stop()
        return False
