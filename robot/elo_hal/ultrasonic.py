from __future__ import annotations

import threading
import time
from typing import Any

from .config import HardwareConfig, load_hardware_config
from .gpio import open_pi_header_chip
from .interfaces import HardwareHealth


class UltrasonicArray:
    """HAL-owned sequential HC-SR04 reader using lgpio edge timestamps."""

    def __init__(self, cfg: Any | None = None, driver: Any | None = None,
                 hardware: HardwareConfig | None = None) -> None:
        self.hardware = hardware or load_hardware_config()
        self.sensor = self.hardware.ultrasonic
        self.driver = driver
        self.h: int | None = None
        self.sensors = {
            "front": (self.sensor.front_trigger, self.sensor.front_echo),
            "left": (self.sensor.left_trigger, self.sensor.left_echo),
            "right": (self.sensor.right_trigger, self.sensor.right_echo),
        }
        self.events: dict[str, threading.Event] = {}
        self.callbacks: dict[str, Any] = {}
        self.edge_state: dict[str, dict[str, int | None]] = {}
        self.lock = threading.Lock()
        self.dist = {name: None for name in self.sensors}
        self.ts_mono = {name: 0.0 for name in self.sensors}
        self.ts_wall = {name: 0.0 for name in self.sensors}
        self.running = False
        self.thread: threading.Thread | None = None

    def acquire(self) -> None:
        if self.h is not None:
            return
        if self.driver is None:
            try:
                import lgpio
            except ImportError as exc:
                raise RuntimeError("lgpio is required for ultrasonic hardware") from exc
            self.driver = lgpio
        self.h = open_pi_header_chip(self.driver, self.hardware)
        try:
            for name, (trigger, echo) in self.sensors.items():
                self.driver.gpio_claim_output(self.h, trigger, 0)
                self.driver.gpio_claim_alert(self.h, echo, self.driver.BOTH_EDGES, self.driver.SET_PULL_DOWN)
                self.events[name] = threading.Event()
                self.edge_state[name] = {"rise": None, "fall": None}
                self.callbacks[name] = self.driver.callback(
                    self.h, echo, self.driver.BOTH_EDGES, self._edge_callback
                )
        except Exception:
            self._release_pins()
            raise

    def _edge_callback(self, chip: int, gpio: int, level: int, timestamp_ns: int) -> None:
        name = next((key for key, (_, echo) in self.sensors.items() if echo == gpio), None)
        if name is None:
            return
        with self.lock:
            if level == 1:
                self.edge_state[name]["rise"] = timestamp_ns
            elif level == 0 and self.edge_state[name]["rise"] is not None:
                self.edge_state[name]["fall"] = timestamp_ns
                self.events[name].set()

    def _read_one(self, name: str) -> float | None:
        if self.h is None or self.driver is None:
            raise RuntimeError("ultrasonic capability is not acquired")
        trigger, _ = self.sensors[name]
        event = self.events[name]
        with self.lock:
            self.edge_state[name]["rise"] = None
            self.edge_state[name]["fall"] = None
            event.clear()
        self.driver.gpio_write(self.h, trigger, 0)
        time.sleep(0.000002)
        self.driver.gpio_write(self.h, trigger, 1)
        time.sleep(0.000012)
        self.driver.gpio_write(self.h, trigger, 0)
        if not event.wait(self.sensor.sensor_timeout_ms / 1000.0):
            return None
        with self.lock:
            rise = self.edge_state[name]["rise"]
            fall = self.edge_state[name]["fall"]
        if rise is None or fall is None or fall <= rise:
            return None
        distance_cm = ((fall - rise) / 1e9) * self.sensor.speed_of_sound_cm_s / 2.0
        return distance_cm if 2.0 <= distance_cm <= 500.0 else None

    def measure_once(self) -> None:
        for name in self.sensors:
            distance = self._read_one(name)
            if distance is not None:
                with self.lock:
                    self.dist[name] = distance
                    self.ts_mono[name] = time.monotonic()
                    self.ts_wall[name] = time.time()

    def _run(self) -> None:
        period = self.sensor.trigger_spacing_ms / 1000.0
        next_tick = time.monotonic()
        while self.running:
            self.measure_once()
            next_tick += period
            time.sleep(max(0.0, next_tick - time.monotonic()))

    def start(self) -> None:
        if self.running:
            return
        self.acquire()
        self.running = True
        self.thread = threading.Thread(target=self._run, name="elo-ultrasonic", daemon=True)
        self.thread.start()

    def snapshot(self) -> dict[str, float | None]:
        now = time.monotonic()
        ttl = self.sensor.snapshot_ttl_ms / 1000.0
        with self.lock:
            return {
                name: (value if value is not None and now - self.ts_mono[name] <= ttl else None)
                for name, value in self.dist.items()
            }

    def snapshot_readings(self) -> dict[str, dict[str, float | bool | None]]:
        now = time.monotonic()
        ttl = self.sensor.snapshot_ttl_ms / 1000.0
        with self.lock:
            return {
                name: {
                    "distance_m": (value / 100.0) if value is not None and now - self.ts_mono[name] <= ttl else None,
                    # SensorReading uses the same Unix time basis as MotionRequest.
                    "timestamp": self.ts_wall[name] if value is not None and now - self.ts_mono[name] <= ttl else None,
                    "monotonic_timestamp": self.ts_mono[name] if value is not None and now - self.ts_mono[name] <= ttl else None,
                    "valid": bool(value is not None and now - self.ts_mono[name] <= ttl),
                }
                for name, value in self.dist.items()
            }

    def health(self) -> HardwareHealth:
        return HardwareHealth("ultrasonic", self.h is not None,
                              "callbacks acquired" if self.h is not None else "not acquired")

    def _release_pins(self) -> None:
        if self.driver is None or self.h is None:
            return
        for callback in self.callbacks.values():
            try:
                callback.cancel()
            except Exception:
                pass
        self.callbacks.clear()
        for trigger, echo in self.sensors.values():
            for pin in (echo, trigger):
                try:
                    self.driver.gpio_free(self.h, pin)
                except Exception:
                    pass
        self.events.clear()
        self.edge_state.clear()
        self.driver.gpiochip_close(self.h)
        self.h = None

    def stop(self) -> None:
        self.running = False
        if self.thread is not None and self.thread.is_alive():
            self.thread.join(timeout=1.0)
        self.thread = None
        self._release_pins()

    def release(self) -> None:
        self.stop()

    def close(self) -> None:
        self.stop()
