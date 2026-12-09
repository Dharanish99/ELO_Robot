"""Compatibility import for the V1 motor API; hardware access lives in elo_hal."""

from elo_hal.motor import MotorController

__all__ = ["MotorController"]
