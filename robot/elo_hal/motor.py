from __future__ import annotations

import threading
from typing import Any

from .config import HardwareConfig, load_hardware_config
from .gpio import open_pi_header_chip
from .interfaces import HardwareHealth


class MotorController:
    """HAL-owned TB6612FNG driver preserving the V1 pins and output semantics."""

    def __init__(self, cfg: Any | None = None, driver: Any | None = None,
                 hardware: HardwareConfig | None = None) -> None:
        self.cfg = cfg
        self.hardware = hardware or load_hardware_config()
        self.motor = self.hardware.motors
        self.driver = driver
        self.h: int | None = None
        self._lock = threading.RLock()
        self._last = (0.0, 0.0)

    def acquire(self) -> None:
        with self._lock:
            if self.h is not None:
                return
            if self.driver is None:
                try:
                    import lgpio
                except ImportError as exc:
                    raise RuntimeError("lgpio is required for motor hardware") from exc
                self.driver = lgpio
            self.h = open_pi_header_chip(self.driver, self.hardware)
            pins = [self.motor.stby_gpio, self.motor.left_in1, self.motor.left_in2,
                    self.motor.left_pwm, self.motor.right_in1, self.motor.right_in2,
                    self.motor.right_pwm]
            try:
                for pin in pins:
                    self.driver.gpio_claim_output(self.h, pin, 0)
                self.stop()
            except Exception:
                self.driver.gpiochip_close(self.h)
                self.h = None
                raise

    def release(self) -> None:
        self.close()

    def health(self) -> HardwareHealth:
        return HardwareHealth("motors", self.h is not None,
                              "TB6612 acquired" if self.h is not None else "not acquired")

    def _require_handle(self) -> int:
        if self.h is None or self.driver is None:
            raise RuntimeError("motor capability is not acquired")
        return self.h

    def _dir(self, in1: int, in2: int, value: float, invert: bool = False) -> None:
        handle = self._require_handle()
        value = -value if invert else value
        if value > 0.0:
            self.driver.gpio_write(handle, in1, 1)
            self.driver.gpio_write(handle, in2, 0)
        elif value < 0.0:
            self.driver.gpio_write(handle, in1, 0)
            self.driver.gpio_write(handle, in2, 1)
        else:
            self.driver.gpio_write(handle, in1, 0)
            self.driver.gpio_write(handle, in2, 0)

    def _pwm(self, pin: int, percent: float) -> None:
        handle = self._require_handle()
        scaled = max(0.0, min(100.0, abs(float(percent)) * self.motor.pwm_scale))
        self.driver.tx_pwm(handle, pin, self.motor.pwm_hz, scaled)
        if scaled <= 0.0:
            self.driver.gpio_write(handle, pin, 0)

    def set(self, left: float, right: float) -> None:
        with self._lock:
            handle = self._require_handle()
            left = max(-100.0, min(100.0, float(left)))
            right = max(-100.0, min(100.0, float(right)))
            if left == 0.0 and right == 0.0:
                self.stop()
                return
            self.driver.gpio_write(handle, self.motor.stby_gpio, 1)
            if left*self._last[0]<0 or right*self._last[1]<0:
                self._pwm(self.motor.left_pwm,0)
                self._pwm(self.motor.right_pwm,0)
            self._dir(self.motor.left_in1, self.motor.left_in2, left, self.motor.invert_left)
            self._dir(self.motor.right_in1, self.motor.right_in2, right, self.motor.invert_right)
            self._pwm(self.motor.left_pwm, left)
            self._pwm(self.motor.right_pwm, right)
            self._last = (left, right)

    def set_calibrated(self, left: float, right: float) -> None:
        # V2 calibration is in actual PWM duty; don't apply the legacy 1.25 gain twice.
        self.set(left/self.motor.pwm_scale,right/self.motor.pwm_scale)

    def stop(self) -> None:
        with self._lock:
            if self.h is None or self.driver is None:
                self._last = (0.0, 0.0)
                return
            handle = self.h
            self.driver.tx_pwm(handle, self.motor.left_pwm, self.motor.pwm_hz, 0)
            self.driver.tx_pwm(handle, self.motor.right_pwm, self.motor.pwm_hz, 0)
            for pin in (self.motor.left_in1, self.motor.left_in2,
                        self.motor.right_in1, self.motor.right_in2):
                self.driver.gpio_write(handle, pin, 0)
            self.driver.gpio_write(handle, self.motor.stby_gpio, 0)
            self._last = (0.0, 0.0)

    @property
    def last(self) -> tuple[float, float]:
        with self._lock:
            return self._last

    def close(self) -> None:
        with self._lock:
            if self.h is None or self.driver is None:
                return
            self.stop()
            self.driver.gpiochip_close(self.h)
            self.h = None
