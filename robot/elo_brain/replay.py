from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import time
import threading
from typing import Any, Callable, Iterable


@dataclass(frozen=True)
class ReplayEvent:
    sequence: int
    timestamp: float
    event_type: str
    payload: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class BoundedSessionRecorder:
    """In-memory newest-event buffer. Disk writes are explicit and off-loop."""

    def __init__(self, max_events: int = 10000, max_event_bytes: int = 64 * 1024, max_total_bytes: int = 8 * 1024 * 1024) -> None:
        self.max_events = max(1, int(max_events))
        self.max_event_bytes = max(128, int(max_event_bytes))
        self._events: deque[ReplayEvent] = deque(maxlen=self.max_events)
        self._sequence = 0
        self._lock = threading.RLock()
        self._sizes = deque()
        self._total_bytes = 0
        self.max_total_bytes = max(max_event_bytes, int(max_total_bytes))
        self.dropped_events = 0

    def record(self, event_type: str, payload: dict[str, Any], timestamp: float | None = None) -> ReplayEvent:
        if not str(event_type).strip():
            raise ValueError("event_type must be non-empty")
        event_payload = json.loads(json.dumps(payload, allow_nan=False))
        encoded = json.dumps(event_payload, separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(encoded) > self.max_event_bytes:
            raise ValueError("event payload exceeds max_event_bytes")
        with self._lock:
            size = len(encoded)
            while self._events and (len(self._events)>=self.max_events or self._total_bytes+size>self.max_total_bytes):
                self._events.popleft(); self._total_bytes-=self._sizes.popleft(); self.dropped_events+=1
            self._sequence += 1
            event = ReplayEvent(self._sequence, time.time() if timestamp is None else float(timestamp), str(event_type), event_payload)
            self._events.append(event); self._sizes.append(size); self._total_bytes+=size
            return event

    def snapshot(self) -> tuple[ReplayEvent, ...]:
        with self._lock:
            return tuple(self._events)

    def clear(self) -> None:
        with self._lock:
            self._events.clear(); self._sizes.clear(); self._total_bytes=0

    def write_jsonl(self, path: str | Path) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(target.suffix + ".tmp")
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            for event in self.snapshot():
                stream.write(json.dumps(event.to_dict(), ensure_ascii=False, separators=(",", ":"), allow_nan=False))
                stream.write("\n")
        temporary.replace(target)


def read_jsonl(path: str | Path) -> tuple[ReplayEvent, ...]:
    events = []
    with Path(path).open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                raw = json.loads(line)
                event = ReplayEvent(int(raw["sequence"]), float(raw["timestamp"]),
                                    str(raw["event_type"]), dict(raw["payload"]))
            except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                raise ValueError(f"invalid replay record at line {line_number}: {exc}") from exc
            events.append(event)
    return tuple(events)


def replay(events: Iterable[ReplayEvent], handlers: dict[str, Callable[[ReplayEvent], None]],
           realtime: bool = False, speed: float = 1.0) -> int:
    """Dispatch ordered events; realtime mode is intended for offline evaluation only."""
    if speed <= 0.0:
        raise ValueError("speed must be positive")
    ordered = sorted(events, key=lambda event: (event.timestamp, event.sequence))
    dispatched = 0
    previous_timestamp: float | None = None
    for event in ordered:
        if realtime and previous_timestamp is not None:
            delay = max(0.0, event.timestamp - previous_timestamp) / speed
            time.sleep(min(delay, 5.0))
        handler = handlers.get(event.event_type)
        if handler is not None:
            handler(event)
            dispatched += 1
        previous_timestamp = event.timestamp
    return dispatched
