"""Compatibility import for the V1 ultrasonic API; GPIO access lives in elo_hal."""

from elo_hal.ultrasonic import UltrasonicArray

__all__ = ["UltrasonicArray"]
