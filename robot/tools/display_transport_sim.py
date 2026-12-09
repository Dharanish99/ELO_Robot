#!/usr/bin/env python3
"""Exercise the active display scheduler against a deterministic UART fault peer."""
from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from elo_core.display import DisplayController
from elo_hal.display_sim import SimulatedDisplayTransport


def run_simulation(duration_s: float = 0.95) -> dict:
    target_bearing_rad = 0.25
    transport = SimulatedDisplayTransport(
        ack_delay_s=0.006,
        lost_sequences=(1,),
        nack_sequences=(3,),
        burst_delay_s=0.035,
        burst_every=4,
        slow_reader_s=0.004,
        write_delay_s=0.09,
    )
    display = DisplayController("SIMULATED-UART", 115200, fps=20.0,
                                transport=transport, window_size=2,
                                ack_deadline_ms=120)
    now = time.monotonic()
    display.director.set_affect_baseline("curious", now=now)
    display.director.request("settle", "keep_alive", "simulated-keep-alive", now=now)
    display.director.request("thinking", "conversation", "simulated-conversation",
                              now=now, gaze_bearing_rad=target_bearing_rad)
    blink_probe = type(display.controller.blink)()
    blink_probe.trigger()
    blink_closed_samples = 0
    for _ in range(100):
        blink_closed_samples += int(blink_probe.update(0.005) <= 0.05)
    blink_duration_ms = blink_closed_samples * 5.0
    display.start()
    transient_started = None
    transient_restored_ms = None
    try:
        time.sleep(0.18)
        transient_started = time.monotonic()
        display.director.request("surprise", "transient", "simulated-obstacle",
                                 now=transient_started, ttl_s=0.24)
        deadline = transient_started + max(0.50, duration_s - 0.18)
        while time.monotonic() < deadline:
            if transient_restored_ms is None and display.director.effective().segment == "thinking":
                if time.monotonic() >= transient_started + 0.24:
                    transient_restored_ms = (time.monotonic() - transient_started) * 1000.0
            time.sleep(0.01)
    finally:
        display.stop()

    snapshot = display.snapshot()
    frames = list(transport.frames)
    segments = [str(frame.get("seg", "")) for frame in frames]
    gaze_errors = []
    closed_indices = []
    static_face_frames = 0
    previous_face = None
    for index, frame in enumerate(frames):
        left, right = frame.get("l", ()), frame.get("r", ())
        if len(left) >= 3 and len(right) >= 3:
            face_state = (tuple(left), tuple(right))
            if face_state == previous_face:
                static_face_frames += 1
            previous_face = face_state
            if frame.get("seg") == "thinking":
                actual_bearing = float(left[1]) / max(1.0, float(__import__("config").MAX_LOOK_OFFSET_X)) * (math.pi / 2.0)
                gaze_errors.append(abs(actual_bearing - target_bearing_rad))
            if float(left[0]) <= 0.05 and float(right[0]) <= 0.05:
                closed_indices.append(index)
    returned_after_transient = ("surprise" in segments and bool(segments)
                                and segments[-1] == "thinking"
                                and transient_restored_ms is not None)
    scheduler = snapshot["transport"]
    checks = {
        "animation_kept_running": scheduler["animation_frames"] >= 6,
        "nack_observed": scheduler["nacked"] >= 1,
        "lost_ack_timed_out": scheduler["ack_timeouts"] >= 1,
        "old_pending_frames_coalesced": scheduler["stale_frames_dropped"] >= 1,
        "latest_expression_restored": returned_after_transient,
        "blink_observed": blink_closed_samples > 0,
        "gaze_error_measured": bool(gaze_errors),
        "animation_loop_below_100ms": scheduler["animation_loop_max_ms"] < 100.0,
    }
    return {
        "classification": "SIMULATED PASS" if all(checks.values()) else "SIMULATED FAIL",
        "evidence": "fault-injected UART scheduler simulation; no physical UART timing claim",
        "checks": checks,
        "metrics": {
            "frame_count": scheduler["animation_frames"],
            "serial_frames_sent": scheduler["sent"],
            "static_face_frames": static_face_frames,
            "blink_closed_ms_simulated": blink_duration_ms,
            "blink_closed_frame_count": len(closed_indices),
            "transient_expiry_ms_simulated": transient_restored_ms,
            "gaze_error_mae_rad_simulated": (sum(gaze_errors) / len(gaze_errors) if gaze_errors else None),
            "animation_deadline_misses": scheduler["animation_deadline_misses"],
            "animation_loop_max_ms": scheduler["animation_loop_max_ms"],
            "ack_timeouts": scheduler["ack_timeouts"],
            "nacks": scheduler["nacked"],
            "stale_frames_dropped": scheduler["stale_frames_dropped"],
            "ack_latency_ms": snapshot["ack_latency_ms"],
        },
        "layers": ["keep_alive", "affect", "conversation", "transient"],
        "segments_observed": list(dict.fromkeys(segments)),
        "latest_segment": segments[-1] if segments else None,
        "physical_authority": "disabled",
    }


def main() -> int:
    report = run_simulation()
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0 if report["classification"] == "SIMULATED PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
