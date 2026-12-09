from __future__ import annotations

import json
import socket
import time

from elo_core.ws_api import DashboardWebSocket


class DummyRobotCore:
    """Protocol fixture. No HAL devices or motor authority are present."""

    def __init__(self) -> None:
        self.stops = 0
        self.selected = []
        self.capabilities = set()
        self.behavior_requests = []
        self.autonomy = "supervised"
        self.conversations = 0

    def v2_snapshot(self) -> dict:
        return {
            "schema_version": 2,
            "mode": "STOPPED",
            "diagnostics": {"backend_connected": False, "physical_authority": "disabled"},
            "behavior": {"primary": "IdleObserve", "active": ["IdleObserve"]},
            "autonomy": self.autonomy,
            "target": {"id": "fixture-person", "timestamp": time.time()},
        }

    def camera_jpeg(self):
        return b"synthetic-jpeg-fixture"

    def acquire_capability(self, capability, owner, ttl_s=None):
        self.capabilities.add((capability, owner))

    def release_capability(self, capability, owner):
        self.capabilities.discard((capability, owner))

    def select_target_at(self, x, y, frame_timestamp, tolerance):
        self.selected.append((x, y, frame_timestamp, tolerance))
        return True, "selected", type("Selection", (), {"track_id": "fixture-person"})()

    def stop_robot(self):
        self.stops += 1

    def set_mode(self, mode):
        self.behavior_requests.append(mode)
        return False, "FOLLOW is locked in protocol fixture"

    def start_interaction(self):
        self.conversations += 1
        return True, "INTERACTING (mock)"

    def end_interaction(self):
        return None

    def set_autonomy_level(self, level):
        if level == "free":
            return False, "free autonomy is locked in protocol fixture"
        self.autonomy = level
        return True, level


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _receive_type(websocket, message_type: str, timeout_s: float = 2.0) -> dict:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        remaining = max(0.01, deadline - time.monotonic())
        raw = websocket.recv(timeout=remaining)
        message = json.loads(raw)
        if message.get("type") == message_type:
            return message
    raise TimeoutError(f"did not receive message type {message_type}")


def _command(websocket, body: dict) -> dict:
    websocket.send(json.dumps(body, separators=(",", ":")))
    return _receive_type(websocket, "command_result")


def exercise_dashboard_protocol() -> dict:
    from websockets.sync.client import connect

    core = DummyRobotCore()
    server = DashboardWebSocket("127.0.0.1", _free_port(), core, publish_hz=10.0)
    server.start()
    checks = {}
    try:
        uri = f"ws://127.0.0.1:{server.port}/ws/app"
        with connect(uri, open_timeout=2, proxy=None, max_size=256 * 1024) as ws:
            first_state = _receive_type(ws, "state")
            checks["connect_and_state"] = first_state.get("schema_version") == 2
            selection = _command(ws, {"type": "select_target", "x": 0.5, "y": 0.5,
                                      "frame_timestamp": time.time(), "tolerance": 0.04})
            checks["target_selection"] = selection.get("target_id") == "fixture-person" and len(core.selected) == 1
            subscribed = _command(ws, {"type": "preview_subscription", "enabled": True})
            preview_state = _receive_type(ws, "state")
            checks["preview_subscribe"] = bool(subscribed.get("success")) and bool(preview_state.get("preview_jpeg_b64"))
            unsubscribed = _command(ws, {"type": "preview_subscription", "enabled": False})
            checks["preview_unsubscribe"] = bool(unsubscribed.get("success"))
            stopped = _command(ws, {"type": "stop"})
            checks["stop"] = bool(stopped.get("success")) and core.stops == 1
            behavior = _command(ws, {"type": "behavior", "behavior": "person_follow"})
            checks["behavior_request"] = core.behavior_requests == ["FOLLOW"] and not behavior.get("success")
            autonomy = _command(ws, {"type": "autonomy", "level": "parked"})
            checks["autonomy_request"] = autonomy.get("success") and autonomy.get("reason") == "parked"
            diagnostics = _receive_type(ws, "state")
            checks["diagnostics"] = "diagnostics" in diagnostics and diagnostics["diagnostics"]["physical_authority"] == "disabled"
        with connect(uri, open_timeout=2, proxy=None, max_size=256 * 1024) as ws:
            reconnected = _receive_type(ws, "state")
            checks["reconnect"] = reconnected.get("schema_version") == 2
    finally:
        server.stop()
    return {"classification": "SIMULATED PASS" if all(checks.values()) else "SIMULATED FAIL",
            "evidence": "local Dashboard protocol client and dummy core; no app or robot devices",
            "endpoint": "/ws/app (Pi V2 alias for /v2/ws)",
            "checks": checks,
            "physical_authority": "disabled"}

