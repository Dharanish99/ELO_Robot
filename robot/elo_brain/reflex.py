"""Independent motor authority: bounded mailbox, local STOP and stale-intent watchdog."""
from __future__ import annotations

import threading
import time
from .contracts import MotionRequest
from .motion import SafetyGate


class ReflexLoop:
    def __init__(self, sensors, output, enabled=False, hz=100.0):
        self.sensors, self.output = sensors, output
        self.enabled = bool(enabled)
        self.gate = SafetyGate()
        self.period = 1.0 / hz
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._latched = True
        self._intent = MotionRequest.stop(time.time(), "startup")
        self._received_at = 0.0
        self.last_output = MotionRequest.stop(time.time(), "startup", "plane_r")
        self.last_error = ""
        self.thread = threading.Thread(target=self._run, name="elo-plane-r", daemon=True)

    def submit(self, intent):
        with self._lock:
            self._intent = intent
            self._received_at = time.monotonic()

    def resume(self):
        with self._lock:
            self._intent = MotionRequest.stop(time.time(), "resuming")
            self._received_at = time.monotonic()
            self._latched = False

    def halt(self):
        # Same lock as the final write: no command can overtake a returned STOP.
        with self._lock:
            self._latched = True
            self.gate.reset()
            self.last_output = MotionRequest.stop(time.time(), "local_stop", "plane_r")
            self.output.stop()

    def tick(self, now=None, monotonic_now=None):
        wall = time.time() if now is None else now
        mono = time.monotonic() if monotonic_now is None else monotonic_now
        sensors = self.sensors()
        with self._lock:
            expired = not 0 <= mono - self._received_at <= min(self._intent.ttl_s, 0.15)
            result = self.gate.apply(self._intent, sensors, now=wall, dt=self.period,
                                     emergency_stop=self._latched or expired or not self.enabled)
            self.output.apply(result, enabled=self.enabled, now=wall)
            self.last_output = result
            return result

    def _run(self):
        while not self._stop.is_set():
            started = time.monotonic()
            try:
                self.tick()
            except Exception as exc:
                self.last_error = str(exc)
                self.halt()
            self._stop.wait(max(0.0, self.period - (time.monotonic() - started)))

    def start(self):
        self.thread.start()

    def close(self):
        self._stop.set()
        self.halt()
        if self.thread.is_alive():
            self.thread.join(1.0)
