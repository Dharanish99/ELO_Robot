from __future__ import annotations

import json
import sys
import threading
import time
import math
from collections import deque
from pathlib import Path

FACE_DIR = Path(__file__).resolve().parent / "face"
if str(FACE_DIR) not in sys.path:
    sys.path.insert(0, str(FACE_DIR))

from animation import FaceController
from timeline import TimelineController
from eye import EyePair
from config import MAX_LOOK_OFFSET_X
from elo_brain.expression import ExpressionDirector
from elo_hal.display_uart import DisplayTransportError, DisplayUART

# Semantic emotion -> exact existing Face V3 timeline segment.
EMOTION_TO_SEGMENT = {
    "neutral": "settle",
    "happy": "happy_bounce",
    "excited": "excited",
    "curious": "curious",
    "thinking": "thinking",
    "confused": "confused",
    "surprised": "surprise",
    "sad": "sad",
    "caring": "sad",
    "playful": "playful_double_wink",
    "sleepy": "drowsy",
    "angry": "angry",
    "scared": "scared_nervous",
}

VALID_SEGMENTS = set(EMOTION_TO_SEGMENT.values())


def _round(v, digits=3):
    return round(float(v), digits)


def build_frame(controller: FaceController) -> dict:
    l = controller.eye_pair.left_eye
    r = controller.eye_pair.right_eye
    frame = {
        "v": 3,
        "seg": controller.timeline.current_name,
        "p": _round(controller.timeline.progress, 4),
        "l": [_round(l.open_amount), _round(l.look_x), _round(l.look_y), _round(l.scale)],
        "r": [_round(r.open_amount), _round(r.look_x), _round(r.look_y), _round(r.scale)],
        "fa": _round(controller.face_alpha),
        "b": int(max(0, min(255, round(controller.blush_state.alpha)))),
    }
    if controller.timeline.current_name == "intro":
        i = controller.intro_state
        frame["i"] = {"t": i.text_to_show, "a": _round(i.text_alpha), "c": 1 if i.show_cursor else 0}
    elif controller.intro_state.text_to_show:
        frame["i"] = {"t": controller.intro_state.text_to_show, "a": _round(controller.intro_state.text_alpha), "c": 0}

    particles = []
    for p in controller.sleep_particles.particles[:8]:
        particles.append([_round(p.x), _round(p.y), int(p.size), int(p.alpha)])
    if particles:
        frame["z"] = particles
    return frame


class DisplayController:
    """Single logical face writer with non-blocking animation and UART workers."""

    def __init__(self, port: str, baudrate: int, fps: float = 25.0,
                 transport: DisplayUART | None = None, window_size: int = 4,
                 ack_deadline_ms: int = 300):
        self.port = port
        self.baudrate = baudrate
        self.fps = max(5.0, fps)
        self.window_size = max(1, int(window_size))
        self.ack_deadline_s = max(0.01, int(ack_deadline_ms) / 1000.0)
        self.transport = transport or DisplayUART(port, baudrate)
        self.director = ExpressionDirector("settle")
        self.controller = FaceController(eye_pair=EyePair(), timeline=TimelineController())

        # IMPORTANT:
        # FaceController.update() only invokes segment handlers when
        # timeline_driven=True.  ELO needs manual semantic emotions, so we keep
        # the showcase timeline disabled and call the selected segment handler
        # ourselves while looping inside that segment.
        self.controller.timeline_driven = False

        self.lock = threading.RLock()
        self.running = False
        self.thread = None
        self.io_thread = None
        self.connected = False
        self.last_error = ""
        self.seq = 0
        self._segment_started_at = time.monotonic()
        self._manual_segment_elapsed = 0.0
        self._last_sent_segment = None
        self._pending_frame = None
        self._frame_lock = threading.Lock()
        self._outstanding: dict[int, float] = {}
        self._ack_latencies = deque(maxlen=256)
        self._metrics = {"sent": 0, "acked": 0, "nacked": 0, "ack_timeouts": 0,
                         "stale_frames_dropped": 0, "animation_frames": 0,
                         "animation_deadline_misses": 0, "animation_loop_max_ms": 0.0,
                         "last_ack_ms": None}

    def set_emotion(self, emotion: str, source: str = "legacy-emotion", ttl_s: float = 3.0):
        semantic = str(emotion).strip().lower()
        segment = EMOTION_TO_SEGMENT.get(semantic, semantic if semantic in VALID_SEGMENTS else self.director.baseline_segment)
        self.director.request(segment, "transient", source, ttl_s=ttl_s)

    def set_segment(self, segment: str, source: str = "legacy-segment", layer: str = "transient",
                    ttl_s: float | None = 2.0):
        requested = str(segment).strip().lower()
        if requested not in VALID_SEGMENTS:
            requested = "settle"
        self.director.request(requested, layer, source, ttl_s=ttl_s)
        print(f"[DISPLAY] requested segment={requested}")

    def _send(self, frame: dict, now: float):
        payload = json.dumps(frame, separators=(",", ":"), ensure_ascii=True)
        line = f"FRAME {self.seq} {payload}\n".encode("utf-8")
        seq = self.seq
        self.transport.write(line)
        self._outstanding[seq] = now + self.ack_deadline_s
        self._metrics["sent"] += 1
        if self._last_sent_segment != frame.get("seg"):
            self._last_sent_segment = frame.get("seg")
            print(f"[DISPLAY] active segment={self._last_sent_segment} sent seq={seq}")

        self.seq = (seq + 1) & 0xFFFFFFFF

    def _handle_ack(self, raw: bytes, now: float) -> None:
        text = raw.decode("utf-8", errors="ignore").strip()
        if not text:
            return
        parts = text.split(maxsplit=2)
        if len(parts) < 2 or parts[0] not in {"ACK", "NACK"}:
            if text.startswith("ERROR"):
                self.last_error = f"display ESP32: {text[:200]}"
            return
        try:
            seq = int(parts[1])
        except ValueError:
            return
        deadline = self._outstanding.pop(seq, None)
        if deadline is None:
            return
        latency_ms = max(0.0, (self.ack_deadline_s - max(0.0, deadline - now)) * 1000.0)
        self._metrics["last_ack_ms"] = round(latency_ms, 2)
        self._ack_latencies.append(latency_ms)
        if parts[0] == "ACK":
            self._metrics["acked"] += 1
        else:
            self._metrics["nacked"] += 1
            self.last_error = f"display NACK seq={seq}: {text[:200]}"

    def _io_loop(self):
        retry_at = 0.0
        while self.running:
            now = time.monotonic()
            if not self.connected:
                if now < retry_at:
                    time.sleep(min(0.05, retry_at - now))
                    continue
                try:
                    self.transport.acquire()
                    self.connected = True
                    self.last_error = ""
                    self._outstanding.clear()
                    print(f"[DISPLAY] connected port={self.port} baud={self.baudrate}")
                except Exception as exc:
                    self.last_error = f"display connect: {exc}"
                    retry_at = now + 1.0
                    continue
            try:
                raw = self.transport.readline()
                if raw:
                    self._handle_ack(raw, time.monotonic())
                now = time.monotonic()
                for seq, deadline in tuple(self._outstanding.items()):
                    if deadline <= now:
                        self._outstanding.pop(seq, None)
                        self._metrics["ack_timeouts"] += 1
                        self.last_error = f"display ACK timeout seq={seq}"
                if len(self._outstanding) < self.window_size:
                    with self._frame_lock:
                        pending = self._pending_frame
                        self._pending_frame = None
                    if pending is not None:
                        frame, queued_at = pending
                        if now - queued_at > self.ack_deadline_s:
                            self._metrics["stale_frames_dropped"] += 1
                        else:
                            self._send(frame, now)
            except (DisplayTransportError, OSError) as exc:
                self.last_error = f"display transport: {exc}"
                self.connected = False
                self._outstanding.clear()
                try:
                    self.transport.close()
                except Exception:
                    pass
                retry_at = time.monotonic() + 1.0
            except Exception as exc:
                self.last_error = f"display scheduler: {exc}"
                time.sleep(0.01)

    def _apply_manual_segment(self, dt: float):
        """Run the selected existing animation without advancing the showcase timeline."""
        name = self.controller.timeline.current_name
        handler = self.controller._segment_handlers.get(name)
        if handler is None:
            self.controller._update_settle(0.0, 0.0, dt)
            return

        duration = max(0.1, self.controller.timeline.current_duration)
        self._manual_segment_elapsed = (self._manual_segment_elapsed + max(0.0, dt)) % duration
        progress = self._manual_segment_elapsed / duration
        handler(progress, self._manual_segment_elapsed, dt)

    def _loop(self):
        period = 1.0 / self.fps
        last = time.monotonic()

        while self.running:
            loop_started = time.monotonic()
            now = loop_started
            try:
                expression = self.director.effective()
                requested = expression.segment

                current = self.controller.timeline.current_name
                if requested != current:
                    self.controller.timeline.jump_to(requested)
                    self.controller.snap_to_targets()
                    self._manual_segment_elapsed = 0.0
                    print(f"[DISPLAY] switched {current} -> {requested}")

                dt = min(0.10, max(0.0, now - last))
                last = now

                # THIS is the critical fix.  In manual mode the old code only
                # changed `seg` in the JSON; it never executed the selected
                # segment handler, so eyes stayed at the previous targets.
                self._apply_manual_segment(dt)
                if expression.gaze_bearing_rad is not None:
                    max_bearing = 1.5707963267948966
                    bearing = max(-max_bearing, min(max_bearing, expression.gaze_bearing_rad))
                    gaze_x = bearing / max_bearing * MAX_LOOK_OFFSET_X
                    self.controller.set_target_look(gaze_x, self.controller.target_look_y)
                self.controller.update(dt)

                frame = build_frame(self.controller)
                # Independent keep-alive and speech envelope preserve the existing V3 wire format.
                gaze = getattr(self, 'gaze_bearing', None)
                if expression.gaze_bearing_rad is None and gaze is not None:
                    offset = -max(-1.0,min(1.0,gaze / 1.57)) * MAX_LOOK_OFFSET_X
                    frame['l'][1] = frame['r'][1] = round(offset,3)
                rms = min(0.15,max(0.0,getattr(self,'speech_rms',0.0)))
                blink_phase = now % 4.7
                blink = 1.0 if blink_phase > 0.15 else abs(blink_phase-0.075)/0.075
                for eye in ('l','r'):
                    frame[eye][0] = round(min(1.0,frame[eye][0]*(1+0.10*rms))*blink,3)
                    frame[eye][3] = round(frame[eye][3]*(1+0.012*math.sin(now*1.9)+0.08*rms),3)
                with self._frame_lock:
                    if self._pending_frame is not None:
                        self._metrics["stale_frames_dropped"] += 1
                    self._pending_frame = (frame, now)
                self._metrics["animation_frames"] += 1
            except Exception as exc:
                self.last_error = f"display: {exc}"
                print(f"[DISPLAY] animation error: {exc}")
                time.sleep(0.2)

            elapsed = time.monotonic() - loop_started
            self._metrics["animation_loop_max_ms"] = max(
                self._metrics["animation_loop_max_ms"], elapsed * 1000.0
            )
            if elapsed > period:
                self._metrics["animation_deadline_misses"] += 1
            time.sleep(max(0.0, period - elapsed))

    def start(self):
        if self.running:
            return
        self.running = True
        self.thread = threading.Thread(target=self._loop, name="elo-display", daemon=True)
        self.io_thread = threading.Thread(target=self._io_loop, name="elo-display-uart", daemon=True)
        self.thread.start()
        self.io_thread.start()

    def stop(self):
        self.running = False
        if self.thread:
            self.thread.join(timeout=2)
        if self.io_thread:
            self.io_thread.join(timeout=2)
        self.transport.close()
        self.connected = False

    @staticmethod
    def _percentile(values, percentile):
        if not values:
            return None
        ordered = sorted(values)
        index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * percentile))))
        return round(float(ordered[index]), 2)

    def snapshot(self):
        metrics = dict(self._metrics)
        return {
            "connected": self.connected,
            "segment": self.director.effective().segment,
            "last_error": self.last_error,
            "transport": metrics,
            "ack_latency_ms": {
                "p50": self._percentile(self._ack_latencies, 0.50),
                "p95": self._percentile(self._ack_latencies, 0.95),
                "p99": self._percentile(self._ack_latencies, 0.99),
            },
        }
