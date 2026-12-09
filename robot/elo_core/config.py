from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path

from elo_hal.config import HardwareConfig, load_hardware_config


def _env(name: str, default: str) -> str:
    return os.getenv(name, default)


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class CoreConfig:
    hardware: HardwareConfig
    api_host: str
    api_port: int
    cors_origin: str
    backend_ws_url: str
    backend_v1_ws_url: str
    backend_http_url: str
    robot_device_token: str
    backend_timeout_s: float
    backend_health_interval_s: float
    camera_stream_fps: float
    audio_capture_device: str
    audio_playback_device: str
    audio_sample_rate: int
    audio_channels: int
    max_record_seconds: int
    esp32_serial_port: str
    esp32_baudrate: int
    display_fps: float
    storage_dir: str
    default_daily_limit_minutes: int
    default_visibility_enabled: bool
    default_microphone_muted: bool
    target_distance_constant: float
    dashboard_host: str
    dashboard_port: int


def load_core_config(hardware_path: str | Path | None = None) -> CoreConfig:
    hardware = load_hardware_config(hardware_path)
    return CoreConfig(
        hardware=hardware,
        api_host=_env("ELO_CORE_HOST", "0.0.0.0"),
        api_port=int(_env("ELO_CORE_PORT", "8090")),
        cors_origin=_env("ELO_CORE_CORS_ORIGIN", "*"),
        backend_ws_url=_env("BACKEND_WS_URL", "ws://127.0.0.1:8000/ws/robot/v2"),
        backend_v1_ws_url=_env("BACKEND_V1_WS_URL", "ws://127.0.0.1:8000/ws/robot"),
        backend_http_url=_env("BACKEND_HTTP_URL", "http://127.0.0.1:8000"),
        robot_device_token=_env("ROBOT_DEVICE_TOKEN", ""),
        backend_timeout_s=float(_env("BACKEND_TIMEOUT_S", "30")),
        backend_health_interval_s=float(_env("BACKEND_HEALTH_INTERVAL_S", "3")),
        camera_stream_fps=float(_env("ELO_CAMERA_STREAM_FPS", "10")),
        audio_capture_device=hardware.audio.capture_device,
        audio_playback_device=hardware.audio.playback_device,
        audio_sample_rate=hardware.audio.capture_rate_hz,
        audio_channels=hardware.audio.capture_channels,
        max_record_seconds=int(_env("AUDIO_MAX_SECONDS", "20")),
        esp32_serial_port=hardware.display.uart_port,
        esp32_baudrate=hardware.display.baudrate,
        display_fps=float(hardware.display.frame_fps),
        storage_dir=_env("ELO_STORAGE_DIR", "data"),
        default_daily_limit_minutes=int(_env("ELO_DEFAULT_DAILY_LIMIT_MINUTES", "60")),
        default_visibility_enabled=_env_bool("ELO_DEFAULT_VISIBILITY", True),
        default_microphone_muted=_env_bool("ELO_DEFAULT_MIC_MUTED", False),
        # Deprecated compatibility value. Metric following never reads this area-based estimate.
        target_distance_constant=0.0,
        dashboard_host=_env("DASHBOARD_HOST", "0.0.0.0"),
        dashboard_port=int(_env("DASHBOARD_PORT", "8090")),
    )


CORE_CONFIG = load_core_config()
