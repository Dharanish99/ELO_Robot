from __future__ import annotations

from dataclasses import asdict
import os
import queue
import threading
import time
from pathlib import Path

from elo_follow.config import load_config
from elo_follow.state import SharedState
from elo_hal.motor import MotorController
from elo_hal.ultrasonic import UltrasonicArray
from elo_brain.behavior import BehaviorArbiter, BehaviorSignals
from elo_brain.affect import AffectEngine
from elo_brain.calibration import load_camera_calibration, load_drive_calibration, load_range_calibration
from elo_brain.capabilities import CapabilityRegistry
from elo_brain.contracts import SensorReading, SensorSnapshot, TargetState, MotionRequest
from elo_brain.motion import MetricFollowController, ObstaclePlanner, SafetyGate
from elo_brain.replay import BoundedSessionRecorder
from elo_brain.resources import ResourceGovernor
from elo_brain.target_model import CameraCalibration, MetricTargetModel, TargetSelectionHistory
from elo_hal.motion_output import MotionOutputBoundary

from .config import CORE_CONFIG
from .display import DisplayController
from .settings import SettingsStore
from .backend import AIBackendClient
from elo_voice.client import VoiceProcess
from elo_vision.worker import VisionProcess
from elo_brain.perception import PerceptionMixin
from elo_brain.reflex import ReflexLoop
from elo_brain.attention import Attention, load_drives, save_drives, apply_action
from elo_brain.commissioning import motion_readiness
from .demo_uncalibrated import UncalibratedDemoFollower
from .api import CoreAPI
from .ws_api import DashboardWebSocket


class ELOCore(PerceptionMixin):
    """Brain/API coordinator with isolated live vision and voice processes."""

    def __init__(self, replay_mode=False, demo_uncalibrated=False):
        self.replay_mode = bool(replay_mode)
        self.demo_uncalibrated = bool(demo_uncalibrated)
        if self.replay_mode and self.demo_uncalibrated:
            raise ValueError("replay and uncalibrated demo modes cannot be combined")
        self.cfg = load_config()
        self.state = SharedState()
        self.state.mode = "STOPPED"
        self.state.audio_status = "OFF"
        self.state.backend_connected = False
        self.state.started_at = time.time()

        storage = Path(CORE_CONFIG.storage_dir)
        if not storage.is_absolute():
            storage = Path.cwd() / storage
        self.settings = SettingsStore(storage, CORE_CONFIG.default_daily_limit_minutes, CORE_CONFIG.default_visibility_enabled, CORE_CONFIG.default_microphone_muted)
        self.state.audio_muted = bool(self.settings.snapshot().get("microphoneMuted", False))

        self.camera = VisionProcess(self.cfg.hardware.path, replay=self.replay_mode)
        # The detector/model is loaded only while a vision lease is held.
        self.detector = None
        if self.replay_mode:
            from elo_hal.replay_devices import ReplayMotor, ReplayUltrasonic
            self.motors = ReplayMotor()
            self.ultra = ReplayUltrasonic()
        else:
            self.motors = MotorController(self.cfg)
            self.ultra = UltrasonicArray(self.cfg)
        self.display = DisplayController(
            CORE_CONFIG.esp32_serial_port, CORE_CONFIG.esp32_baudrate, CORE_CONFIG.display_fps,
            window_size=self.cfg.hardware.display.window_size,
            ack_deadline_ms=self.cfg.hardware.display.ack_deadline_ms,
        )
        if self.replay_mode:
            from elo_hal.display_sim import SimulatedDisplayTransport
            self.display.transport = SimulatedDisplayTransport()
        self.backend = AIBackendClient(CORE_CONFIG, self.state, self.display)
        self.audio = VoiceProcess(CORE_CONFIG, self.state, self.display, self.settings,
                                  self._queue_backend_event, replay=self.replay_mode)
        self.api = CoreAPI(CORE_CONFIG, self)
        self.ws_api = DashboardWebSocket(CORE_CONFIG.api_host, CORE_CONFIG.api_port + 1, self)
        hardware = self.cfg.hardware
        camera_calibration = CameraCalibration(
            hardware.camera.focal_x_px,
            hardware.camera.focal_y_px,
            hardware.camera.horizontal_fov_deg,
            hardware.camera.vertical_fov_deg,
            source=hardware.camera.geometry_evidence,
        )
        calibration_root = hardware.path.parent
        camera_result = load_camera_calibration(
            calibration_root / hardware.calibration.camera_path, camera_calibration
        )
        range_result = load_range_calibration(calibration_root / hardware.calibration.range_path)
        drive_result = load_drive_calibration(calibration_root / hardware.calibration.drive_path)
        self.calibration_status = {
            "camera": {"status": camera_result.status, "detail": camera_result.detail},
            "range": {"status": range_result.status, "detail": range_result.detail},
            "drive": {"status": drive_result.status, "detail": drive_result.detail},
            "hardware_motion_review": "not_run",
        }
        self.target_model = MetricTargetModel(camera_result.value, range_result.value)
        self.drive_calibration = drive_result.value
        self.motion_output = MotionOutputBoundary(self.motors, self.drive_calibration)
        self.target_history = TargetSelectionHistory(history_s=3.0, max_frame_skew_s=0.35)
        self.target_lock = threading.RLock()
        self.target_states: dict[str, TargetState] = {}
        self.selected_target_source = "none"
        self.metric_follow = MetricFollowController()
        self.obstacle_planner = ObstaclePlanner()
        self.safety_gate = SafetyGate()
        self.last_motion_goal = MotionRequest.stop(time.time(), "startup")
        self.last_motion_output = MotionRequest.stop(time.time(), "startup")
        ready, reason = motion_readiness(hardware, self.calibration_status)
        self.motion_output_enabled = bool(ready and not self.replay_mode and
            os.getenv("ELO_MOTION_ENABLED", "0").lower() in {"1", "true"})
        self.calibration_status["hardware_motion_review"] = reason
        self.demo_follower = (UncalibratedDemoFollower(self.motors, hardware.path.parent / "runtime")
                              if self.demo_uncalibrated else None)
        # Starting the process with --demo-uncalibrated only makes the bounded
        # demo controller available. Dashboard must explicitly enable it before
        # a FOLLOW command may arm direct Pi motor output.
        self.demo_mode_enabled = False
        self.reflex = ReflexLoop(self._sensor_snapshot, self.motion_output, self.motion_output_enabled)
        self.attention = Attention()
        self.latest_observation_ts = 0.0
        self._last_person_event = 0.0
        self._last_greeting = -100.0
        self._last_sound_event = 0.0
        self._path_budget_m = 0.0
        self._stuck_since = None
        self.affect_path = storage / "affect.json"
        self.autonomy_level = "supervised"
        self.follow_active = False
        self.conversation_active = False
        self.behavior_arbiter = BehaviorArbiter()
        self.behavior_state = None
        self.affect = AffectEngine(load_drives(self.affect_path))
        self.capabilities = CapabilityRegistry(
            dependencies={"vision": ("camera", "detector"), "camera_preview": ("camera",)},
            grace_s=20.0,
        )
        self.capability_lock = threading.RLock()
        self.capability_lease_deadlines: dict[tuple[str, str], float | None] = {}
        self.replay = BoundedSessionRecorder(max_events=20000)
        self.resource_governor = ResourceGovernor()
        self.resource_metrics = {"rss_bytes": None, "level": "normal", "actions": []}
        self._vision_suspended_by_resources = False
        self._drop_preview = False
        self._vision_stride = 1
        self._vision_fovea_only = False
        self._vision_frame_count = 0
        self._last_replay_sample = 0.0
        self._detector_retry_at = 0.0
        self._vision_error = ""
        self._vision_wake = threading.Event()
        self.backend_event_queue: queue.Queue = queue.Queue(maxsize=256)
        self.backend_event_thread = threading.Thread(target=self._backend_event_loop,
                                                     name="elo-backend-events", daemon=True)
        self.stop_evt = threading.Event()
        self.interaction_started_at = None
        self._last_obstacle = False
        self._last_avoid = False
        self._last_mode = "STOPPED"
        self.vision_thread = threading.Thread(target=self._vision_loop, name="elo-vision", daemon=True)
        self.control_thread = threading.Thread(target=self._control_loop, name="elo-control", daemon=True)
        self.voice_thread = threading.Thread(target=self._voice_loop, name="elo-voice-supervisor", daemon=True)
        self.resource_thread = threading.Thread(target=self._resource_loop, name="elo-resource-governor", daemon=True)

    def acquire_capability(self, capability: str, owner: str, ttl_s: float | None = None):
        now = time.monotonic()
        with self.capability_lock:
            self.capabilities.acquire(capability, owner, now)
            self.capability_lease_deadlines[(capability, owner)] = None if ttl_s is None else now + max(0.1, float(ttl_s))
        self._vision_wake.set()
        return self.capabilities.snapshot()

    def release_capability(self, capability: str, owner: str):
        now = time.monotonic()
        with self.capability_lock:
            self.capabilities.release(capability, owner, now)
            self.capability_lease_deadlines.pop((capability, owner), None)
        return self.capabilities.snapshot()

    def _expire_capability_leases(self, now: float):
        with self.capability_lock:
            expired = [key for key, deadline in self.capability_lease_deadlines.items()
                       if deadline is not None and deadline <= now]
            for capability, owner in expired:
                self.capabilities.release(capability, owner, now)
                self.capability_lease_deadlines.pop((capability, owner), None)

    def _capability_status(self):
        now = time.monotonic()
        with self.capability_lock:
            raw = self.capabilities.snapshot()
        return {
            name: {
                "references": item["references"],
                "shutdown_in_s": None if item["shutdown_at"] is None else max(0.0, item["shutdown_at"] - now),
            }
            for name, item in raw.items()
        }

    def _emit_mode_event(self, mode: str, reason: str):
        if mode != self._last_mode:
            session_id = self.audio.snapshot().get("session_id")
            self._queue_backend_event("mode_changed", session_id, {"mode": mode, "reason": reason})
            self._last_mode = mode

    def _queue_backend_event(self, event: str, session_id: str | None, data: dict):
        try:
            self.backend_event_queue.put_nowait((event, session_id, data))
        except queue.Full:
            with self.state.lock:
                self.state.last_error = f"backend event queue full; dropped {event}"

    def _backend_event_loop(self):
        while not self.stop_evt.is_set():
            try:
                item = self.backend_event_queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if item is None:
                self.backend_event_queue.task_done()
                break
            event, session_id, data = item
            try:
                self.backend.send_event(event, session_id, data)
            except Exception as exc:
                with self.state.lock:
                    self.state.ai_last_error = str(exc)[:300]
            finally:
                self.backend_event_queue.task_done()

    def _sensor_snapshot(self) -> SensorSnapshot:
        readings = self.ultra.snapshot_readings()
        def reading(name):
            item = readings.get(name, {})
            return SensorReading(item.get("distance_m"), item.get("timestamp"), bool(item.get("valid")))
        return SensorSnapshot(reading("front"), reading("left"), reading("right"), time.time())

    def _selected_target_state(self) -> TargetState | None:
        with self.state.lock:
            selected_id = self.state.selected_id
        if selected_id is None:
            return None
        with self.target_lock:
            return self.target_states.get(str(selected_id))

    def _update_local_state(self, mode: str, safety_stop: bool, target_visible: bool,
                            now_mono: float, conversation_active: bool, follow_active: bool):
        affect = self.affect.step(
            dt=0.02,
            now=now_mono,
            moving=abs(self.reflex.last_output.linear_mps) > 0.001,
            resting=mode == "STOPPED" and not conversation_active and not follow_active,
        )
        self.behavior_state = self.behavior_arbiter.update(
            BehaviorSignals(
                safety_stop=safety_stop,
                stuck=self.last_motion_goal.linear_mps > 0 and self._stuck_since is not None,
                greet=target_visible and now_mono - self._last_greeting < 1.5,
                reaction=now_mono - self._last_sound_event < 0.8,
                conversation=conversation_active and self.audio.status.get("status") in {"RECORDING","THINKING","SPEAKING"},
                follow=follow_active,
                target_visible=target_visible,
                attention=target_visible and not follow_active and not conversation_active,
                energy=affect.energy,
            ),
            now=now_mono,
            wall_timestamp=time.time(),
        )
        if affect.valence > 0.32:
            baseline = "happy_bounce"
        elif affect.valence < -0.25:
            baseline = "sad"
        elif affect.arousal > 0.28 or target_visible:
            baseline = "curious"
        else:
            baseline = "settle"
        self.display.director.set_affect_baseline(baseline)
        if safety_stop:
            self.display.director.request("scared_nervous", "safety", "local-safety")
        else:
            self.display.director.clear("local-safety", "safety")

    def _demo_control_tick(self, target: TargetState | None, sensors: SensorSnapshot,
                           now_wall: float, now_mono: float, mode: str,
                           conversation_active: bool) -> None:
        """Run the explicit bounded demo path without altering normal V2 output."""
        assert self.demo_follower is not None
        if self.follow_active and self.demo_mode_enabled:
            result = self.demo_follower.step(target, sensors, now_wall=now_wall, now_mono=now_mono)
        else:
            result = self.demo_follower.stop(
                "demo_not_following" if self.demo_mode_enabled else "demo_mode_disabled",
                latch=False,
            )
        sensors_clear = self._demo_sensors_clear(sensors, now_wall)
        state_reason = result.reason
        if not self.follow_active and not sensors_clear:
            state_reason = "demo_sensor_preflight_blocked"
        motion = MotionRequest(now_wall, 0.10, 0.0, 0.0, "uncalibrated_demo", state_reason)
        self.last_motion_goal = motion
        self.last_motion_output = motion
        # Idle/disabled are deliberate zero-output states, not a sensor fault.
        # All unexpected/loss/obstacle stop reasons remain visible as locks.
        hard_stop = not result.active and result.reason not in {
            "target_distance_hold", "demo_not_following", "demo_mode_disabled",
        }
        with self.state.lock:
            self.state.command = (round(result.left_percent, 2), round(result.right_percent, 2))
            self.state.reason = state_reason
            self.state.moving = result.active
            self.state.follow_enabled = self.follow_active and self.demo_mode_enabled
            self.state.safety_locked = hard_stop or not sensors_clear
            if hard_stop:
                self.follow_active = False
                self.state.follow_enabled = False
                self.state.mode = "STOPPED"
        self._update_local_state(mode, hard_stop or not sensors_clear, target is not None, now_mono,
                                 conversation_active, self.follow_active)
        self.replay.record("uncalibrated_demo_drive", {
            "target_id": None if target is None else target.track_id,
            "left_percent": result.left_percent,
            "right_percent": result.right_percent,
            "reason": state_reason,
            "target_height_ratio": result.target_height_ratio,
            "frame_age_s": result.frame_age_s,
            "minimum_sensor_m": result.minimum_sensor_m,
            "drive_elapsed_s": result.drive_elapsed_s,
        })

    def _demo_sensors_clear(self, sensors: SensorSnapshot, now_wall: float) -> bool:
        """Use the same all-sensor margin for Dashboard preflight and drive time."""
        if self.demo_follower is None:
            return False
        for reading in (sensors.front, sensors.left, sensors.right):
            if (not reading.is_fresh(now_wall, max_age_s=0.30)
                    or reading.distance_m is None
                    or reading.distance_m <= self.demo_follower.limits.obstacle_margin_m):
                return False
        return True

    def _control_loop(self):
        period = 0.02; next_t = time.monotonic()
        while not self.stop_evt.is_set():
            try:
                now_mono = time.monotonic()
                now_wall = time.time()
                obs = self.ultra.snapshot()
                sensors = self._sensor_snapshot()
                with self.state.lock:
                    self.state.obstacles = obs
                    mode = self.state.mode
                    follow_active = self.follow_active
                    conversation_active = self.conversation_active
                    self.state.moving = follow_active
                    self.state.follow_enabled = follow_active
                    front_blocked = obs.get("front") is not None and float(obs["front"]) <= self.cfg.front_stop_cm
                    left_blocked = obs.get("left") is not None and float(obs["left"]) <= self.cfg.side_stop_cm
                    right_blocked = obs.get("right") is not None and float(obs["right"]) <= self.cfg.side_stop_cm
                    obstacle = bool(front_blocked or left_blocked or right_blocked)
                    self.state.safety_locked = obstacle or not sensors.front.is_fresh(now_wall)
                if obstacle != self._last_obstacle:
                    self._queue_backend_event("obstacle_detected" if obstacle else "obstacle_cleared", self.audio.snapshot().get("session_id"), {"obstacles": obs})
                    self.display.set_emotion("surprised" if obstacle else "neutral")
                    self._last_obstacle = obstacle

                target = self._selected_target_state()
                if target is not None and time.time() - target.timestamp > 0.35:
                    target = None
                with self.target_lock:
                    visible_targets = {key:value for key,value in self.target_states.items()
                                       if time.time()-value.timestamp <= 0.35}
                self.attention.observe(visible_targets, self.state.selected_id, now_mono)
                self.display.gaze_bearing = self.attention.gaze(now_mono)
                if visible_targets and now_mono - self._last_person_event > 3.0:
                    self.affect.event("person_visible")
                    self._last_person_event = now_mono
                    if now_mono - self._last_greeting > 60:
                        self._last_greeting = now_mono
                        self.display.director.request("happy", "transient", "greet", ttl_s=1.2)
                if self.conversation_active and self.session_current()["remainingMinutes"] <= 0:
                    self.end_interaction()
                if self.demo_uncalibrated:
                    self._demo_control_tick(target, sensors, now_wall, now_mono, mode, conversation_active)
                    self._emit_mode_event(self.state.mode, self.state.reason)
                    next_t = max(next_t + period, time.monotonic())
                    self.stop_evt.wait(max(0.0, next_t - time.monotonic()))
                    continue
                if follow_active:
                    goal = self.metric_follow.compute(target)
                else:
                    self.metric_follow.reset()
                    goal = MotionRequest.stop(time.time(), "mode_not_following", "metric_follow")
                planned = self.obstacle_planner.plan(goal, sensors)
                if self.autonomy_level == "parked":
                    planned = MotionRequest.stop(now_wall, "parked", "local_planner")
                elif self.autonomy_level == "free":
                    self._path_budget_m += abs(self.reflex.last_output.linear_mps) * period
                    if self._path_budget_m >= 3.0:
                        self.stop_robot(clear_audio=False)
                        planned = MotionRequest.stop(now_wall, "conservative_path_budget", "local_planner")
                    else:
                        planned = MotionRequest(planned.timestamp, planned.ttl_s,
                            min(0.15, planned.linear_mps), max(-0.6,min(0.6,planned.angular_rps)),
                            planned.source, planned.reason)
                if planned.reason == "stuck_no_safe_arc":
                    if self._stuck_since is None:
                        self._stuck_since = now_mono
                        self.affect.event("failure")
                        self.display.director.request("confused", "transient", "stuck", ttl_s=2.0)
                else:
                    self._stuck_since = None
                self.reflex.submit(planned)
                output = self.reflex.last_output
                self.last_motion_goal = goal
                self.last_motion_output = output
                with self.state.lock:
                    self.state.command = (output.linear_mps, output.angular_rps)
                    self.state.reason = output.reason

                safety_stop = follow_active and (
                    not sensors.front.is_fresh(now_wall)
                    or (sensors.front.distance_m is not None and sensors.front.distance_m <= self.obstacle_planner.stop_distance_m)
                )
                self._update_local_state(mode, safety_stop, target is not None, now_mono,
                                         conversation_active, follow_active)

                if now_mono - self._last_replay_sample >= 0.1:
                    self.replay.record("control", {
                        "mode": mode,
                        "sensors": {
                            name: {"distance_m": getattr(sensors, name).distance_m,
                                   "timestamp": getattr(sensors, name).timestamp,
                                   "valid": getattr(sensors, name).valid}
                            for name in ("front", "left", "right")
                        },
                        "goal": asdict(goal),
                        "planned": asdict(planned),
                        "output": asdict(output),
                        "target_id": None if target is None else target.track_id,
                        "motion_output_enabled": self.motion_output_enabled,
                    })
                    self._last_replay_sample = now_mono

                self._emit_mode_event(mode, self.state.reason)
            except Exception as exc:
                with self.state.lock: self.state.last_error = f"control: {exc}"
                try: self.reflex.halt()
                except Exception: pass
            next_t = max(next_t + period, time.monotonic())
            self.stop_evt.wait(max(0.0, next_t - time.monotonic()))

    @staticmethod
    def _current_rss_bytes() -> int | None:
        try:
            page_size = os.sysconf("SC_PAGE_SIZE")
            resident_pages = int(Path("/proc/self/statm").read_text(encoding="ascii").split()[1])
            return resident_pages * page_size
        except (OSError, ValueError, IndexError, AttributeError):
            return None

    def _resource_loop(self):
        while not self.stop_evt.is_set():
            from elo_runtime.channels import rss_bytes
            samples = {"brain": rss_bytes(),
                       "vision": rss_bytes(self.camera.process.pid) if self.camera.process else 0,
                       "voice": rss_bytes(self.audio.process.pid) if self.audio.process else 0}
            rss = sum(samples.values()) if all(value is not None for value in samples.values()) else None
            decision = self.resource_governor.evaluate(rss)
            suspended = "suspend_vision" in decision.actions
            if suspended != self._vision_suspended_by_resources:
                self._vision_suspended_by_resources = suspended
                self._vision_wake.set()
            self._drop_preview = "drop_app_preview" in decision.actions
            self._vision_stride = 2 if "reduce_vision_workload" in decision.actions else 1
            self._vision_fovea_only = "fovea_only" in decision.actions
            self.resource_metrics = {"rss_bytes": rss, "level": decision.level,
                                     "actions": list(decision.actions), "process_rss_bytes": samples}
            try:
                self.replay.record("resources", self.resource_metrics)
            except Exception:
                pass
            self.stop_evt.wait(2.0)

    def targets(self):
        self.acquire_capability("vision", "dashboard-target-poll", ttl_s=4.0)
        with self.target_lock:
            metric_targets = dict(self.target_states)
        with self.state.lock:
            items = []
            frame_timestamp = self.latest_observation_ts or time.time()
            fw = max(1, int(self.cfg.camera_width))
            fh = max(1, int(self.cfg.camera_height))
            for t in self.state.tracks:
                if t.get("misses", 0) != 0:
                    continue
                x1, y1, x2, y2 = [float(v) for v in t["bbox"]]
                state = metric_targets.get(str(t["id"]))
                items.append({
                    "id": str(t["id"]),
                    "label": f"Person {t['id']}",
                    "confidence": round(float(t["score"]), 3),
                    "distance": None if state is None else state.range_m,
                    "distance_source": None if state is None else state.range_source,
                    "range_m": None if state is None else state.range_m,
                    "range_confidence": 0.0 if state is None else state.range_confidence,
                    "bearing_rad": None if state is None else state.bearing_rad,
                    "identity_confidence": 0.0 if state is None else state.identity_confidence,
                    "metric_state": None if state is None else state.to_dict(),
                    "last_side": t.get("last_side", "center"),
                    "tracking_state": "tracked",
                    "bbox": {
                        "x": max(0.0, min(1.0, x1 / fw)),
                        "y": max(0.0, min(1.0, y1 / fh)),
                        "width": max(0.0, min(1.0, (x2 - x1) / fw)),
                        "height": max(0.0, min(1.0, (y2 - y1) / fh)),
                    },
                })
            return {
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "frame_timestamp": frame_timestamp,
                "frame_width": fw,
                "frame_height": fh,
                "targets": items,
            }

    def camera_status(self):
        self.acquire_capability("camera_preview", "dashboard-camera-poll", ttl_s=5.0)
        with self.state.lock:
            has_frame = self.state.camera_jpeg is not None
            frame_age_ms = None if not has_frame else round(max(0.0, time.time() - self.state.camera_frame_at) * 1000.0, 1)
            fps = round(float(self.state.vision_fps), 1)
        return {
            "available": has_frame,
            "streaming": has_frame,
            "width": int(self.cfg.camera_width),
            "height": int(self.cfg.camera_height),
            "fps": fps or int(self.cfg.camera_fps),
            "format": "mjpeg",
            "local_only": True,
            "frame_age_ms": frame_age_ms,
            "vision_error": self._vision_error or None,
            "lifecycle": self._capability_status(),
        }

    def camera_jpeg(self):
        self.acquire_capability("camera_preview", "dashboard-camera-stream", ttl_s=5.0)
        with self.state.lock:
            return bytes(self.state.camera_jpeg) if self.state.camera_jpeg else None

    def camera_frame_timestamp(self):
        with self.state.lock:
            return float(self.state.camera_frame_at) if self.state.camera_frame_at else None

    def select_target(self, target_id):
        return False, "V2 requires target x/y and frame_timestamp; integer-only selection is unsafe"

    def clear_target_selection(self):
        """Cancel a Dashboard target and halt follow before a stale lock can be reused."""
        self.stop_robot(clear_audio=False)
        with self.target_lock:
            self.selected_target_source = "none"
            self.target_history.clear_selection()
        with self.state.lock:
            self.state.selected_id = None
            self.state.requested_selected_id = None
            self.state.last_target = None
            self.state.target_last_seen = 0.0
            self.state.search_active = False
            self.state.search_count = 0
            self.state.reason = "target-cleared"
        self._queue_backend_event("target_cleared", self.audio.snapshot().get("session_id"), {})
        return True, "target selection cleared"

    def select_target_at(self, x: float, y: float, frame_timestamp: float,
                         tolerance: float = 0.04):
        with self.target_lock:
            result = self.target_history.select(x, y, frame_timestamp, tolerance)
            if not result.accepted or result.track_id is None:
                return False, result.reason, result
            self.selected_target_source = "v2_timestamped_geometry"
            track_id = result.track_id
        try:
            numeric_id = int(track_id)
        except ValueError:
            return False, "target_id_not_supported_by_legacy_tracker", result
        with self.state.lock:
            self.state.requested_selected_id = numeric_id
            self.state.selected_id = numeric_id
            self.state.reason = "target-selected-v2"
        self._queue_backend_event("target_selected", self.audio.snapshot().get("session_id"), {
            "target_id": track_id,
            "selection_source": "timestamped_geometry",
            "frame_timestamp": float(frame_timestamp),
            "pending_reacquisition": result.pending,
        })
        self.display.set_emotion("curious")
        if self.demo_uncalibrated:
            # Selection only locks the person.  The Dashboard's separate
            # FOLLOW command is the explicit opt-in that arms motor output.
            return True, f"{result.reason}; selected target ready for uncalibrated demo FOLLOW", result
        return True, result.reason, result

    def set_autonomy_level(self, level: str):
        requested = str(level).strip().lower()
        if requested not in {"parked", "supervised", "free"}:
            return False, "autonomy must be parked, supervised, or free"
        if requested == "free" and not self.motion_output_enabled:
            return False, "free autonomy is locked until calibrated motion passes Pi hardware acceptance"
        self.autonomy_level = requested
        self._path_budget_m = 0.0
        if requested == "parked":
            self.stop_robot()
        return True, requested

    def set_demo_mode(self, enabled: bool):
        """Enable/disable the already explicit --demo-uncalibrated controller.

        This is intentionally not a way to bypass the normal calibration path:
        a normal Core rejects it, and disabling always sends an immediate stop.
        """
        if not self.demo_uncalibrated or self.demo_follower is None:
            return False, "demo mode is unavailable; start Pi Core with --demo-uncalibrated"
        if not isinstance(enabled, bool):
            return False, "demo mode enabled must be a boolean"
        if not enabled:
            # Stop first, then revoke permission so there is no interval in
            # which a retained Dashboard command can resume movement.
            self.stop_robot(clear_audio=False)
            self.demo_mode_enabled = False
            with self.state.lock:
                self.state.reason = "uncalibrated-demo-disabled"
            return True, "uncalibrated demo motion disabled and motors stopped"
        self.demo_mode_enabled = True
        with self.state.lock:
            self.state.reason = "uncalibrated-demo-enabled"
            self.state.moving = False
            self.state.follow_enabled = False
        return True, "uncalibrated demo motion enabled; select a target and tap FOLLOW"

    def set_mode(self, mode):
        mode = mode.upper()
        if mode in {"FOLLOW", "MOVING"}:
            if self.demo_uncalibrated:
                if not self.demo_mode_enabled:
                    return False, "enable Demo Motion in the Dashboard before uncalibrated demo FOLLOW"
                if not self._demo_sensors_clear(self._sensor_snapshot(), time.time()):
                    return False, "clear all three ultrasonic sensors beyond the 35 cm demo margin before FOLLOW"
                with self.state.lock:
                    if self.state.selected_id is None:
                        return False, "select a target before uncalibrated demo FOLLOW"
                    selected_id = self.state.selected_id
                    self.follow_active = True
                    self.state.mode = "MOVING"
                    self.state.reason = "uncalibrated-demo-follow"
                    self.state.moving = False
                    self.state.follow_enabled = True
                assert self.demo_follower is not None
                self.demo_follower.arm(str(selected_id))
                self.acquire_capability("vision", "follow-controller")
                self.display.set_emotion("curious")
                self._queue_backend_event("follow_started", None, {
                    "target_id": str(selected_id), "mode": "uncalibrated_demo"})
                return True, "UNCALIBRATED DEMO FOLLOW requested"
            if not self.motion_output_enabled:
                return False, "FOLLOW is locked until range and drive calibration plus Pi hardware acceptance are recorded"
            if self.autonomy_level == "parked":
                return False, "leave parked autonomy before FOLLOW"
            with self.state.lock:
                if self.state.selected_id is None:
                    return False, "select a target before FOLLOW"
                if self.state.safety_locked:
                    return False, "safety obstacle active"
                self.follow_active = True
                self.state.mode = "MOVING"
                self.state.reason = "dashboard-follow"
            self.reflex.resume()
            self.acquire_capability("vision", "follow-controller")
            self.affect.event("follow_success")
            self.display.set_segment("settle")
            self._queue_backend_event("follow_started", None, {"target_id": str(self.state.selected_id)})
            return True, "FOLLOW requested"
        if mode in {"INTERACT", "INTERACTING"}:
            return self.start_interaction()
        if mode in {"STOP", "STOPPED"}:
            self.stop_robot(); return True, "STOPPED"
        return False, "mode must be FOLLOW, INTERACT, or STOP"

    def start_interaction(self):
        if self.conversation_active:
            return True, "INTERACTING"
        if bool(self.settings.snapshot().get("microphoneMuted")):
            return False, "microphone muted"
        if not self.settings.can_start():
            return False, "daily interaction limit reached"
        with self.state.lock:
            self.conversation_active = True
            self.state.mode = "MOVING" if self.follow_active else "INTERACTING"
            self.state.moving = self.follow_active
            self.state.follow_enabled = self.follow_active
            self.state.reason = "dashboard-interact"
        self.interaction_started_at = time.time()
        self.audio.start_session()
        self.affect.event("conversation")
        self.display.set_emotion("curious")
        return True, "INTERACTING" if self.state.backend_connected else "INTERACTING (backend offline; local mode)"

    def end_interaction(self):
        self.audio.end_session()
        self.display.set_segment("settle")
        with self.state.lock:
            self.conversation_active = False
            self.state.mode = "MOVING" if self.follow_active else "STOPPED"
            self.state.moving = self.follow_active
            self.state.follow_enabled = self.follow_active
            self.state.reason = "interaction-ended"
        self.interaction_started_at = None
        if not self.follow_active:
            try: self.reflex.halt()
            except Exception: pass

    def stop_robot(self, clear_audio=True):
        if self.demo_follower is not None:
            self.demo_follower.stop("dashboard_stop")
        self.reflex.halt()
        with self.state.lock:
            previous = self.state.mode
            self.follow_active = False
            if clear_audio:
                self.conversation_active = False
            self.state.mode = "INTERACTING" if self.conversation_active else "STOPPED"
            self.state.moving = False
            self.state.follow_enabled = False
            self.state.reason = "dashboard-stop"
        self.release_capability("vision", "follow-controller")
        if clear_audio:
            self.audio.end_session()
        self.display.set_segment("settle")
        try: self.reflex.halt()
        except Exception: pass
        if previous == "MOVING":
            self._queue_backend_event("follow_stopped", None, {})

    def start_recording(self):
        with self.state.lock:
            if not self.conversation_active:
                return False, "enter INTERACT first"
        try:
            self.audio.start_recording(); return True, "recording"
        except Exception as exc:
            return False, str(exc)

    def stop_recording(self):
        with self.state.lock:
            if not self.conversation_active:
                return {"success": False, "error": {"code": "NOT_INTERACTING", "message": "ELO is not in INTERACT mode"}}
        return self.audio.stop_recording()

    def session_current(self):
        settings = self.settings.snapshot()
        elapsed = 0.0
        with self.state.lock:
            if self.interaction_started_at:
                elapsed = max(0.0, time.time() - self.interaction_started_at) / 60.0
        return {
            "elapsedMinutes": round(elapsed, 2),
            "dailyLimitMinutes": int(settings["dailyLimitMinutes"]),
            "usedMinutesToday": round(float(settings.get("usedMinutes", 0.0)) + elapsed, 2),
            "remainingMinutes": round(max(0.0, float(settings["dailyLimitMinutes"]) - float(settings.get("usedMinutes", 0.0)) - elapsed), 2),
            "active": self.conversation_active,
        }

    def snapshot(self):
        with self.state.lock:
            s = self.state.snapshot()
            mode = self.state.mode
            backend = self.state.backend_connected
            obstacles = dict(self.state.obstacles)
        normalized = {"MOVING": "moving", "INTERACTING": "interacting", "STOPPED": "stopped"}.get(mode, "unknown")
        s.update({
            "online": True,
            "mode": mode,
            "state": normalized,
            "target_id": str(self.state.selected_id) if self.state.selected_id is not None else None,
            "obstacle": bool(
                (obstacles.get("front") is not None and float(obstacles["front"]) <= self.cfg.front_stop_cm)
                or (obstacles.get("left") is not None and float(obstacles["left"]) <= self.cfg.side_stop_cm)
                or (obstacles.get("right") is not None and float(obstacles["right"]) <= self.cfg.side_stop_cm)
            ),
            "ai_connected": backend,
            "audio_ready": bool(self.audio.status.get("capture_ready")) and not self.settings.snapshot().get("microphoneMuted", False),
            "display_connected": self.display.snapshot()["connected"],
            "safety_locked": bool(s.get("safety_locked", False)),
            "serverTime": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "last_error": s.get("last_error") or s.get("ai_last_error") or None,
            "settings": {
                "microphoneMuted": bool(self.settings.snapshot().get("microphoneMuted", False)),
                "visibilityEnabled": bool(self.settings.snapshot().get("visibilityEnabled", True)),
            },
            "uncalibratedDemo": self._demo_status(),
        })
        return s

    def _demo_status(self):
        if self.demo_follower is None:
            return None
        status = self.demo_follower.snapshot()
        status["enabled"] = bool(self.demo_mode_enabled)
        status["requiresDashboardEnable"] = True
        return status

    def v2_snapshot(self):
        legacy = self.snapshot()
        with self.target_lock:
            targets = [target.to_dict() for target in self.target_states.values()]
            selected_source = self.selected_target_source
        capabilities = self._capability_status()
        if self.behavior_state is None:
            behavior = asdict(self.behavior_arbiter.update(BehaviorSignals(), now=time.monotonic(), wall_timestamp=time.time()))
        else:
            behavior = asdict(self.behavior_state)
        sensor_snapshot = self._sensor_snapshot()
        obstacles = {
            name: {
                "distance_m": getattr(sensor_snapshot, name).distance_m,
                "valid": getattr(sensor_snapshot, name).valid,
                    "age_ms": (None if getattr(sensor_snapshot, name).timestamp is None else round(
                    max(0.0, (time.time() - getattr(sensor_snapshot, name).timestamp) * 1000.0), 1)),
            }
            for name in ("front", "left", "right")
        }
        return {
            "schema_version": 2,
            "timestamp": time.time(),
            "robot": {
                "state": legacy["state"],
                "mode": legacy["mode"],
                "autonomy": self.autonomy_level,
                "capabilities": {"conversation": self.conversation_active,
                                  "person_follow": self.follow_active},
                "safety_locked": legacy["safety_locked"],
                "reason": legacy.get("reason"),
            },
            "targets": targets,
            "selection": {"target_id": legacy["target_id"], "source": selected_source},
            "behavior": behavior,
            "affect": asdict(self.affect.snapshot()),
            "obstacles": obstacles,
            "camera_preview": {
                "available": self.camera_jpeg_available(),
                "frame_timestamp": self.camera_frame_timestamp(),
                "width": int(self.cfg.camera_width),
                "height": int(self.cfg.camera_height),
            },
            "speech": self.audio.snapshot(),
            "motion": {"goal": asdict(self.last_motion_goal), "output": asdict(self.last_motion_output),
                       "enabled": self.motion_output_enabled,
                       "uncalibrated_demo": self._demo_status()},
            "capabilities": capabilities,
            "diagnostics": {
                "backend_connected": legacy["ai_connected"],
                "camera": self.camera.health().__dict__,
                "detector_loaded": self.detector is not None,
                "vision_error": self._vision_error or None,
                "display": self.display.snapshot(),
                "resources": dict(self.resource_metrics),
                "calibration": dict(self.calibration_status),
                "replay_events": len(self.replay.snapshot()),
                "last_error": legacy.get("last_error"),
            },
        }

    def camera_jpeg_available(self):
        with self.state.lock:
            return self.state.camera_jpeg is not None

    def _voice_loop(self):
        while not self.stop_evt.is_set():
            try:
                for event in self.audio.poll({"affect": asdict(self.affect.snapshot()),
                    "autonomy": self.autonomy_level, "following": self.follow_active}):
                    if event.get("type") == "status":
                        if self.attention.sound(event.get("doa"), time.monotonic()):
                            if time.monotonic() - self._last_sound_event > 2:
                                self._last_sound_event = time.monotonic()
                                self.affect.event("sudden_sound", intensity=0.3)
                    elif event.get("type") == "action":
                        accepted = apply_action(event["event"], self.display)
                        self.replay.record("backend_action", {"accepted":accepted,"event":event["event"]})
            except Exception as exc:
                with self.state.lock: self.state.ai_last_error = str(exc)
            self.stop_evt.wait(0.03)

    def start(self):
        self.stop_robot()
        try:
            self.ultra.start()
        except Exception as exc:
            with self.state.lock:
                self.state.last_error = f"ultrasonic unavailable: {exc}"
        self.display.start()
        self.audio.start()
        self.voice_thread.start()
        if not self.demo_uncalibrated:
            self.reflex.start()
        self.backend_event_thread.start()
        self.vision_thread.start()
        self.control_thread.start()
        self.resource_thread.start()
        self.api.start()
        self.ws_api.start()
        print(f"[ELO] Dashboard API: http://<PI-IP>:{CORE_CONFIG.api_port}")
        print(f"[ELO] V2 Dashboard WebSocket: ws://<PI-IP>:{CORE_CONFIG.api_port + 1}/v2/ws")
        print(f"[ELO] AI Backend: {CORE_CONFIG.backend_ws_url}")
        if os.getenv("ELO_AUTO_LISTEN", "1").lower() in {"1", "true"}:
            self.start_interaction()
        print(f"[ELO] V2 workers running. Motion enabled: {self.motion_output_enabled}")
        if self.demo_uncalibrated:
            print("[ELO] !!! UNCALIBRATED DEMO MODE: 25% cap, gradual ramp, local stops, 60 s drive limit !!!")
            print("[ELO] !!! Demo Motion starts DISABLED; enable it explicitly in the Dashboard before FOLLOW !!!")

    def stop(self):
        self.stop_evt.set()
        self._vision_wake.set()
        try: self.stop_robot()
        except Exception: pass
        for thread in (self.vision_thread, self.control_thread, self.resource_thread, self.voice_thread):
            if thread.is_alive():
                thread.join(timeout=2.0)
        try: self.audio.shutdown()
        except Exception: pass
        try: self.ws_api.stop()
        except Exception: pass
        try: self.api.stop()
        except Exception: pass
        if self.backend_event_thread.is_alive():
            self.backend_event_thread.join(timeout=0.25)
        try: self.backend.stop()
        except Exception: pass
        try: self.display.stop()
        except Exception: pass
        try: self.ultra.stop()
        except Exception: pass
        try: self.camera.close()
        except Exception: pass
        try: self.reflex.close()
        except Exception: pass
        try:
            if self.demo_follower is not None:
                self.demo_follower.close()
        except Exception: pass
        try: save_drives(self.affect_path, self.affect)
        except Exception: pass
        try: self.motors.close()
        except Exception: pass
