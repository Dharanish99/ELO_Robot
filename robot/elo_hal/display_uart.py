from __future__ import annotations

import threading
from typing import Any

from .config import DisplayHardware, HardwareConfig, load_hardware_config
from .interfaces import HardwareHealth


class DisplayTransportError(OSError):
    pass


class DisplayUART:
    """HAL-owned UART connection for the existing ESP32 Face V3 protocol."""

    def __init__(self, port: str | None = None, baudrate: int | None = None,
                 hardware: HardwareConfig | DisplayHardware | None = None) -> None:
        if hardware is None:
            hardware = load_hardware_config()
        self.config = hardware.display if isinstance(hardware, HardwareConfig) else hardware
        self.port = port or self.config.uart_port
        self.baudrate = baudrate or self.config.baudrate
        self.serial: Any | None = None
        self._write_lock = threading.Lock()

    def acquire(self) -> None:
        if self.serial is not None:
            return
        try:
            import serial
        except ImportError as exc:
            raise DisplayTransportError("pyserial is not installed") from exc
        try:
            self.serial = serial.Serial(
                self.port,
                self.baudrate,
                timeout=0.005,
                write_timeout=0.5,
            )
            self.serial.reset_input_buffer()
            self.serial.reset_output_buffer()
        except Exception as exc:
            self.serial = None
            raise DisplayTransportError(str(exc)) from exc

    def write(self, payload: bytes) -> int:
        if self.serial is None:
            raise DisplayTransportError("display UART is not acquired")
        try:
            with self._write_lock:
                count = self.serial.write(payload)
                self.serial.flush()
                return count
        except Exception as exc:
            raise DisplayTransportError(str(exc)) from exc

    def readline(self) -> bytes:
        if self.serial is None:
            raise DisplayTransportError("display UART is not acquired")
        try:
            return self.serial.readline()
        except Exception as exc:
            raise DisplayTransportError(str(exc)) from exc

    def health(self) -> HardwareHealth:
        connected = self.serial is not None and bool(getattr(self.serial, "is_open", True))
        return HardwareHealth("display_uart", connected,
                              f"{self.port} at {self.baudrate}" if connected else "not acquired")

    def release(self) -> None:
        self.close()

    def close(self) -> None:
        current = self.serial
        self.serial = None
        if current is not None:
            try:
                current.close()
            except Exception:
                pass
