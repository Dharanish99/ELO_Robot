"""Bounded, rotating JSONL traces without text, raw audio or secrets."""

from __future__ import annotations

import json
import logging
import logging.handlers
import queue
import time
from pathlib import Path


class TraceSink:
    def __init__(self, path: str):
        self.queue = queue.Queue(maxsize=1024)
        self.dropped = 0
        self.handler = self.listener = None
        if path:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            self.handler = logging.handlers.RotatingFileHandler(
                path, maxBytes=5_000_000, backupCount=3, encoding="utf-8"
            )
            self.handler.setFormatter(logging.Formatter("%(message)s"))
            self.listener = logging.handlers.QueueListener(self.queue, self.handler)
            self.listener.start()

    def write(self, record):
        if self.listener is None:
            return
        try:
            self.queue.put_nowait(
                logging.LogRecord("v2.trace", logging.INFO, "", 0, json.dumps(record), (), None)
            )
        except queue.Full:
            self.dropped += 1

    def close(self):
        if self.listener:
            # Shutdown runs off the event loop. Ensure room for the sentinel.
            self.queue.join()
            self.listener.stop()
            self.handler.close()


class Trace:
    def __init__(self, sink, session_id, turn_id, simulated):
        self.sink = sink
        self.start = time.perf_counter()
        self.stages = {}
        self.details = {}
        self.record = dict(
            session_id=session_id, turn_id=turn_id, simulated=simulated, unix_time=time.time()
        )
        self.written = False
        self.mark("turn_start")

    def mark(self, stage, **details):
        self.stages.setdefault(stage, round((time.perf_counter() - self.start) * 1000, 3))
        if details:
            self.details[stage] = details

    def finish(self, status, code=None):
        if self.written:
            return
        self.written = True
        from app.core.metrics import metrics

        metrics().increment("v2_turns")
        metrics().increment("v2_" + status)
        for name, end, start in (
            ("v2_first_audio_ms", "pcm_tx", "endpoint"),
            ("v2_cancellation_ms", "cancel_complete", "cancel_requested"),
            ("v2_llm_ttft_ms", "llm_ttft", "llm_request"),
        ):
            if end in self.stages and start in self.stages:
                metrics().record_latency(name, self.stages[end] - self.stages[start])
        self.sink.write(
            {
                **self.record,
                "status": status,
                "code": code,
                "stages_ms": self.stages,
                "details": self.details,
            }
        )


def summarize(records):
    def distribution(values):
        if not values:
            return {"count": 0, "p50": None, "p95": None, "p99": None}
        import numpy as np

        return {
            "count": len(values),
            **{f"p{p}": round(float(np.percentile(values, p)), 3) for p in (50, 95, 99)},
        }

    first, cancel, duration, ttft = [], [], [], []
    emotion_before = eligible = 0
    for record in records:
        stages = record["stages_ms"]
        for output, end, start in (
            (first, "pcm_tx", "endpoint"),
            (cancel, "cancel_complete", "cancel_requested"),
            (duration, "turn_done", "turn_start"),
            (ttft, "llm_ttft", "llm_request"),
        ):
            if end in stages and start in stages:
                output.append(stages[end] - stages[start])
        if "clause1" in stages:
            eligible += 1
            emotion_before += stages.get("emotion", float("inf")) <= stages["clause1"]
    return {
        "turns": len(records),
        "failures": sum(r["status"] == "error" for r in records),
        "disconnected": sum(r["status"] == "disconnected" for r in records),
        "cancelled": sum(r["status"] == "cancelled" for r in records),
        "simulated": all(r.get("simulated", False) for r in records) if records else None,
        "first_audio_ms": distribution(first),
        "cancellation_ms": distribution(cancel),
        "turn_duration_ms": distribution(duration),
        "llm_ttft_ms": distribution(ttft),
        "emotion_before_clause_fraction": emotion_before / eligible if eligible else None,
    }
