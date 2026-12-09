from __future__ import annotations

from dataclasses import dataclass
import math

import cv2
import numpy as np


@dataclass(frozen=True)
class LetterboxTransform:
    original_width: int
    original_height: int
    target_width: int
    target_height: int
    scale: float
    pad_x: int
    pad_y: int
    resized_width: int
    resized_height: int

    def box_to_original(self, box_xywh: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
        x, y, width, height = (float(v) for v in box_xywh)
        if self.scale <= 0:
            raise ValueError("letterbox scale must be positive")
        x2 = min(max(0.0, (x + width - self.pad_x) / self.scale), float(self.original_width))
        y2 = min(max(0.0, (y + height - self.pad_y) / self.scale), float(self.original_height))
        x = min(max(0.0, (x - self.pad_x) / self.scale), float(self.original_width))
        y = min(max(0.0, (y - self.pad_y) / self.scale), float(self.original_height))
        width, height = max(0.0, x2 - x), max(0.0, y2 - y)
        return x, y, width, height


def letterbox(image: np.ndarray, target_size: tuple[int, int], fill: int = 114):
    """Resize an image without changing aspect ratio; returns image and inverse geometry."""
    frame = np.asarray(image)
    if frame.ndim not in (2, 3) or frame.shape[0] <= 0 or frame.shape[1] <= 0:
        raise ValueError("image must have positive height and width")
    target_width, target_height = (int(v) for v in target_size)
    if target_width <= 0 or target_height <= 0:
        raise ValueError("target size must be positive")
    original_height, original_width = frame.shape[:2]
    scale = min(target_width / original_width, target_height / original_height)
    resized_width = max(1, min(target_width, int(round(original_width * scale))))
    resized_height = max(1, min(target_height, int(round(original_height * scale))))
    resized = cv2.resize(frame, (resized_width, resized_height), interpolation=cv2.INTER_LINEAR)
    if frame.ndim == 2:
        canvas = np.full((target_height, target_width), int(fill), dtype=frame.dtype)
    else:
        canvas = np.full((target_height, target_width, frame.shape[2]), int(fill), dtype=frame.dtype)
    pad_x = (target_width - resized_width) // 2
    pad_y = (target_height - resized_height) // 2
    canvas[pad_y:pad_y + resized_height, pad_x:pad_x + resized_width] = resized
    transform = LetterboxTransform(original_width, original_height, target_width, target_height,
                                   scale, pad_x, pad_y, resized_width, resized_height)
    return canvas, transform


def normalized_fovea(image: np.ndarray, center_x: float, center_y: float,
                     scale: float) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    """Return a clamped crop around a normalized point; scale 1 is the full frame."""
    frame = np.asarray(image)
    if frame.ndim not in (2, 3) or frame.shape[0] <= 0 or frame.shape[1] <= 0:
        raise ValueError("image must have positive height and width")
    cx, cy, zoom = float(center_x), float(center_y), float(scale)
    if not all(math.isfinite(v) for v in (cx, cy, zoom)) or not 0.0 <= cx <= 1.0 or not 0.0 <= cy <= 1.0:
        raise ValueError("fovea center must be finite and normalized")
    if not 1.0 <= zoom <= 8.0:
        raise ValueError("fovea scale must be in [1, 8]")
    height, width = frame.shape[:2]
    crop_width = max(1, int(round(width / zoom)))
    crop_height = max(1, int(round(height / zoom)))
    left = int(round(cx * width - crop_width / 2.0))
    top = int(round(cy * height - crop_height / 2.0))
    left = min(max(0, left), width - crop_width)
    top = min(max(0, top), height - crop_height)
    right, bottom = left + crop_width, top + crop_height
    return frame[top:bottom, left:right].copy(), (left, top, right, bottom)


def fovea_box_to_frame(box_xyxy: tuple[float, float, float, float],
                       roi: tuple[int, int, int, int],
                       frame_size: tuple[int, int]) -> tuple[float, float, float, float]:
    """Map a normalized crop-relative xyxy detector box into normalized full-frame xyxy."""
    x1, y1, x2, y2 = (float(v) for v in box_xyxy)
    left, top, right, bottom = (int(v) for v in roi)
    frame_width, frame_height = (int(v) for v in frame_size)
    if frame_width <= 0 or frame_height <= 0 or right <= left or bottom <= top:
        raise ValueError("ROI and frame dimensions must be positive")
    values = (x1, y1, x2, y2)
    if not all(math.isfinite(v) and 0.0 <= v <= 1.0 for v in values) or x2 < x1 or y2 < y1:
        raise ValueError("crop box must be normalized xyxy")
    roi_width, roi_height = right - left, bottom - top
    return ((left + x1 * roi_width) / frame_width,
            (top + y1 * roi_height) / frame_height,
            (left + x2 * roi_width) / frame_width,
            (top + y2 * roi_height) / frame_height)
