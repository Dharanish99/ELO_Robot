from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class FlowDisplacement:
    dx_px: float
    dy_px: float
    confidence: float
    timestamp: float


@runtime_checkable
class OpticalFlowProvider(Protocol):
    """Contract for a replaceable optical-flow backend; no implementation is active."""

    def estimate(self, previous_frame, current_frame, roi=None) -> FlowDisplacement | None: ...


class SparseOpticalFlow:
    """Forward/backward checked Lucas-Kanade displacement inside a person's ROI."""
    def estimate(self, previous_frame, current_frame, roi=None):
        import cv2
        import numpy as np
        import time
        previous = cv2.cvtColor(previous_frame, cv2.COLOR_RGB2GRAY)
        current = cv2.cvtColor(current_frame, cv2.COLOR_RGB2GRAY)
        mask = np.zeros(previous.shape, dtype=np.uint8)
        h, w = previous.shape
        x1, y1, x2, y2 = (0, 0, w, h) if roi is None else roi
        mask[max(0,int(y1)):min(h,int(y2)), max(0,int(x1)):min(w,int(x2))] = 255
        points = cv2.goodFeaturesToTrack(previous, 48, 0.02, 5, mask=mask)
        if points is None or len(points) < 5:
            return None
        forward, valid, _ = cv2.calcOpticalFlowPyrLK(previous, current, points, None)
        if forward is None:
            return None
        backward, back_valid, _ = cv2.calcOpticalFlowPyrLK(current, previous, forward, None)
        if backward is None:
            return None
        error = np.linalg.norm((backward-points).reshape(-1,2), axis=1)
        good = (valid.ravel()>0) & (back_valid.ravel()>0) & (error<1.5)
        if int(good.sum()) < 5:
            return None
        shifts = (forward-points).reshape(-1,2)[good]
        dx,dy = np.median(shifts,axis=0)
        if abs(dx)>w*0.15 or abs(dy)>h*0.15:
            return None
        return FlowDisplacement(float(dx),float(dy),float(good.mean()),time.time())
