from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import tomllib

from elo_hal.config import HardwareConfig, load_hardware_config

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config" / "config.toml"


@dataclass(frozen=True)
class Config:
    root: Path
    hardware: HardwareConfig
    model_path: Path
    input_width: int
    input_height: int
    confidence_high: float
    confidence_low: float
    person_class_id: int
    inference_hz: float
    camera_width: int
    camera_height: int
    camera_fps: int
    jpeg_preview_hz: float
    focus_mode: str
    focus_wait_s: float
    max_tracks: int
    track_buffer_frames: int
    min_hits: int
    iou_gate: float
    center_gate_px: float
    size_ratio_gate: float
    appearance_gate: float
    appearance_weight: float
    motion_weight: float
    iou_weight: float
    hist_h_bins: int
    hist_s_bins: int
    hist_update_alpha: float
    selected_target_timeout_s: float
    reacquire_max_age_s: float
    search_speed_percent: float
    search_max_turns: int
    search_direction_hold_s: float
    search_full_turn_s: float
    base_speed_percent: float
    max_forward_percent: float
    turn_speed_percent: float
    stop_area_fraction: float
    hold_area_fraction: float
    steering_deadband: float
    steering_gain: float
    max_steering: float
    center_hold_timeout_s: float
    front_stop_cm: float
    front_caution_cm: float
    side_stop_cm: float
    side_caution_cm: float
    ultrasonic_cycle_ms: int
    sensor_timeout_ms: int
    avoid_turn_speed_percent: float
    avoid_min_turn_s: float
    avoid_max_turn_s: float
    avoid_recheck_s: float
    max_consecutive_avoid_steps: int
    prefer_target_direction_weight: float
    prefer_clearance_weight: float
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
    front_trigger: int
    front_echo: int
    left_trigger: int
    left_echo: int
    right_trigger: int
    right_echo: int
    speed_of_sound_cm_s: float
    dashboard_host: str
    dashboard_port: int
    follow_default_on: bool


def load_config(path: Path | None = None, hardware_path: Path | None = None) -> Config:
    path = Path(path) if path is not None else DEFAULT_CONFIG
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    hardware_path = Path(hardware_path) if hardware_path is not None else path.parent.parent / "hardware.toml"
    hardware = load_hardware_config(hardware_path)
    vision = data["vision"]
    focus = data["focus"]
    tracking = data["tracking"]
    target = data["target"]
    following = data["following"]
    obstacle = data["obstacle"]
    dashboard = data["dashboard"]
    motor_hw = hardware.motors
    sensor_hw = hardware.ultrasonic
    camera_hw = hardware.camera
    model_path = path.parent.parent / camera_hw.detector_model_path
    return Config(
        root=path.parent.parent,
        hardware=hardware,
        model_path=model_path,
        input_width=int(vision["input_width"]), input_height=int(vision["input_height"]),
        confidence_high=float(vision["confidence_high"]), confidence_low=float(vision["confidence_low"]),
        person_class_id=int(vision["person_class_id"]), inference_hz=float(vision["inference_hz"]),
        camera_width=camera_hw.width, camera_height=camera_hw.height, camera_fps=camera_hw.fps,
        jpeg_preview_hz=float(vision["jpeg_preview_hz"]),
        focus_mode=str(focus["mode"]), focus_wait_s=float(focus["initial_wait_s"]),
        max_tracks=int(tracking["max_tracks"]), track_buffer_frames=int(tracking["track_buffer_frames"]),
        min_hits=int(tracking["min_hits"]), iou_gate=float(tracking["iou_gate"]),
        center_gate_px=float(tracking["center_gate_px"]), size_ratio_gate=float(tracking["size_ratio_gate"]),
        appearance_gate=float(tracking["appearance_gate"]), appearance_weight=float(tracking["appearance_weight"]),
        motion_weight=float(tracking["motion_weight"]), iou_weight=float(tracking["iou_weight"]),
        hist_h_bins=int(tracking["hist_h_bins"]), hist_s_bins=int(tracking["hist_s_bins"]),
        hist_update_alpha=float(tracking["hist_update_alpha"]),
        selected_target_timeout_s=float(target["selected_target_timeout_s"]),
        reacquire_max_age_s=float(target["reacquire_max_age_s"]),
        search_speed_percent=float(target["search_speed_percent"]), search_max_turns=int(target["search_max_turns"]),
        search_direction_hold_s=float(target["search_direction_hold_s"]),
        search_full_turn_s=float(target["search_full_turn_s"]),
        base_speed_percent=float(following["base_speed_percent"]),
        max_forward_percent=float(following["max_forward_percent"]),
        turn_speed_percent=float(following["turn_speed_percent"]),
        stop_area_fraction=float(following["stop_area_fraction"]),
        hold_area_fraction=float(following["hold_area_fraction"]),
        steering_deadband=float(following["steering_deadband"]),
        steering_gain=float(following["steering_gain"]), max_steering=float(following["max_steering"]),
        center_hold_timeout_s=float(following["center_hold_timeout_s"]),
        front_stop_cm=float(obstacle["front_stop_cm"]), front_caution_cm=float(obstacle["front_caution_cm"]),
        side_stop_cm=float(obstacle["side_stop_cm"]), side_caution_cm=float(obstacle["side_caution_cm"]),
        ultrasonic_cycle_ms=sensor_hw.trigger_spacing_ms, sensor_timeout_ms=sensor_hw.sensor_timeout_ms,
        avoid_turn_speed_percent=float(obstacle["avoid_turn_speed_percent"]),
        avoid_min_turn_s=float(obstacle["avoid_min_turn_s"]), avoid_max_turn_s=float(obstacle["avoid_max_turn_s"]),
        avoid_recheck_s=float(obstacle["avoid_recheck_s"]),
        max_consecutive_avoid_steps=int(obstacle["max_consecutive_avoid_steps"]),
        prefer_target_direction_weight=float(obstacle["prefer_target_direction_weight"]),
        prefer_clearance_weight=float(obstacle["prefer_clearance_weight"]),
        stby_gpio=motor_hw.stby_gpio, left_in1=motor_hw.left_in1, left_in2=motor_hw.left_in2,
        left_pwm=motor_hw.left_pwm, right_in1=motor_hw.right_in1, right_in2=motor_hw.right_in2,
        right_pwm=motor_hw.right_pwm, pwm_hz=motor_hw.pwm_hz,
        invert_left=motor_hw.invert_left, invert_right=motor_hw.invert_right,
        front_trigger=sensor_hw.front_trigger, front_echo=sensor_hw.front_echo,
        left_trigger=sensor_hw.left_trigger, left_echo=sensor_hw.left_echo,
        right_trigger=sensor_hw.right_trigger, right_echo=sensor_hw.right_echo,
        speed_of_sound_cm_s=sensor_hw.speed_of_sound_cm_s,
        dashboard_host=str(dashboard["host"]), dashboard_port=int(dashboard["port"]),
        follow_default_on=bool(dashboard["follow_default_on"]),
    )
