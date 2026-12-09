from __future__ import annotations

import time
from typing import Callable

from elo_brain.capabilities import CapabilityRegistry


class VisionLifecycleService:
    """Injectable lifecycle model shared by offline tests.

    The active runtime uses :class:`elo_vision.worker.VisionProcess`; this small
    hardware-agnostic adapter verifies the same lease and preview semantics
    without opening a camera or loading a model.
    """

    def __init__(self, camera, detector=None, preview_encoder: Callable | None = None,
                 shutdown_grace_s: float = 20.0) -> None:
        self.camera = camera
        self.detector = detector
        self.preview_encoder = preview_encoder
        self.capabilities = CapabilityRegistry(
            dependencies={"vision": ("camera", "detector"), "camera_preview": ("camera",)},
            grace_s=shutdown_grace_s,
        )
        self.running = False
        self.detector_running = False
        self.follow_owner = "follow-controller"
        self.preview = None
        self.last_observations: tuple[dict, ...] = ()
        self.last_error = ""

    def acquire(self, capability: str, owner: str, now: float | None = None) -> None:
        timestamp = time.monotonic() if now is None else float(now)
        self.capabilities.acquire(capability, owner, now=timestamp)

    def release(self, capability: str, owner: str, now: float | None = None) -> None:
        timestamp = time.monotonic() if now is None else float(now)
        self.capabilities.release(capability, owner, now=timestamp)

    def set_follow_requested(self, active: bool, now: float | None = None) -> None:
        if active:
            self.acquire("vision", self.follow_owner, now=now)
        else:
            self.release("vision", self.follow_owner, now=now)

    def set_preview_requested(self, active: bool, owner: str = "preview-client",
                              now: float | None = None) -> None:
        if active:
            self.acquire("camera_preview", owner, now=now)
        else:
            self.release("camera_preview", owner, now=now)

    def tick(self, detections=None, now: float | None = None) -> dict:
        timestamp = time.monotonic() if now is None else float(now)
        self.capabilities.expire(timestamp)
        camera_retained = self.capabilities.is_active("camera")
        camera_active = self.capabilities.is_requested("camera")
        detector_retained = self.capabilities.is_active("detector")
        detector_active = self.capabilities.is_requested("detector")
        preview_active = self.capabilities.is_requested("camera_preview")
        if camera_retained and not self.running:
            self.camera.acquire()
            self.running = True
        if not camera_retained and self.running:
            self.camera.close()
            self.running = False
            self.last_observations = ()
            self.preview = None
        frame = None
        if camera_active and (detector_active or preview_active):
            frame = self.camera.capture()
        if detector_retained and detector_active and self.detector is not None:
            if not self.detector_running and hasattr(self.detector, "acquire"):
                self.detector.acquire()
                self.detector_running = True
            if hasattr(self.detector, "acquire"):
                self.detector_running = True
            if detections is None and hasattr(self.detector, "infer"):
                detections = self.detector.infer(frame)
            self.last_observations = tuple(detections or ())
        else:
            self.last_observations = ()
            if not detector_retained and self.detector_running:
                release = getattr(self.detector, "release", None) or getattr(self.detector, "close", None)
                if release is not None:
                    release()
                self.detector_running = False
        # Preview encoding has no side effects and is skipped unless a consumer owns a lease.
        if preview_active and camera_active and self.running and self.preview_encoder is not None:
            self.preview = self.preview_encoder(frame)
        else:
            self.preview = None
        return {"camera_active": camera_active, "detector_active": detector_active,
                "preview_active": preview_active, "observations": self.last_observations,
                "preview": self.preview, "running": self.running}

    def shutdown(self) -> None:
        if self.detector_running:
            release = getattr(self.detector, "release", None) or getattr(self.detector, "close", None)
            if release is not None:
                release()
        self.detector_running = False
        if self.running:
            self.camera.close()
        self.running = False
        self.preview = None
