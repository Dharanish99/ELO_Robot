from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import tomllib
from typing import Any


class HardwareConfigError(ValueError):
    pass


@dataclass(frozen=True)
class MotorHardware:
    driver: str
    stby_gpio: int
    left_in1: int
    left_in2: int
    left_pwm: int
    right_in1: int
    right_in2: int
    right_pwm: int
    pwm_hz: int
    invert_left: bool
    invert_right: bool
    pwm_scale: float


@dataclass(frozen=True)
class UltrasonicHardware:
    driver: str
    front_trigger: int
    front_echo: int
    left_trigger: int
    left_echo: int
    right_trigger: int
    right_echo: int
    speed_of_sound_cm_s: float
    sensor_timeout_ms: int
    snapshot_ttl_ms: int
    trigger_spacing_ms: int
    echo_level_shifting_required: bool


@dataclass(frozen=True)
class CameraHardware:
    driver: str
    width: int
    height: int
    fps: int
    horizontal_fov_deg: float
    vertical_fov_deg: float
    focal_x_px: float
    focal_y_px: float
    geometry_evidence: str
    detector_model_path: str
    detector_sha256: str = ''


@dataclass(frozen=True)
class DisplayHardware:
    driver: str
    transport: str
    uart_port: str
    uart_tx_gpio: int
    uart_rx_gpio: int
    baudrate: int
    frame_fps: int
    ack_deadline_ms: int
    window_size: int


@dataclass(frozen=True)
class AudioHardware:
    driver: str
    capture_device: str
    capture_format: str
    capture_rate_hz: int
    capture_channels: int
    capture_physical_format: str
    capture_physical_rate_hz: int
    capture_physical_channels: int
    playback_device: str
    playback_format: str
    playback_rate_hz: int
    playback_channels: int
    i2s_gpios: tuple[int, ...]
    microphone_channel_order: str
    microphone_spacing_m: float


@dataclass(frozen=True)
class CalibrationPaths:
    camera_path: str
    range_path: str
    drive_path: str
    microphone_path: str
    range_required_for_translation: bool
    drive_required_for_translation: bool


@dataclass(frozen=True)
class HardwareConfig:
    path: Path
    schema_version: int
    board: str
    gpio_chip_candidates: tuple[int, ...]
    motors: MotorHardware
    ultrasonic: UltrasonicHardware
    camera: CameraHardware
    display: DisplayHardware
    audio: AudioHardware
    calibration: CalibrationPaths
    raw: dict[str, Any]

    def validate(self) -> tuple[str, ...]:
        return tuple(validate_hardware_config(self.raw))


def validate_hardware_config(raw: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    try:
        meta = raw["meta"]
        motors = raw["motors"]
        ultrasonic = raw["ultrasonic"]
        camera = raw["camera"]
        display = raw["display"]
        audio = raw["audio"]
        calibration = raw["calibration"]
    except (KeyError, TypeError):
        errors.append("hardware.toml is missing a required section")
        return errors

    if meta.get("schema_version") != 1:
        errors.append("unsupported hardware schema_version (expected 1)")
    if motors.get("stby_gpio") != 7:
        errors.append("TB6612 STBY must remain on documented GPIO7")
    if display.get("uart_port") != "/dev/ttyAMA0":
        errors.append("display UART must remain on documented /dev/ttyAMA0")
    if tuple(audio.get("i2s_gpios", ())) != (18, 19, 20, 21):
        errors.append("I2S GPIO map must remain [18, 19, 20, 21]")

    def pin(section: dict[str, Any], name: str, label: str) -> int | None:
        try:
            value = int(section[name])
        except (KeyError, TypeError, ValueError):
            errors.append(f"{label} is missing or not an integer GPIO")
            return None
        if not 0 <= value <= 27:
            errors.append(f"{label} GPIO {value} is outside BCM 0..27")
            return None
        return value

    reserved = set()
    for name in ("uart_tx_gpio", "uart_rx_gpio"):
        value = pin(display, name, f"display.{name}")
        if value is not None:
            reserved.add(value)
    i2s = audio.get("i2s_gpios", ())
    if not isinstance(i2s, (list, tuple)):
        errors.append("audio.i2s_gpios must be an array")
        i2s = ()
    for index, value in enumerate(i2s):
        try:
            value = int(value)
        except (TypeError, ValueError):
            errors.append(f"audio.i2s_gpios[{index}] is not an integer")
            continue
        if not 0 <= value <= 27:
            errors.append(f"audio.i2s_gpios[{index}] is outside BCM 0..27")
        reserved.add(value)

    motor_names = ("stby_gpio", "left_in1", "left_in2", "left_pwm", "right_in1", "right_in2", "right_pwm")
    motor_pins = [value for name in motor_names if (value := pin(motors, name, f"motors.{name}")) is not None]
    if len(set(motor_pins)) != len(motor_pins):
        errors.append("motor GPIO assignments must be unique")
    if reserved.intersection(motor_pins):
        errors.append(f"motor GPIOs collide with reserved display/I2S pins: {sorted(reserved.intersection(motor_pins))}")

    sensor_names = ("front_trigger", "front_echo", "left_trigger", "left_echo", "right_trigger", "right_echo")
    sensor_pins = [value for name in sensor_names if (value := pin(ultrasonic, name, f"ultrasonic.{name}")) is not None]
    if len(set(sensor_pins)) != len(sensor_pins):
        errors.append("ultrasonic GPIO assignments must be unique")
    if set(sensor_pins).intersection(reserved | set(motor_pins)):
        errors.append("ultrasonic GPIOs collide with motor, display or I2S GPIOs")
    if display.get("uart_tx_gpio") == display.get("uart_rx_gpio"):
        errors.append("display UART TX and RX GPIOs must differ")

    for section, fields in ((camera, ("width", "height", "fps")),
                            (display, ("baudrate", "frame_fps", "window_size")),
                            (audio, ("capture_rate_hz", "capture_channels", "playback_rate_hz", "playback_channels"))):
        for field in fields:
            try:
                if int(section[field]) <= 0:
                    errors.append(f"{field} must be positive")
            except (KeyError, TypeError, ValueError):
                errors.append(f"{field} is missing or invalid")
    if int(audio.get("capture_channels", 0) or 0) not in (1, 2):
        errors.append("audio capture_channels must be 1 or 2")
    if int(audio.get("playback_channels", 0) or 0) not in (1, 2):
        errors.append("audio playback_channels must be 1 or 2")
    if not audio.get("capture_device") or not audio.get("playback_device"):
        errors.append("audio capture/playback devices must be named")
    for name in ("horizontal_fov_deg", "vertical_fov_deg", "focal_x_px", "focal_y_px"):
        try:
            value = float(camera[name])
            if value <= 0.0:
                errors.append(f"camera.{name} must be positive")
        except (KeyError, TypeError, ValueError):
            errors.append(f"camera.{name} is missing or invalid")
    for name in ("camera_path", "range_path", "drive_path", "microphone_path"):
        if not calibration.get(name):
            errors.append(f"calibration.{name} must be configured")
    return errors


def load_hardware_config(path: str | Path | None = None) -> HardwareConfig:
    config_path = Path(path) if path is not None else Path(__file__).resolve().parents[1] / "hardware.toml"
    try:
        raw = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise HardwareConfigError(f"cannot load {config_path}: {exc}") from exc
    errors = validate_hardware_config(raw)
    if errors:
        raise HardwareConfigError("; ".join(errors))
    try:
        return HardwareConfig(
            path=config_path.resolve(),
            schema_version=int(raw["meta"]["schema_version"]),
            board=str(raw["meta"]["board"]),
            gpio_chip_candidates=tuple(int(value) for value in raw["meta"]["gpio_chip_candidates"]),
            motors=MotorHardware(**raw["motors"]),
            ultrasonic=UltrasonicHardware(**raw["ultrasonic"]),
            camera=CameraHardware(**raw["camera"]),
            display=DisplayHardware(**raw["display"]),
            audio=AudioHardware(
                **{key: tuple(value) if key == "i2s_gpios" else value
                   for key, value in raw["audio"].items()}
            ),
            calibration=CalibrationPaths(**raw["calibration"]),
            raw=raw,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise HardwareConfigError(f"invalid hardware configuration schema: {exc}") from exc
