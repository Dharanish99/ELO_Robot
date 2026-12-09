from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
import hashlib
import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys
import tomllib
import math
from typing import Any

from .config import HardwareConfig, HardwareConfigError, load_hardware_config


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    detail: str


@dataclass(frozen=True)
class VerificationReport:
    hardware_config: str
    probe_requested: bool
    checks: tuple[Check, ...]

    @property
    def errors(self) -> tuple[Check, ...]:
        return tuple(check for check in self.checks if check.status == "error")

    def to_dict(self) -> dict[str, Any]:
        return {
            "hardware_config": self.hardware_config,
            "probe_requested": self.probe_requested,
            "ok": not self.errors,
            "checks": [asdict(check) for check in self.checks],
        }


def _model_check(hardware: HardwareConfig) -> Check:
    project_root = hardware.path.parent
    model = project_root / hardware.camera.detector_model_path
    if not model.is_file():
        return Check("detector_model", "warning", f"model not present: {model}")
    expected = str(hardware.raw.get("camera", {}).get("detector_sha256", "")).strip().lower()
    if not expected:
        return Check("detector_model_checksum", "warning", "no trusted detector_sha256 is configured")
    digest = hashlib.sha256(model.read_bytes()).hexdigest()
    if digest != expected:
        return Check("detector_model_checksum", "error", f"SHA-256 mismatch for {model}")
    return Check("detector_model_checksum", "ok", "SHA-256 matches hardware.toml")


def _calibration_check(name: str, path: Path, required_fields: tuple[str, ...],
                       min_confidence: float = 0.0,
                       require_one_of: tuple[str, ...] = ()) -> Check:
    if not path.is_file():
        return Check(name, "warning", f"not calibrated: {path}")
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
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
        confidence = float(raw["confidence"])
        if not math.isfinite(confidence) or confidence < min_confidence or confidence > 1.0:
            raise ValueError(f"confidence must be in [{min_confidence}, 1]")
        missing = [field for field in required_fields if field not in raw]
        if missing:
            raise ValueError(f"missing fields: {', '.join(missing)}")
        if require_one_of and not any(field in raw for field in require_one_of):
            raise ValueError(f"one of these fields is required: {', '.join(require_one_of)}")
        for field in set(required_fields) | {field for field in require_one_of if field in raw}:
            value = float(raw[field])
            if not math.isfinite(value) or value <= 0.0:
                raise ValueError(f"{field} must be positive and finite")
        if "max_pwm_percent" in raw and float(raw["max_pwm_percent"]) > 100.0:
            raise ValueError("max_pwm_percent must not exceed 100")
        return Check(name, "ok", f"schema and measured evidence valid: {path}; Pi validation still required")
    except (OSError, KeyError, TypeError, ValueError, tomllib.TOMLDecodeError) as exc:
        return Check(name, "error", f"invalid calibration {path}: {exc}")


def _run_probe(name: str, command: list[str], timeout_s: float = 3.0) -> Check:
    executable = shutil.which(command[0])
    if not executable:
        return Check(name, "error", f"required command not found: {command[0]}")
    try:
        result = subprocess.run([executable, *command[1:]], capture_output=True, text=True,
                                timeout=timeout_s, check=False)
    except subprocess.TimeoutExpired:
        return Check(name, "error", f"probe timed out: {' '.join(command)}")
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or f"exit {result.returncode}").strip()
        return Check(name, "error", detail[:500])
    return Check(name, "ok", (result.stdout or "available").strip()[:500])


def verify_hardware(hardware: HardwareConfig | None = None, probe: bool = False) -> VerificationReport:
    checks: list[Check] = []
    try:
        hardware = hardware or load_hardware_config()
    except HardwareConfigError as exc:
        return VerificationReport("hardware.toml", probe, (Check("configuration", "error", str(exc)),))

    validation_errors = hardware.validate()
    checks.append(Check("configuration", "error" if validation_errors else "ok",
                        "; ".join(validation_errors) if validation_errors else "schema and GPIO reservations valid"))
    checks.append(Check("configured_hardware_profile", "ok",
                        f"configured values only; board={hardware.board}; STBY GPIO {hardware.motors.stby_gpio}; UART {hardware.display.uart_port}; I2S {list(hardware.audio.i2s_gpios)}"))
    checks.append(_model_check(hardware))
    range_path = hardware.path.parent / hardware.calibration.range_path
    drive_path = hardware.path.parent / hardware.calibration.drive_path
    camera_path = hardware.path.parent / hardware.calibration.camera_path
    checks.append(_calibration_check("camera_calibration", camera_path,
                                     ("focal_x_px", "focal_y_px", "horizontal_fov_deg", "vertical_fov_deg"),
                                     0.8))
    checks.append(_calibration_check("range_calibration", range_path, (), 0.5,
                                     require_one_of=("person_height_m", "shoulder_width_m")))
    checks.append(_calibration_check("drive_calibration", drive_path,
                                     ("wheel_base_m", "left_mps_per_pwm_percent", "right_mps_per_pwm_percent", "max_pwm_percent"),
                                     0.8))

    if probe:
        if not sys.platform.startswith("linux"):
            checks.append(Check("platform", "error", "device probes require Linux on the Raspberry Pi"))
        else:
            gpio_paths = [Path(f"/dev/gpiochip{number}") for number in hardware.gpio_chip_candidates]
            gpio_device = next((path for path in gpio_paths if path.exists()), None)
            checks.append(Check("gpio_device", "ok" if gpio_device else "error",
                                str(gpio_device) if gpio_device else f"none of {gpio_paths} exists"))
            checks.append(Check("display_uart", "ok" if Path(hardware.display.uart_port).exists() else "error",
                                hardware.display.uart_port if Path(hardware.display.uart_port).exists() else "configured UART device is absent"))
            for module in ("lgpio", "picamera2", "serial"):
                present = importlib.util.find_spec(module) is not None
                checks.append(Check(f"python_{module}", "ok" if present else "error",
                                    "installed" if present else "module is missing"))
            checks.append(_run_probe("alsa_capture_devices", ["arecord", "-l"]))
            checks.append(_run_probe("alsa_playback_devices", ["aplay", "-l"]))
            if shutil.which("pinctrl"):
                checks.append(_run_probe("i2s_pinmux", ["pinctrl", "get", "18-21"]))
            else:
                checks.append(Check("i2s_pinmux", "warning", "pinctrl utility not installed; I2S mux was not queried"))
    else:
        checks.append(Check("device_probe", "skipped", "pass --probe on the Pi to inspect GPIO, UART, ALSA and I2S"))
    return VerificationReport(str(hardware.path), probe, tuple(checks))
