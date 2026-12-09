"""
ELO AI Backend — Metrics Collector
Simple in-process metrics store; no external dependencies.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from threading import Lock
from typing import Deque, Dict


@dataclass
class _Histogram:
    values: Deque[float] = field(default_factory=lambda: deque(maxlen=4096))
    _lock: Lock = field(default_factory=Lock, repr=False)

    def record(self, value: float) -> None:
        with self._lock:
            self.values.append(value)

    def snapshot(self) -> dict:
        with self._lock:
            vs = list(self.values)
        if not vs:
            return {"count": 0, "mean_ms": None, "min_ms": None, "max_ms": None}
        return {
            "count": len(vs),
            "mean_ms": round(sum(vs) / len(vs), 2),
            "min_ms": round(min(vs), 2),
            "max_ms": round(max(vs), 2),
        }


class MetricsCollector:
    """Thread-safe, in-process metrics collector."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._counters: Dict[str, int] = defaultdict(int)
        self._histograms: Dict[str, _Histogram] = {}
        self._start_time = time.monotonic()

    # ── Counters ──────────────────────────────────────────────────────────────

    def increment(self, name: str, amount: int = 1) -> None:
        with self._lock:
            self._counters[name] += amount

    # ── Histograms ────────────────────────────────────────────────────────────

    def record_latency(self, name: str, latency_ms: float) -> None:
        if name not in self._histograms:
            with self._lock:
                if name not in self._histograms:
                    self._histograms[name] = _Histogram()
        self._histograms[name].record(latency_ms)

    # ── Snapshot ──────────────────────────────────────────────────────────────

    def snapshot(self) -> dict:
        with self._lock:
            counters = dict(self._counters)
            histogram_items = list(self._histograms.items())
        histograms = {name: h.snapshot() for name, h in histogram_items}
        uptime = time.monotonic() - self._start_time
        return {
            "uptime_seconds": round(uptime, 1),
            "counters": counters,
            "latency_histograms": histograms,
        }


# Singleton
_collector = MetricsCollector()


def metrics() -> MetricsCollector:
    return _collector
