"""Compatibility import for the V1 camera API; Picamera2 access lives in elo_hal."""

from elo_hal.camera import CameraSource

__all__ = ["CameraSource"]
