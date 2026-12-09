from __future__ import annotations

import threading
import time
from typing import Any

import numpy as np

from .config import HardwareConfig, load_hardware_config
from .interfaces import HardwareHealth


class CameraSource:
    """Picamera2 adapter with explicit acquire/release and preserved V1 controls."""

    def __init__(self, cfg: Any | None = None, hardware: HardwareConfig | None = None) -> None:
        self.cfg = cfg
        self.hardware = hardware or load_hardware_config()
        self.camera: Any | None = None
        self.lock = threading.Lock()
        self.latest: np.ndarray | None = None

    def acquire(self) -> None:
        if self.camera is not None:
            return
        try:
            from picamera2 import Picamera2
            from libcamera import controls
        except ImportError as exc:
            raise RuntimeError("Picamera2/libcamera is required for camera access") from exc
        camera_hw = self.hardware.camera
        camera = Picamera2()
        try:
            config = camera.create_video_configuration(
                # libcamera BGR888 is RGB byte order in a NumPy array.
                main={"size": (camera_hw.width, camera_hw.height), "format": "BGR888"},
                buffer_count=4,
                queue=False,
                controls={"FrameRate": camera_hw.fps},
            )
            camera.configure(config)
            camera.start()
            self.camera = camera
            self._focus_lock(controls)
        except Exception:
            try:
                camera.close()
            except Exception:
                pass
            self.camera = None
            raise

    def _focus_lock(self, controls: Any) -> None:
        if self.camera is None or getattr(self.cfg, "focus_mode", "single_then_lock") != "single_then_lock":
            return
        try:
            self.camera.set_controls({"AfMode": controls.AfModeEnum.Auto})
            job = self.camera.autofocus_cycle(wait=False)
            try:
                self.camera.wait(job)
            except Exception:
                time.sleep(float(getattr(self.cfg, "focus_wait_s", 1.5)))
            metadata = self.camera.capture_metadata()
            lens = metadata.get("LensPosition")
            if lens is not None:
                self.camera.set_controls({"AfMode": controls.AfModeEnum.Manual, "LensPosition": float(lens)})
                return
        except Exception:
            try:
                self.camera.set_controls({"AfMode": controls.AfModeEnum.Auto})
            except Exception:
                pass

    def capture(self) -> np.ndarray:
        if self.camera is None:
            self.acquire()
        frame = self.camera.capture_array("main")
        if frame is None:
            raise RuntimeError("Camera returned no frame")
        with self.lock:
            self.latest = frame
        return frame

    def health(self) -> HardwareHealth:
        return HardwareHealth("camera", self.camera is not None,
                              "camera started" if self.camera is not None else "not acquired")

    def release(self) -> None:
        self.close()

    def close(self) -> None:
        camera = self.camera
        self.camera = None
        with self.lock:
            self.latest = None
        if camera is not None:
            try:
                camera.stop()
            finally:
                camera.close()
