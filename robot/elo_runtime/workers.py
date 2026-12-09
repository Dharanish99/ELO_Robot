from __future__ import annotations

from dataclasses import asdict
import math
import queue
import time
import uuid

from elo_brain.affect import AffectEngine
from elo_brain.behavior import BehaviorArbiter, BehaviorSignals
from elo_brain.contracts import MotionRequest, SensorReading, SensorSnapshot, TargetState
from elo_brain.motion import MetricFollowController, ObstaclePlanner, SafetyGate
from elo_brain.target_model import CameraCalibration, MetricTargetModel, RangeCalibration
from elo_voice.gcc_phat import gcc_phat
from elo_voice.protocol import VoiceTurnRegistry
from elo_runtime.contracts import make_envelope, validate_envelope


def _sensor(raw: dict | None) -> SensorReading:
    raw = raw or {}
    return SensorReading(raw.get("distance_m"), raw.get("timestamp"), bool(raw.get("valid", False)))


def _target(raw: dict | None) -> TargetState | None:
    if raw is None:
        return None
    data = dict(raw)
    if isinstance(data.get("bbox"), dict):
        box = data["bbox"]
        data["bbox"] = (box["x"], box["y"], box["width"], box["height"])
    data["covariance"] = tuple(data["covariance"])
    data["bbox"] = tuple(data["bbox"])
    return TargetState(**data)


class WorkerState:
    def __init__(self, role: str) -> None:
        self.role = role
        self.follow = MetricFollowController()
        self.planner = ObstaclePlanner()
        self.gate = SafetyGate()
        self.behavior = BehaviorArbiter()
        self.affect = AffectEngine()
        self.camera = CameraCalibration.from_fov(640, 480, 62.0, 48.0, "simulation_only")
        self.targets = MetricTargetModel(self.camera, RangeCalibration())
        self.turns = VoiceTurnRegistry()
        self.generation_started_at = time.time()

    def handle(self, operation: str, payload: dict, now: float) -> dict:
        if operation == "health":
            return {"status": "healthy", "role": self.role, "mode": "offline_simulation",
                    "hardware_opened": False, "physical_authority": "disabled",
                    "generation_started_at": self.generation_started_at}
        if self.role == "vision":
            if operation != "vision_frame":
                raise ValueError("vision worker accepts vision_frame only")
            observations = []
            for item in payload.get("detections", []):
                box = tuple(float(v) for v in item["bbox"])
                if len(box) != 4 or any(not math.isfinite(v) for v in box):
                    raise ValueError("detection bbox must contain four finite normalized values")
                target = self.targets.update(str(item["track_id"]), box,
                                             tuple(payload.get("frame_size", (640, 480))),
                                             float(item.get("confidence", 0.0)),
                                             float(payload.get("frame_timestamp", now)),
                                             monotonic_time=now,
                                             identity_confidence=float(item.get("identity_confidence", 0.0)))
                observations.append(target.to_dict())
            return {"observations": observations, "evidence": "synthetic_or_replay"}
        if self.role == "brain":
            if operation != "brain_tick":
                raise ValueError("brain worker accepts brain_tick only")
            target = _target(payload.get("target"))
            goal = self.follow.compute(target, now=now)
            raw_sensors = payload.get("sensors", {})
            sensors = SensorSnapshot(_sensor(raw_sensors.get("front")),
                                     _sensor(raw_sensors.get("left")),
                                     _sensor(raw_sensors.get("right")), now)
            planned = self.planner.plan(goal, sensors, now=now)
            safe = self.gate.apply(planned, sensors, now=now,
                                   emergency_stop=bool(payload.get("safety_stop", False)))
            if payload.get("affect_event"):
                self.affect.event(payload["affect_event"], now=now)
            affect = self.affect.step(dt=float(payload.get("dt", 0.02)), now=now,
                                      moving=safe.linear_mps > 0,
                                      resting=bool(payload.get("resting", False)))
            signals = BehaviorSignals(safety_stop=bool(payload.get("safety_stop", False)),
                                      stuck=planned.reason == "stuck_no_safe_arc",
                                      conversation=bool(payload.get("conversation", False)),
                                      follow=bool(payload.get("follow", False)),
                                      target_visible=target is not None,
                                      attention=target is not None and not payload.get("follow", False),
                                      energy=affect.energy)
            behavior = self.behavior.update(signals, now=now, wall_timestamp=now)
            return {"goal": asdict(goal), "planned": asdict(planned), "safe": asdict(safe),
                    "behavior": asdict(behavior), "affect": asdict(affect),
                    "physical_authority": "disabled", "evidence": "offline_simulation"}
        if self.role == "voice":
            if operation == "voice_doa":
                estimate = gcc_phat(payload["left"], payload["right"],
                                    int(payload["sample_rate_hz"]),
                                    float(payload["microphone_spacing_m"]),
                                    bool(payload.get("channel_order_verified", False)))
                return {"delay_samples": estimate.delay_samples,
                        "delay_seconds": estimate.delay_seconds,
                        "bearing_rad": estimate.bearing_rad,
                        "confidence": estimate.confidence,
                        "channel_order_verified": estimate.channel_order_verified,
                        "evidence": "synthetic_or_replay"}
            if operation == "begin_turn":
                return {"turn_id": self.turns.begin(payload.get("turn_id"), now=now)}
            if operation == "cancel_turn":
                return {"cancelled": self.turns.cancel(str(payload.get("turn_id", "")))}
            if operation == "accept_turn_event":
                return {"accepted": self.turns.accept(str(payload.get("turn_id", "")),
                                                       int(payload.get("sequence", -1)))}
            raise ValueError("unsupported voice operation")
        raise ValueError("unknown worker role")


def worker_main(role: str, request_queue, response_queue, generation: str) -> None:
    state = WorkerState(role)
    while True:
        try:
            request = request_queue.get(timeout=0.25)
        except queue.Empty:
            continue
        try:
            validate_envelope(request)
            message_id = request["message_id"]
            if request["type"] == "shutdown":
                reply = make_envelope("shutdown_ack", {"role": role, "generation": generation},
                                      timestamp=time.time(), message_id=message_id)
                response_queue.put(reply, timeout=0.5)
                return
            if request["type"] not in {"health", "command"}:
                raise ValueError("unsupported IPC message type")
            operation = "health" if request["type"] == "health" else str(request["payload"].get("operation", ""))
            payload = {} if request["type"] == "health" else request["payload"]
            result = state.handle(operation, payload, request["timestamp"])
            reply = make_envelope("health" if operation == "health" else "result", result,
                                  timestamp=time.time(), message_id=message_id)
        except Exception as exc:
            candidate_id = request.get("message_id") if isinstance(request, dict) else None
            try:
                safe_message_id = str(uuid.UUID(str(candidate_id))) if candidate_id else None
            except (ValueError, TypeError, AttributeError):
                safe_message_id = None
            reply = make_envelope("error", {"error": str(exc)[:512], "role": role},
                                  timestamp=time.time(), message_id=safe_message_id)
        try:
            response_queue.put(reply, timeout=0.5)
        except queue.Full:
            # Never grow an unbounded output queue; the supervisor will observe timeout.
            continue
