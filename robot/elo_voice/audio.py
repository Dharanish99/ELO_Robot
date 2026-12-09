from __future__ import annotations

from collections import deque
import threading
import time

from elo_hal.audio import AudioPlaybackStreamHandle, AudioProcessBackend, AudioStreamHandle


class PCM16RingBuffer:
    """Bounded, frame-aligned PCM queue which drops oldest audio on overflow."""

    def __init__(self, capacity_bytes: int, channels: int = 1) -> None:
        self.frame_bytes = int(channels) * 2
        if self.frame_bytes <= 0 or capacity_bytes < self.frame_bytes:
            raise ValueError("capacity must hold at least one PCM16 frame")
        self.capacity_bytes = int(capacity_bytes) - (int(capacity_bytes) % self.frame_bytes)
        self._chunks: deque[bytes] = deque()
        self._bytes = 0
        self._dropped_bytes = 0
        self._closed = False
        self._condition = threading.Condition()

    def write(self, pcm: bytes) -> int:
        data = bytes(pcm)
        if len(data) % self.frame_bytes:
            data = data[:len(data) - (len(data) % self.frame_bytes)]
        if not data:
            return 0
        with self._condition:
            if self._closed:
                raise RuntimeError("ring buffer is closed")
            if len(data) > self.capacity_bytes:
                trim = len(data) - self.capacity_bytes
                trim += (-trim) % self.frame_bytes
                self._dropped_bytes += trim
                data = data[trim:]
            excess = self._bytes + len(data) - self.capacity_bytes
            while excess > 0:
                old = self._chunks.popleft()
                drop = min(len(old), excess)
                drop -= drop % self.frame_bytes
                if drop == 0:
                    drop = min(len(old), self.frame_bytes)
                self._bytes -= drop
                self._dropped_bytes += drop
                excess -= drop
                if drop < len(old):
                    self._chunks.appendleft(old[drop:])
            self._chunks.append(data)
            self._bytes += len(data)
            self._condition.notify_all()
            return len(data)

    def read(self, max_bytes: int, timeout_s: float | None = None) -> bytes:
        size = int(max_bytes) - (int(max_bytes) % self.frame_bytes)
        if size <= 0:
            return b""
        deadline = None if timeout_s is None else time.monotonic() + max(0.0, timeout_s)
        with self._condition:
            while self._bytes == 0 and not self._closed:
                if deadline is None:
                    self._condition.wait()
                else:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return b""
                    self._condition.wait(remaining)
            if self._bytes == 0:
                return b""
            output = bytearray()
            while self._chunks and len(output) < size:
                chunk = self._chunks.popleft()
                needed = size - len(output)
                take = min(needed, len(chunk))
                take -= take % self.frame_bytes
                output.extend(chunk[:take])
                self._bytes -= take
                if take < len(chunk):
                    self._chunks.appendleft(chunk[take:])
            return bytes(output)

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._condition.notify_all()

    def snapshot(self) -> dict[str, int | bool]:
        with self._condition:
            return {"buffered_bytes": self._bytes, "capacity_bytes": self.capacity_bytes,
                    "dropped_bytes": self._dropped_bytes, "closed": self._closed}


class StreamingAudioRuntime:
    """Opt-in persistent ALSA capture/playback adapter for protocol 2 experiments."""

    def __init__(self, audio_hal: AudioProcessBackend,
                 ring_capacity_s: float = 2.0) -> None:
        self.audio_hal = audio_hal
        audio = audio_hal.audio
        self.ring_capacity_s = max(0.25, float(ring_capacity_s))
        self.capture_ring = self._new_ring()
        self.capture: AudioStreamHandle | None = None
        self.playback: AudioPlaybackStreamHandle | None = None
        self._lock = threading.RLock()

    def _new_ring(self) -> PCM16RingBuffer:
        audio = self.audio_hal.audio
        capacity = int(audio.capture_rate_hz * self.ring_capacity_s) * audio.capture_channels * 2
        return PCM16RingBuffer(max(audio.capture_channels * 2, capacity), audio.capture_channels)

    def start_capture(self) -> None:
        with self._lock:
            if self.capture is not None and self.capture.running:
                return
            self.capture_ring = self._new_ring()
            self.capture = self.audio_hal.start_stream(self.capture_ring.write)

    def read_capture(self, max_bytes: int = 3200, timeout_s: float = 0.1) -> bytes:
        return self.capture_ring.read(max_bytes, timeout_s)

    def start_playback(self) -> None:
        with self._lock:
            if self.playback is None or not self.playback.running:
                self.playback = self.audio_hal.start_playback_stream()

    def play_chunk(self, pcm: bytes) -> None:
        with self._lock:
            playback = self.playback
        if playback is None:
            raise RuntimeError("playback stream is not active")
        playback.write(pcm)

    def stop_capture(self) -> None:
        with self._lock:
            handle = self.capture
            self.capture = None
        self.capture_ring.close()
        if handle is not None:
            self.audio_hal.stop_stream(handle)

    def stop_playback(self) -> None:
        with self._lock:
            handle = self.playback
            self.playback = None
        if handle is not None:
            handle.stop()

    def cancel(self) -> None:
        self.stop_capture()
        self.stop_playback()

    def snapshot(self) -> dict:
        with self._lock:
            return {"capture_active": bool(self.capture and self.capture.running),
                    "playback_active": bool(self.playback and self.playback.running),
                    "ring": self.capture_ring.snapshot()}
