from __future__ import annotations

from dataclasses import dataclass
import struct
import time
import uuid


_HEADER = struct.Struct(">4sBB16sIQI")
_MAGIC = b"ELO2"
_VERSION = 2
_MAX_PAYLOAD = 64 * 1024


@dataclass(frozen=True)
class PCMChunk:
    stream_id: str
    sequence: int
    timestamp_ns: int
    pcm_s16le: bytes
    flags: int = 0

    def encode(self) -> bytes:
        try:
            stream_bytes = uuid.UUID(str(self.stream_id)).bytes
        except (ValueError, AttributeError) as exc:
            raise ValueError("stream_id must be a UUID") from exc
        payload = bytes(self.pcm_s16le)
        if not payload or len(payload) > _MAX_PAYLOAD or len(payload) % 2:
            raise ValueError("PCM payload must be non-empty, even-sized, and at most 64 KiB")
        if not 0 <= int(self.sequence) <= 0xFFFFFFFF:
            raise ValueError("sequence is outside uint32 range")
        if not 0 <= int(self.flags) <= 0xFF:
            raise ValueError("flags are outside uint8 range")
        timestamp = int(self.timestamp_ns)
        if timestamp < 0 or timestamp > 0xFFFFFFFFFFFFFFFF:
            raise ValueError("timestamp_ns is outside uint64 range")
        return _HEADER.pack(_MAGIC, _VERSION, int(self.flags), stream_bytes,
                            int(self.sequence), timestamp, len(payload)) + payload

    @classmethod
    def decode(cls, packet: bytes) -> "PCMChunk":
        data = bytes(packet)
        if len(data) < _HEADER.size:
            raise ValueError("truncated PCM chunk header")
        magic, version, flags, stream_bytes, sequence, timestamp_ns, payload_size = _HEADER.unpack_from(data)
        if magic != _MAGIC or version != _VERSION:
            raise ValueError("unsupported PCM chunk header")
        payload = data[_HEADER.size:]
        if payload_size != len(payload) or not payload or payload_size > _MAX_PAYLOAD or payload_size % 2:
            raise ValueError("PCM chunk length is invalid")
        return cls(str(uuid.UUID(bytes=stream_bytes)), sequence, timestamp_ns, payload, flags)


class VoiceTurnRegistry:
    """Rejects duplicate, out-of-order, cancelled and stale turn events."""

    def __init__(self) -> None:
        self.turn_id: str | None = None
        self.last_sequence = -1
        self.cancelled = False
        self.completed = False
        self.started_at = 0.0

    def begin(self, turn_id: str | None = None, now: float | None = None) -> str:
        self.turn_id = str(uuid.UUID(turn_id)) if turn_id else str(uuid.uuid4())
        self.last_sequence = -1
        self.cancelled = False
        self.completed = False
        self.started_at = time.monotonic() if now is None else float(now)
        return self.turn_id

    def accept(self, turn_id: str, sequence: int) -> bool:
        if turn_id != self.turn_id or self.cancelled or self.completed:
            return False
        sequence = int(sequence)
        if sequence <= self.last_sequence:
            return False
        self.last_sequence = sequence
        return True

    def cancel(self, turn_id: str) -> bool:
        if turn_id != self.turn_id or self.completed:
            return False
        self.cancelled = True
        return True

    def complete(self, turn_id: str) -> bool:
        if turn_id != self.turn_id or self.cancelled:
            return False
        self.completed = True
        return True
