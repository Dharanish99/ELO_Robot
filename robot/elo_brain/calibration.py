from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import tomllib

from .drive import DriveCalibration
from .target_model import CameraCalibration, RangeCalibration


@dataclass(frozen=True)
class CalibrationResult:
    value: object | None
    status: str
    detail: str


def _load(path: str | Path) -> dict:
    with Path(path).open("rb") as stream:
        raw = tomllib.load(stream)
    if int(raw.get("schema_version", 0)) != 1:
        raise ValueError("schema_version must be 1")
    if raw.get("evidence") != "measured":
        raise ValueError("evidence must be marked measured")
    for field in ("hardware_identity", "procedure", "operator", "notes", "units"):
        if not str(raw.get(field, "")).strip():
            raise ValueError(f"{field} is required for measured calibration provenance")
    try:
        measured_at = datetime.fromisoformat(str(raw["measured_at"]).replace("Z", "+00:00"))
    except (KeyError, ValueError) as exc:
        raise ValueError("measured_at must be timezone-aware ISO-8601") from exc
    if measured_at.tzinfo is None:
        raise ValueError("measured_at must be timezone-aware ISO-8601")
    return raw


def load_range_calibration(path: str | Path) -> CalibrationResult:
    target = Path(path)
    if not target.is_file():
        return CalibrationResult(RangeCalibration(), "missing", f"not present: {target}")
    try:
        raw = _load(target)
        value = RangeCalibration(
            person_height_m=raw.get("person_height_m"),
            shoulder_width_m=raw.get("shoulder_width_m"),
            confidence=float(raw["confidence"]),
        )
        if value.confidence < 0.5:
            raise ValueError("range confidence must be at least 0.5 for metric output")
        return CalibrationResult(value, "measured", str(target))
    except (OSError, KeyError, TypeError, ValueError, tomllib.TOMLDecodeError) as exc:
        return CalibrationResult(RangeCalibration(), "invalid", f"ignored {target}: {exc}")


def load_drive_calibration(path: str | Path) -> CalibrationResult:
    target = Path(path)
    if not target.is_file():
        return CalibrationResult(None, "missing", f"not present: {target}")
    try:
        raw = _load(target)
        value = DriveCalibration(
            wheel_base_m=float(raw["wheel_base_m"]),
            left_mps_per_pwm_percent=float(raw["left_mps_per_pwm_percent"]),
            right_mps_per_pwm_percent=float(raw["right_mps_per_pwm_percent"]),
            max_pwm_percent=float(raw["max_pwm_percent"]),
            confidence=float(raw["confidence"]),
            left_reverse_mps_per_pwm_percent=raw.get('left_reverse_mps_per_pwm_percent'),
            right_reverse_mps_per_pwm_percent=raw.get('right_reverse_mps_per_pwm_percent'),
            breakaway_pwm_percent=float(raw.get('breakaway_pwm_percent',0)),
        )
        if value.confidence < 0.8:
            raise ValueError("drive calibration confidence must be at least 0.8")
        return CalibrationResult(value, "measured", str(target))
    except (OSError, KeyError, TypeError, ValueError, tomllib.TOMLDecodeError) as exc:
        return CalibrationResult(None, "invalid", f"ignored {target}: {exc}")


def load_camera_calibration(path: str | Path, fallback: CameraCalibration) -> CalibrationResult:
    target = Path(path)
    if not target.is_file():
        return CalibrationResult(fallback, "estimated", f"using hardware.toml geometry: {target} missing")
    try:
        raw = _load(target)
        confidence = float(raw["confidence"])
        if confidence < 0.8 or confidence > 1.0:
            raise ValueError("camera calibration confidence must be in [0.8, 1]")
        value = CameraCalibration(
            focal_x_px=float(raw["focal_x_px"]),
            focal_y_px=float(raw["focal_y_px"]),
            horizontal_fov_deg=float(raw["horizontal_fov_deg"]),
            vertical_fov_deg=float(raw["vertical_fov_deg"]),
            source="measured_calibration",
        )
        return CalibrationResult(value, "measured", str(target))
    except (OSError, KeyError, TypeError, ValueError, tomllib.TOMLDecodeError) as exc:
        return CalibrationResult(fallback, "invalid", f"using estimate; ignored {target}: {exc}")
