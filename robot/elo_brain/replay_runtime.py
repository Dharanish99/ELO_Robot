from __future__ import annotations

from dataclasses import asdict

from .affect import AffectEngine
from .behavior import BehaviorArbiter, BehaviorSignals
from .contracts import MotionRequest, SensorReading, SensorSnapshot, TargetState
from .expression import ExpressionDirector
from .motion import MetricFollowController, ObstaclePlanner, SafetyGate
from .target_model import CameraCalibration, MetricTargetModel, RangeCalibration, TargetSelectionHistory


def _reading(raw: dict | None, timestamp: float) -> SensorReading:
    raw = raw or {}
    value = raw.get("distance_m")
    stamp = raw.get("timestamp", timestamp if value is not None else None)
    return SensorReading(value, stamp, bool(raw.get("valid", value is not None)))


class BrainReplayRuntime:
    """Deterministic replay facade over the same target, behavior and motion modules as ELOCore."""

    def __init__(self, camera: CameraCalibration | None = None,
                 range_calibration: RangeCalibration | None = None,
                 target_ttl_s: float = 0.25) -> None:
        self.camera = camera or CameraCalibration.from_fov(640, 480, 62.0, 48.0, "simulation_only")
        self.target_model = MetricTargetModel(
            self.camera,
            range_calibration or RangeCalibration(1.70, 0.42, 1.0),
        )
        self.selection = TargetSelectionHistory(history_s=3.0, max_frames=120)
        self.target_ttl_s = float(target_ttl_s)
        self.follow = MetricFollowController()
        self.planner = ObstaclePlanner()
        self.safety = SafetyGate()
        self.affect = AffectEngine()
        self.behavior = BehaviorArbiter()
        self.expression = ExpressionDirector("settle")
        self.last_target_times: dict[str, float] = {}
        self.latest_state_by_id = {}
        self.selected_id: str | None = None

    def process(self, event: dict) -> dict:
        timestamp = float(event["timestamp"])
        payload = dict(event.get("payload", {}))
        mono = float(payload.get("monotonic_time", timestamp))
        frame_size = tuple(payload.get("frame_size", (640, 480)))
        observed = {}
        for item in payload.get("targets", []):
            if 'metric_state' in item:
                raw=dict(item['metric_state'])
                if isinstance(raw['bbox'],dict): raw['bbox']=tuple(raw['bbox'][key] for key in ('x','y','width','height'))
                target=TargetState(**raw)
            else:
                target = self.target_model.update(
                    str(item["track_id"]), tuple(item["bbox"]), frame_size,
                    float(item.get("confidence", 1.0)), timestamp,
                    monotonic_time=mono,
                    yaw_rate_rad_s=float(payload.get("yaw_rate_rad_s", 0.0)),
                    identity_confidence=float(item.get("identity_confidence", item.get("confidence", 1.0))),
                )
            observed[target.track_id] = target
            self.last_target_times[target.track_id] = timestamp
            self.latest_state_by_id[target.track_id] = target
        live_ids={key for key,seen_at in self.last_target_times.items() if timestamp-seen_at<=3.0}
        self.target_model.discard(live_ids)
        self.last_target_times={key:value for key,value in self.last_target_times.items() if key in live_ids}
        self.latest_state_by_id={key:value for key,value in self.latest_state_by_id.items() if key in live_ids}
        if 'selected_id' in payload: self.selected_id=payload['selected_id']
        self.selection.record(timestamp, observed.values())

        selection_request = payload.get("selection")
        if selection_request is not None:
            result = self.selection.select(
                selection_request.get("x"), selection_request.get("y"),
                selection_request.get("frame_timestamp"),
                selection_request.get("tolerance", 0.04), now=timestamp,
            )
            if result.accepted:
                self.selected_id = result.track_id
        elif self.selected_id is None and observed:
            self.selected_id = sorted(observed)[0]
        reconciled = self.selection.reconcile(now=timestamp)
        if reconciled is not None:
            self.selected_id = reconciled

        target = observed.get(self.selected_id)
        if target is None and self.selected_id is not None:
            last_seen = self.last_target_times.get(self.selected_id, float("-inf"))
            if timestamp - last_seen <= self.target_ttl_s:
                target = self.latest_state_by_id.get(self.selected_id)
        follow_requested = bool(payload.get("follow", False))
        goal = self.follow.compute(target, now=timestamp) if follow_requested else MotionRequest.stop(
            timestamp, "follow_not_requested", "replay")
        raw_sensors = payload.get("sensors", {})
        sensors = SensorSnapshot(_reading(raw_sensors.get("front"), timestamp),
                                 _reading(raw_sensors.get("left"), timestamp),
                                 _reading(raw_sensors.get("right"), timestamp), timestamp)
        planned = self.planner.plan(goal, sensors, now=timestamp)
        output = self.safety.apply(
            planned, sensors, now=timestamp, dt=float(payload.get("dt", 0.05)),
            emergency_stop=bool(payload.get("safety_stop", False)) or not follow_requested,
        )

        affect_event = payload.get("affect_event")
        if affect_event:
            self.affect.event(str(affect_event), float(payload.get("event_intensity", 1.0)), now=mono)
        affect = self.affect.step(
            dt=float(payload.get("dt", 0.05)), now=mono,
            moving=output.linear_mps > 0.0, resting=bool(payload.get("resting", False)),
        )
        behavior = self.behavior.update(
            BehaviorSignals(
                safety_stop=bool(payload.get("safety_stop", False)),
                stuck=planned.reason == "stuck_no_safe_arc",
                conversation=bool(payload.get("conversation", False)),
                greet=bool(payload.get("greet", False)),
                follow=follow_requested,
                target_visible=target is not None,
                attention=bool(payload.get("attention", target is not None and not follow_requested)),
                reaction=bool(payload.get("reaction", False)),
                rest=bool(payload.get("resting", False)),
                energy=affect.energy,
            ), now=mono, wall_timestamp=timestamp,
        )
        affect_segment = "curious" if affect.arousal > 0.28 else "settle"
        self.expression.set_affect_baseline(affect_segment, now=mono)
        if payload.get("conversation"):
            self.expression.request("thinking", "conversation", "replay-conversation", now=mono)
        else:
            self.expression.clear("replay-conversation", "conversation")
        if payload.get("transient_expression"):
            self.expression.request(str(payload["transient_expression"]), "transient", "replay-event",
                                   now=mono, ttl_s=float(payload.get("transient_ttl_s", 0.5)))
        effective = self.expression.effective(now=mono)
        return {
            "timestamp": timestamp,
            "target_id": self.selected_id,
            "target": None if target is None else target.to_dict(),
            "goal": asdict(goal),
            "planned": asdict(planned),
            "simulated_output": asdict(output),
            "physical_authority": "disabled",
            "behavior": asdict(behavior),
            "affect": asdict(affect),
            "expression": asdict(effective),
            "evidence": "synthetic_or_replay_only",
        }
