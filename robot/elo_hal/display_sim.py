from __future__ import annotations

import json
import re
import threading
import time

from .display_uart import DisplayTransportError


class SimulatedDisplayTransport:
    """Fault-injection UART peer for scheduler logic; it does not emulate UART timing fidelity."""

    _FRAME = re.compile(rb"^FRAME\s+(\d+)\s+")

    def __init__(self, ack_delay_s: float = 0.005, lost_sequences=(), nack_sequences=(),
                 burst_delay_s: float = 0.0, burst_every: int = 0,
                 slow_reader_s: float = 0.0, write_delay_s: float = 0.0) -> None:
        self.ack_delay_s = max(0.0, float(ack_delay_s))
        self.lost_sequences = set(int(value) for value in lost_sequences)
        self.nack_sequences = set(int(value) for value in nack_sequences)
        self.burst_delay_s = max(0.0, float(burst_delay_s))
        self.burst_every = max(0, int(burst_every))
        self.slow_reader_s = max(0.0, float(slow_reader_s))
        self.write_delay_s = max(0.0, float(write_delay_s))
        self.pending: list[tuple[float, int, str]] = []
        self.written: list[int] = []
        self.frames: list[dict] = []
        self.acquired = False
        self.lock = threading.Lock()
        self.write_durations_s: list[float] = []

    def acquire(self) -> None:
        self.acquired = True

    def write(self, payload: bytes) -> int:
        started = time.monotonic()
        if not self.acquired:
            raise DisplayTransportError("simulator is not acquired")
        match = self._FRAME.match(bytes(payload))
        if match is None:
            raise DisplayTransportError("invalid simulated FRAME packet")
        sequence = int(match.group(1))
        # Validate that the embedded V3 frame is valid JSON before scheduling an ACK.
        try:
            frame = json.loads(bytes(payload).split(b" ", 2)[2])
        except Exception as exc:
            raise DisplayTransportError(f"invalid frame JSON: {exc}") from exc
        if self.write_delay_s:
            time.sleep(self.write_delay_s)
        if sequence not in self.lost_sequences:
            delay = self.ack_delay_s
            if self.burst_every and (len(self.written) + 1) % self.burst_every == 0:
                delay += self.burst_delay_s
            outcome = "NACK" if sequence in self.nack_sequences else "ACK"
            with self.lock:
                self.pending.append((time.monotonic() + delay, sequence, outcome))
                self.pending.sort(key=lambda item: item[0])
        self.written.append(sequence)
        self.frames.append(frame)
        self.write_durations_s.append(time.monotonic() - started)
        return len(payload)

    def readline(self) -> bytes:
        if not self.acquired:
            raise DisplayTransportError("simulator is not acquired")
        if self.slow_reader_s:
            time.sleep(self.slow_reader_s)
        with self.lock:
            if not self.pending or self.pending[0][0] > time.monotonic():
                return b""
            _, sequence, outcome = self.pending.pop(0)
        return f"{outcome} {sequence}\n".encode("ascii")

    def close(self) -> None:
        self.acquired = False
        with self.lock:
            self.pending.clear()
