from __future__ import annotations

import time
import threading

from .contracts import ExpressionRequest


class ExpressionDirector:
    """Single logical owner for layered face requests and transient expiry."""

    LAYERS = {"keep_alive": 0, "affect": 1, "conversation": 2, "transient": 3, "safety": 4}
    KNOWN_SEGMENTS = {
        "settle", "happy_bounce", "excited", "curious", "thinking", "confused",
        "surprise", "sad", "playful_double_wink", "drowsy", "angry", "scared_nervous",
    }
    SEMANTIC_SEGMENTS = {
        "neutral": "settle", "happy": "happy_bounce", "surprised": "surprise",
        "playful": "playful_double_wink", "sleepy": "drowsy", "caring": "sad",
    }

    def __init__(self, baseline_segment: str = "curious") -> None:
        self.baseline_segment = self._normalize_segment(baseline_segment, "settle")
        self.requests: dict[tuple[str, str], ExpressionRequest] = {}
        self._lock = threading.RLock()

    def _normalize_segment(self, segment: str, fallback: str | None = None) -> str:
        value = str(segment).strip().lower()
        value = self.SEMANTIC_SEGMENTS.get(value, value)
        if value in self.KNOWN_SEGMENTS:
            return value
        return fallback or self.baseline_segment

    def set_affect_baseline(self, segment: str, now: float | None = None) -> ExpressionRequest:
        timestamp = time.monotonic() if now is None else float(now)
        normalized = self._normalize_segment(segment, self.baseline_segment)
        with self._lock:
            self.baseline_segment = normalized
            return self.request(normalized, "affect", "affect", now=timestamp)

    def request(self, segment: str, layer: str, source: str, now: float | None = None,
                ttl_s: float | None = None, intensity: float = 1.0,
                gaze_bearing_rad: float | None = None) -> ExpressionRequest:
        timestamp = time.monotonic() if now is None else float(now)
        if layer not in self.LAYERS:
            raise ValueError(f"unsupported expression layer: {layer}")
        normalized = self._normalize_segment(segment, self.baseline_segment)
        expiry = timestamp + max(0.01, float(ttl_s)) if ttl_s is not None else None
        request = ExpressionRequest(source, layer, normalized, timestamp, expiry, intensity, gaze_bearing_rad)
        with self._lock:
            self.requests[(layer, source)] = request
        return request

    def clear(self, source: str, layer: str | None = None) -> None:
        with self._lock:
            keys = [key for key in self.requests if key[1] == source and (layer is None or key[0] == layer)]
            for key in keys:
                self.requests.pop(key, None)

    def effective(self, now: float | None = None) -> ExpressionRequest:
        timestamp = time.monotonic() if now is None else float(now)
        with self._lock:
            expired = [key for key, request in self.requests.items()
                       if request.expires_at is not None and request.expires_at <= timestamp]
            for key in expired:
                self.requests.pop(key, None)
            if not any(layer == "affect" for layer, _ in self.requests):
                self.request(self.baseline_segment, "affect", "affect", now=timestamp)
            candidates = list(self.requests.values())
            return max(candidates, key=lambda request: (
                self.LAYERS[request.layer], request.requested_at, request.source
            ))
