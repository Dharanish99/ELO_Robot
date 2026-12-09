from __future__ import annotations

from pathlib import Path
from typing import Any

from .config import HardwareConfig, load_hardware_config


def open_pi_header_chip(driver: Any | None = None, hardware: HardwareConfig | None = None) -> int:
    """Open the documented Pi 5 header GPIO chip through the HAL boundary."""
    if driver is None:
        try:
            import lgpio as driver
        except ImportError as exc:
            raise RuntimeError("lgpio is required for Raspberry Pi GPIO access") from exc
    hardware = hardware or load_hardware_config()
    candidates = list(hardware.gpio_chip_candidates)
    existing = [number for number in candidates if Path(f"/dev/gpiochip{number}").exists()]
    order = existing + [number for number in candidates if number not in existing]
    last_error: Exception | None = None
    for number in order:
        try:
            handle = driver.gpiochip_open(number)
            if handle >= 0:
                return handle
        except Exception as exc:
            last_error = exc
    raise RuntimeError(f"Unable to open Pi header GPIO chip (tried {order}): {last_error}")
