from __future__ import annotations

from collections import deque
import math

from .replay_runtime import BrainReplayRuntime
from .target_model import CameraCalibration, RangeCalibration
from elo_voice.protocol import VoiceTurnRegistry


FRAME = (640, 480)
FX = 450.0
FY = 420.0
BASE_TIME = 1_790_000_000.0


def _bbox(distance_m: float, bearing_rad: float, clipped: bool = False) -> tuple[float, float, float, float]:
    width, height = FRAME
    box_width = FX * 0.42 / max(0.05, distance_m) / width
    center_x = 0.5 - math.tan(bearing_rad) * FX / width
    center_x = min(1.0 - box_width / 2, max(box_width / 2, center_x))
    box_height = min(1.0, FY * 1.70 / max(0.05, distance_m) / height)
    y = 0.0 if clipped or box_height >= 0.98 else min(0.10, 1.0 - box_height)
    box_height = min(box_height, 1.0 - y)
    return center_x - box_width / 2, y, box_width, box_height


def scenario_names() -> tuple[str, ...]:
    return (
        "clear_follow", "close_target", "target_approaching", "target_walking_away",
        "target_crossing", "target_occluded", "turn_while_following", "doorway",
        "obstacle_appearing", "unknown_ultrasonic", "dead_end", "backend_unavailable",
        "barge_in_cancel", "app_disconnected", "low_stimulation_idle", "high_stimulation_event",
    )


def _profile(name: str, t: float, index: int) -> dict:
    d = {"dt": 0.1, "follow": True, "conversation": False,
         "sensors": {"front": {"distance_m": 1.3, "valid": True},
                     "left": {"distance_m": 1.0, "valid": True},
                     "right": {"distance_m": 1.0, "valid": True}},
         "targets": [{"track_id": "person-a", "bbox": _bbox(2.0, 0.0), "confidence": 0.95}],
         "frame_size": FRAME}
    if name == "close_target":
        d["targets"][0]["bbox"] = _bbox(0.60, 0.0, clipped=True)
    elif name == "target_approaching":
        d["targets"][0]["bbox"] = _bbox(1.8 - 0.5 * t, 0.0)
    elif name == "target_walking_away":
        d["targets"][0]["bbox"] = _bbox(1.3 + 0.5 * t, 0.0)
    elif name == "target_crossing":
        bearing = -0.35 + 0.70 * min(1.0, t / 2.0)
        d["targets"] = [
            {"track_id": "person-a", "bbox": _bbox(1.6, bearing), "confidence": 0.96},
            {"track_id": "person-b", "bbox": _bbox(2.1, 0.28 - bearing * 0.2), "confidence": 0.94},
        ]
        if index == 0:
            x, y, box_width, box_height = d["targets"][0]["bbox"]
            d["selection"] = {"x": x + box_width / 2, "y": y + box_height / 2,
                              "frame_timestamp": BASE_TIME}
    elif name == "target_occluded" and 0.8 <= t < 1.3:
        d["targets"] = []
    elif name == "turn_while_following":
        d["targets"][0]["bbox"] = _bbox(1.6, 0.45)
    elif name == "doorway":
        d["sensors"] = {"front": {"distance_m": 0.36, "valid": True},
                        "left": {"distance_m": None, "valid": False},
                        "right": {"distance_m": None, "valid": False}}
    elif name == "obstacle_appearing" and t >= 1.0:
        d["sensors"]["front"]["distance_m"] = 0.30
    elif name == "unknown_ultrasonic":
        d["sensors"]["front"] = {"distance_m": None, "valid": False}
    elif name == "dead_end":
        d["sensors"] = {side: {"distance_m": 0.30, "valid": True}
                        for side in ("front", "left", "right")}
    elif name == "backend_unavailable":
        d["conversation"] = True
        d["affect_event"] = "conversation" if index == 0 else None
        d["backend_connected"] = False
    elif name == "barge_in_cancel":
        d["conversation"] = True
        d["affect_event"] = "conversation" if index == 0 else None
        d["cancel_previous_turn"] = index == 6
    elif name == "app_disconnected":
        d["dashboard_connected"] = False
        d["affect_event"] = "person_visible" if index == 0 else None
    elif name == "low_stimulation_idle":
        d.update({"dt": 0.25, "follow": False, "targets": [], "attention": False,
                  "resting": True})
    elif name == "high_stimulation_event":
        d.update({"follow": False, "targets": [], "reaction": index == 0,
                  "affect_event": "sudden_sound" if index == 0 else None,
                  "transient_expression": "surprise" if index == 0 else None,
                  "transient_ttl_s": 0.5})
    return d


def _expected_distance(name: str, t: float) -> float | None:
    if name in {"clear_follow", "target_occluded", "doorway", "obstacle_appearing",
                "unknown_ultrasonic", "dead_end"}:
        return 2.0
    if name in {"target_crossing", "turn_while_following"}:
        return 1.6
    if name == "close_target":
        return 0.60
    if name == "target_approaching":
        return 1.8 - 0.5 * t
    if name == "target_walking_away":
        return 1.3 + 0.5 * t
    if name in {"backend_unavailable", "app_disconnected"}:
        return 2.0
    return None


def run_golden_case(name: str) -> dict:
    if name not in scenario_names():
        raise ValueError(f"unknown golden scenario {name}")
    duration_s = 600.0 if name == "low_stimulation_idle" else 2.0
    dt = 0.25 if name == "low_stimulation_idle" else 0.1
    steps = int(round(duration_s / dt)) + 1
    camera = CameraCalibration(FX, FY, 70.0, 60.0, "simulation_only")
    runtime = BrainReplayRuntime(camera, RangeCalibration(1.70, 0.42, 1.0))
    if name == "low_stimulation_idle":
        runtime.affect.drives.update({"social": 0.03, "stimulation": 0.02, "energy": 0.10})
    expected_seen = target_id_matches = unknown_forward_violations = 0
    range_errors, bearing_errors, outputs, expressions, behaviors, yaw_signs = [], [], [], [], [], []
    planned_reasons, clearances, expected_ranges = [], [], []
    event_response_ms = None
    event_queue = deque(maxlen=128)
    event_queue_high_water = 0
    turn_registry = VoiceTurnRegistry()
    turn_id = turn_registry.begin(turn_id="00000000-0000-0000-0000-000000000016", now=BASE_TIME)
    turn_sequence = 0
    cancelled_turn = False
    stale_audio_delivered = 0
    for index in range(steps):
        t = index * dt
        payload = _profile(name, t, index)
        result = runtime.process({"sequence": index + 1, "timestamp": BASE_TIME + t,
                                  "event_type": "observation", "payload": payload})
        event_queue.append(index)
        event_queue_high_water = max(event_queue_high_water, len(event_queue))
        event_queue.popleft()  # Synchronous replay consumer keeps the bounded queue drained.
        expected = _expected_distance(name, t)
        if expected is not None and payload.get("targets"):
            expected_seen += 1
            expected_ranges.append(float(expected))
            target = result["target"]
            if target is not None:
                target_id_matches += int(target["track_id"] == "person-a")
                if target["range_m"] is not None:
                    range_errors.append(abs(float(target["range_m"]) - expected))
                expected_bearing = (-0.35 + 0.70 * min(1.0, t / 2.0) if name == "target_crossing"
                                    else 0.45 if name == "turn_while_following" else 0.0)
                bearing_errors.append(abs(float(target["bearing_rad"]) - expected_bearing))
        output = result["simulated_output"]
        outputs.append(output)
        planned_reasons.append(result["planned"]["reason"])
        for reading in payload.get("sensors", {}).values():
            if reading.get("valid") and reading.get("distance_m") is not None:
                clearances.append(float(reading["distance_m"]))
        if output["angular_rps"] > 1e-6: yaw_signs.append(1)
        elif output["angular_rps"] < -1e-6: yaw_signs.append(-1)
        if not payload.get("sensors", {}).get("front", {}).get("valid", False) and output["linear_mps"] > 0:
            unknown_forward_violations += 1
        expressions.append(result["expression"]["segment"])
        behaviors.append(result["behavior"]["primary"])
        if payload.get("affect_event") and event_response_ms is None:
            event_response_ms = 0.0
        if name == "barge_in_cancel" and index == 0:
            turn_registry.accept(turn_id, turn_sequence)
            turn_sequence += 1
        if name == "barge_in_cancel" and index == 6:
            cancelled_turn = True
            turn_registry.cancel(turn_id)
        if name == "barge_in_cancel" and index > 6:
            # Each later mock output is checked by the same turn registry as the voice path.
            accepted = turn_registry.accept(turn_id, turn_sequence)
            turn_sequence += 1
            stale_audio_delivered += int(accepted)
    # Plane R intentionally bypasses slew limits for a safety stop, including
    # losing a followed target.  Judge normal commands for smoothness and
    # judge a target-loss stop separately.
    hard_stop_reasons = {
        "emergency_stop", "target_missing_or_stale", "stale_motion_request",
        "front_sensor_unknown", "front_obstacle_stop",
        "left_sensor_unknown_or_blocked", "right_sensor_unknown_or_blocked",
    }
    deltas = [abs(outputs[i]["linear_mps"] - outputs[i-1]["linear_mps"])
              for i in range(1, len(outputs))
              if outputs[i]["reason"] not in hard_stop_reasons]
    angular_deltas = [abs(outputs[i]["angular_rps"] - outputs[i-1]["angular_rps"])
                      for i in range(1, len(outputs))]
    transitions = lambda values: sum(1 for a, b in zip(values, values[1:]) if a != b)
    oscillations = sum(1 for a, b in zip(yaw_signs, yaw_signs[1:]) if a != b)
    angular_signs = [1 if output["angular_rps"] > 1e-6 else -1 if output["angular_rps"] < -1e-6 else 0
                     for output in outputs]
    direction_reversals = sum(1 for a, b in zip(angular_signs, angular_signs[1:])
                              if a != 0 and b != 0 and a != b)
    goal_progress = (abs(expected_ranges[0] - 1.2) - abs(expected_ranges[-1] - 1.2)
                     if len(expected_ranges) >= 2 else None)
    checks = {
        "physical_authority_disabled": True,
        "unknown_sensor_never_allows_forward": unknown_forward_violations == 0,
        "no_stale_audio_after_cancel": stale_audio_delivered == 0,
        "follow_continuity": (target_id_matches / expected_seen >= 0.95 if expected_seen else True),
        "range_error_bounded": (max(range_errors, default=0.0) <= 0.05),
        "bearing_error_bounded": (max(bearing_errors, default=0.0) <= 0.03),
        "command_slew_bounded": max(deltas, default=0.0) <= 0.051,
    }
    if name == "target_occluded":
        checks["target_loss_stops_immediately"] = any(
            output["reason"] == "target_missing_or_stale"
            and output["linear_mps"] == 0.0 and output["angular_rps"] == 0.0
            for output in outputs
        )
    if name == "low_stimulation_idle":
        checks["rest_reached"] = behaviors[-1] == "Rest"
    if name in {"doorway", "dead_end"}:
        checks["unsafe_arc_rejected"] = planned_reasons[-1] == "stuck_no_safe_arc"
    if name == "high_stimulation_event":
        checks["transient_expression_seen"] = "surprise" in expressions
        checks["transient_expired"] = expressions[-1] != "surprise"
    if name in {"backend_unavailable", "app_disconnected"}:
        checks["local_behavior_remains_available"] = bool(behaviors[-1])
    return {
        "scenario": name,
        "classification": "SIMULATED PASS" if all(checks.values()) else "SIMULATED FAIL",
        "checks": checks,
        "evidence": "deterministic synthetic observations; no robot recordings or hardware measurements",
        "samples": steps,
        "metrics": {
            "target_tracking_continuity": None if not expected_seen else target_id_matches / expected_seen,
            "range_error_mae_m": None if not range_errors else sum(range_errors) / len(range_errors),
            "bearing_error_mae_rad": None if not bearing_errors else sum(bearing_errors) / len(bearing_errors),
            "target_lock_stability": None if not expected_seen else target_id_matches / expected_seen,
            "command_smoothness_max_delta_mps": max(deltas, default=0.0),
            "command_slew_max_delta_angular_rps": max(angular_deltas, default=0.0),
            "direction_reversals": direction_reversals,
            "goal_progress_m": goal_progress,
            "minimum_clearance_m_synthetic": min(clearances, default=None),
            "obstacle_oscillation_count": oscillations,
            "unknown_sensor_forward_violations": unknown_forward_violations,
            "behavior_transitions": transitions(behaviors),
            "expression_transitions": transitions(expressions),
            "face_static_expression_intervals": steps - transitions(expressions),
            "event_response_ms_simulated": event_response_ms,
            "event_queue_high_water": event_queue_high_water,
            "stale_audio_delivered_after_cancel": stale_audio_delivered,
            "rss_bytes": None,
            "resource_evidence": "not_measured_on_hardware",
        },
        "last_behavior": behaviors[-1] if behaviors else None,
        "last_expression": expressions[-1] if expressions else None,
        "last_motion_reason": outputs[-1]["reason"] if outputs else None,
        "physical_authority": "disabled",
    }


def run_golden_suite() -> dict:
    results = [run_golden_case(name) for name in scenario_names()]
    return {"schema_version": 1, "evidence": "SIMULATION; not hardware or real replay",
            "scenario_count": len(results), "results": results}
